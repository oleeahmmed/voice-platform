"""Create or update an agent and its tools in ElevenLabs.

Field names follow https://api.elevenlabs.io/openapi.json (checked 2026-12-21).
"""

import hashlib
import json

import httpx
from django.conf import settings
from django.utils import timezone

from ..models import ProviderWebhook, PublishedTool, ToolParameter
from .crypto import SecretUnreadable
from .prompts import build_prompt

API_URL = 'https://api.elevenlabs.io'
DEFAULT_LLM = 'claude-haiku-5-5'
DEFAULT_VOICE_ID = 'cjVigY5qzO86Huf0OWal'  # ElevenLabs' own default voice


class PublishError(Exception):
    """The text is shown to the admin."""


class NotFound(PublishError):
    pass


class KeyRefused(PublishError):
    pass


def new_client():
    return httpx.Client(
        base_url=API_URL, headers={'xi-api-key': settings.ELEVENLABS_API_KEY}, timeout=30
    )


# --- What will be sent -------------------------------------------------------


def tools_to_publish(agent):
    """ElevenLabs can only reach tools through a public https address."""
    if not settings.PUBLIC_BASE_URL:
        return []
    return list(agent.available_tools().prefetch_related('parameters'))


def agent_payload(agent, tool_ids, webhook_id=''):
    platform_settings = {
        # Without this, anyone who learns the agent ID could talk to it at our cost.
        'auth': {'enable_auth': True},
    }
    if webhook_id:
        platform_settings['workspace_overrides'] = {
            'webhooks': {'post_call_webhook_id': webhook_id, 'events': ['transcript']},
        }
    transfer = None
    if agent.transfer_phone:
        transfer = {
            'type': 'system',
            'name': 'transfer_to_number',
            'params': {
                'system_tool_type': 'transfer_to_number',
                'transfers': [{
                    'transfer_destination': {'type': 'phone', 'phone_number': agent.transfer_phone},
                    'condition': 'The caller asks for a person, or you cannot help the caller.',
                }],
            },
        }
    return {
        'name': f'{agent.business.name} - {agent.name}',
        'conversation_config': {
            'agent': {
                'first_message': agent.greeting,
                'language': 'en',
                'prompt': {
                    'prompt': build_prompt(agent),
                    'llm': agent.llm_model or DEFAULT_LLM,
                    'temperature': None,
                    'timezone': agent.business.timezone,
                    'tool_ids': tool_ids,
                    'built_in_tools': {
                        'end_call': {
                            'type': 'system',
                            'name': 'end_call',
                            'params': {'system_tool_type': 'end_call'},
                        },
                        'transfer_to_number': transfer,
                    },
                },
            },
            'tts': {'voice_id': agent.voice_id or DEFAULT_VOICE_ID},
            'conversation': {'max_duration_seconds': agent.max_call_minutes * 60},
        },
        'platform_settings': platform_settings,
    }


def tool_payload(agent, tool, secret_id):
    sources = ToolParameter.Source
    parameters = list(tool.parameters.all())
    asked = [parameter for parameter in parameters if parameter.source == sources.CALLER]
    body = {
        'conversation_id': {'type': 'string', 'dynamic_variable': 'system__conversation_id'},
    }
    required = ['conversation_id']
    if any(parameter.source == sources.CALLER_PHONE for parameter in parameters):
        body['caller_phone'] = {'type': 'string', 'dynamic_variable': 'system__caller_id'}
    if asked:
        body['arguments'] = {
            'type': 'object',
            'description': 'Values collected from the caller.',
            'properties': {
                parameter.name: {'type': parameter.data_type, 'description': parameter.description}
                for parameter in asked
            },
            'required': [parameter.name for parameter in asked if parameter.required],
        }
        required.append('arguments')
    return {
        'tool_config': {
            'type': 'webhook',
            'name': tool.name,
            'description': tool.description,
            # A little longer than our own limit, so our clear message always arrives.
            'response_timeout_secs': max(5, tool.connection.timeout_seconds + 3),
            'api_schema': {
                'url': f'{settings.PUBLIC_BASE_URL.rstrip("/")}/api/gateway/{agent.pk}/{tool.name}/',
                'method': 'POST',
                'request_headers': {'X-Agent-Token': {'secret_id': secret_id}},
                'request_body_schema': {
                    'type': 'object', 'properties': body, 'required': required,
                },
            },
        },
    }


def fingerprint(agent):
    """Changes whenever something that is sent to ElevenLabs changes."""
    content = [
        agent_payload(agent, []),
        [tool_payload(agent, tool, '') for tool in tools_to_publish(agent)],
    ]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def is_up_to_date(agent):
    return bool(agent.published_fingerprint) and agent.published_fingerprint == fingerprint(agent)


def key_problems():
    if settings.ELEVENLABS_API_KEY:
        return []
    return ['ELEVENLABS_API_KEY is empty. Add it to the server settings and restart the server.']


def problems(agent):
    """Reasons why publishing is not possible."""
    found = key_problems()
    if settings.PUBLIC_BASE_URL and not settings.PUBLIC_BASE_URL.startswith('https://'):
        found.append('PUBLIC_BASE_URL must start with https://.')
    if not agent.is_active or not agent.business.is_active:
        found.append('The agent and its business must be active.')
    if '{{' in agent.greeting + build_prompt(agent):
        found.append('Remove "{{" from the texts. ElevenLabs reads it as a variable.')
    return found


def warnings(agent):
    found = []
    if not settings.PUBLIC_BASE_URL and agent.available_tools().exists():
        found.append(
            'PUBLIC_BASE_URL is empty, so the tools are not included. '
            'The agent can talk and use the business information, but cannot look anything up.'
        )
    if not agent.voice_id:
        found.append("No voice ID is set. ElevenLabs' default voice will be used.")
    return found


# --- Sending -----------------------------------------------------------------


def _call(client, method, path, payload=None):
    try:
        response = client.request(method, path, json=payload)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise PublishError('Could not connect to ElevenLabs. Try again later.') from exc
    except httpx.HTTPError as exc:
        raise PublishError(
            'The connection to ElevenLabs broke. Check the ElevenLabs dashboard '
            'before trying again.'
        ) from exc
    if response.status_code == 404:
        raise NotFound('ElevenLabs could not find this item.')
    if response.status_code in {401, 403}:
        raise KeyRefused(
            'ElevenLabs refused the API key. Check the key, its permissions and your plan. '
            + _reason(response)
        )
    if response.status_code == 429:
        raise PublishError('ElevenLabs is busy or a limit is reached. Try again later.')
    if not response.is_success:
        raise PublishError(f'ElevenLabs error {response.status_code}. {_reason(response)}')
    try:
        return response.json() if response.content else {}
    except ValueError:
        return {}


def _reason(response):
    """Only the explanation, never the values that were sent."""
    try:
        detail = response.json().get('detail')
    except (ValueError, AttributeError):
        return ''
    if isinstance(detail, dict):
        return str(detail.get('message', ''))[:300]
    if isinstance(detail, list):
        lines = [
            f"{'.'.join(map(str, item.get('loc', [])))}: {item.get('msg', '')}"
            for item in detail[:5] if isinstance(item, dict)
        ]
        return '; '.join(lines)[:600]
    return str(detail or '')[:300]


def update_or_create(client, update_path, update_payload, create_path, create_payload, id_key):
    """Return the ID of a new item, or None when the existing one was updated.

    An item that was deleted in ElevenLabs is created again.
    """
    if update_path:
        try:
            _call(client, 'PATCH', update_path, update_payload)
            return None
        except NotFound:
            pass
    answer = _call(client, 'POST', create_path, create_payload)
    new_id = answer.get(id_key) if isinstance(answer, dict) else None
    if not new_id:
        raise PublishError('ElevenLabs sent an unexpected answer. Check its dashboard.')
    return new_id


def _save(instance, **values):
    # Saved after every step: if a later step fails, nothing is created twice next time.
    for name, value in values.items():
        setattr(instance, name, value)
    instance.save(update_fields=list(values))


def _publish_secret(client, agent):
    values = {'name': f'voice-platform-agent-{agent.pk}', 'value': agent.get_gateway_token()}
    old_id = agent.provider_secret_id
    new_id = update_or_create(
        client,
        old_id and f'/v1/convai/secrets/{old_id}', {'type': 'update', **values},
        '/v1/convai/secrets', {'type': 'new', **values}, 'secret_id',
    )
    if new_id:
        _save(agent, provider_secret_id=new_id)


def _publish_tool(client, agent, tool):
    record = PublishedTool.objects.filter(agent=agent, tool=tool).first()
    payload = tool_payload(agent, tool, agent.provider_secret_id)
    new_id = update_or_create(
        client,
        record and f'/v1/convai/tools/{record.provider_tool_id}', payload,
        '/v1/convai/tools', payload, 'id',
    )
    if new_id and record:
        _save(record, provider_tool_id=new_id)
    elif new_id:
        record = PublishedTool.objects.create(agent=agent, tool=tool, provider_tool_id=new_id)
    return record


def _publish_webhook(client):
    """Return the ID of the webhook that reports finished calls to this server."""
    url = f'{settings.PUBLIC_BASE_URL.rstrip("/")}/api/webhooks/elevenlabs/'
    record = ProviderWebhook.objects.filter(url=url).first()
    if record:
        answer = _call(client, 'GET', '/v1/workspace/webhooks')
        existing = {item.get('webhook_id') for item in answer.get('webhooks', [])}
        if record.provider_webhook_id in existing:
            return record.provider_webhook_id
    name = 'voice-platform calls'
    answer = _call(client, 'POST', '/v1/workspace/webhooks', {
        'settings': {'auth_type': 'hmac', 'name': name, 'webhook_url': url},
    })
    if not answer.get('webhook_id') or not answer.get('webhook_secret'):
        raise PublishError('ElevenLabs did not return the webhook secret.')
    # The secret is shown only once, so it is saved before anything else can fail.
    record = record or ProviderWebhook(url=url)
    record.provider_webhook_id = answer['webhook_id']
    record.set_secret(answer['webhook_secret'])
    record.save()
    _call(client, 'PATCH', f'/v1/workspace/webhooks/{record.provider_webhook_id}', {
        'name': name, 'is_disabled': False, 'retry_enabled': True,
    })
    return record.provider_webhook_id


def _remove_old_tools(client, agent, current):
    for record in agent.published_tools.exclude(pk__in=[record.pk for record in current]):
        try:
            _call(client, 'DELETE', f'/v1/convai/tools/{record.provider_tool_id}')
        except NotFound:
            pass
        except PublishError:
            continue  # The agent no longer uses it. Tried again at the next publish.
        record.delete()


def publish(agent):
    """Return a list of remarks for the admin. Raises PublishError when it did not work."""
    remarks = []
    found = problems(agent)
    if found:
        raise PublishError(' '.join(found))
    new_fingerprint = fingerprint(agent)
    tools = tools_to_publish(agent)
    with new_client() as client:
        records = []
        if tools:
            try:
                _publish_secret(client, agent)
            except SecretUnreadable as exc:
                raise PublishError(
                    'The agent token cannot be read with this ENCRYPTION_KEY.'
                ) from exc
            records = [_publish_tool(client, agent, tool) for tool in tools]
        webhook_id = ''
        if settings.PUBLIC_BASE_URL:
            try:
                webhook_id = _publish_webhook(client)
            except KeyRefused:
                remarks.append(
                    'Finished calls will not appear in "Calls": the ElevenLabs API key has no '
                    'permission for workspace webhooks. Allow it and publish again.'
                )
        payload = agent_payload(
            agent, [record.provider_tool_id for record in records], webhook_id
        )
        old_id = agent.provider_agent_id
        new_id = update_or_create(
            client,
            old_id and f'/v1/convai/agents/{old_id}', payload,
            '/v1/convai/agents/create', payload, 'agent_id',
        )
        if new_id:
            _save(agent, provider_agent_id=new_id)
        _remove_old_tools(client, agent, records)
    _save(agent, published_fingerprint=new_fingerprint, published_at=timezone.now())
    return remarks
