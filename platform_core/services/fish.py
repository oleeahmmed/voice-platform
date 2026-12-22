"""Create or update an agent and its tools in Fish Audio.

Field names follow https://docs.fish.audio/api-reference/openapi.json (checked 2026-12-23).
"""

import hashlib
import json
import secrets

import httpx
from django.conf import settings
from django.utils import timezone

from ..models import ProviderWebhook, PublishedTool, ToolParameter
from .crypto import SecretUnreadable
from .prompts import build_prompt

API_URL = 'https://api.fish.audio'
DEFAULT_LLM = 'anthropic/claude-haiku-5.5'
DEFAULT_VOICE_ID = 'clara'  # Default voice of Fish Audio's live3 speech engine


class PublishError(Exception):
    """The text is shown to the admin."""


class NotFound(PublishError):
    pass


def new_client():
    return httpx.Client(
        base_url=API_URL,
        headers={'Authorization': f'Bearer {settings.FISH_API_KEY}'},
        timeout=30,
    )


# --- What will be sent -------------------------------------------------------


def tools_to_publish(agent):
    """Fish Audio can only reach tools through a public https address."""
    if not settings.PUBLIC_BASE_URL:
        return []
    return list(agent.available_tools().prefetch_related('parameters'))


def agent_name(agent):
    return f'{agent.business.name} - {agent.name}'[:120]


def webhook_url():
    return f'{settings.PUBLIC_BASE_URL.rstrip("/")}/api/webhooks/fish/'


def agent_config(agent, tool_ids, webhook_secret=''):
    transfers = []
    if agent.transfer_phone:
        transfers.append({
            'type': 'phone',
            'label': 'Team member',
            'phone_number': agent.transfer_phone,
            'description': 'The caller asks for a person, or you cannot help the caller.',
            'mode': 'cold',
        })
    webhooks = []
    if webhook_secret:
        webhooks.append({'url': webhook_url(), 'secret': webhook_secret})
    return {
        'prompt': {
            'system_prompt': build_prompt(agent),
            'first_message_mode': 'fixed',
            'first_message': agent.greeting,
        },
        'voice': {
            'engine': 'live3',
            'voice_id': agent.voice_id or DEFAULT_VOICE_ID,
            'speaking_language': 'en',
        },
        'llm': {'model': agent.llm_model or DEFAULT_LLM},
        'conversation': {
            'max_duration_seconds': agent.max_call_minutes * 60,
            'timezone': agent.business.timezone,
            'transfer_destinations': transfers,
        },
        'tools': {
            'enabled': True,
            'tool_ids': tool_ids,
            'system_tools': {'hang_up_call': True},
        },
        'webhooks': {'post_call': webhooks},
        # Read by services/calls.py.
        'analysis': {
            'summary': {'enabled': True},
            'data_fields': [{
                'name': 'call_title', 'type': 'text',
                'description': 'What the call was about, in at most 8 words.',
            }],
            'criteria': [{
                'name': 'caller_helped',
                'description': "The caller's request was handled, or clear next steps were given.",
            }],
        },
    }


def tool_payload(agent, tool, token):
    types = ToolParameter.DataType
    parameters = list(tool.parameters.all())
    asked = [item for item in parameters if item.source == ToolParameter.Source.CALLER]
    properties, fields = {}, []
    for item in asked:
        schema = {'type': item.data_type, 'description': item.description}
        # Fish Audio escapes a value inside quotes. Without quotes a missing value becomes null.
        placeholder = f'{{{{{item.name}}}}}'
        if item.data_type == types.STRING:
            placeholder = f'"{placeholder}"'
            if item.required:
                schema['minLength'] = 1
        properties[item.name] = schema
        fields.append(f'"{item.name}": {placeholder}')
    body = [
        '"conversation_id": "{{system.session_id}}"',
        f'"arguments": {{{", ".join(fields)}}}',
    ]
    if any(item.source == ToolParameter.Source.CALLER_PHONE for item in parameters):
        body.append('"caller_phone": "{{system.caller_number}}"')
    return {
        'tool_type': 'webhook',
        'name': tool.name,
        'description': tool.description,
        'parameters': {
            'type': 'object',
            'properties': properties,
            'required': [item.name for item in asked if item.required],
            'additionalProperties': False,
        },
        'parameter_mode': 'strict',
        'method': 'POST',
        'url': f'{settings.PUBLIC_BASE_URL.rstrip("/")}/api/gateway/{agent.pk}/{tool.name}/',
        'content_type': 'application/json',
        'body_template': f'{{{", ".join(body)}}}',
        # Fish Audio never shows values of this kind again.
        'headers': [{
            'name': 'Authorization', 'value': f'Bearer {token}', 'kind': 'authorization_bearer',
        }],
        # A little longer than our own limit, so our clear message always arrives.
        'timeout_seconds': tool.connection.timeout_seconds + 3,
    }


def fingerprint(agent):
    """Changes whenever something that is sent to Fish Audio changes."""
    content = [
        agent_name(agent),
        agent_config(agent, []),
        [tool_payload(agent, tool, '') for tool in tools_to_publish(agent)],
    ]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def is_up_to_date(agent):
    return bool(agent.published_fingerprint) and agent.published_fingerprint == fingerprint(agent)


def key_problems():
    if settings.FISH_API_KEY:
        return []
    return ['FISH_API_KEY is empty. Add it to the server settings and restart the server.']


def problems(agent):
    """Reasons why publishing is not possible."""
    found = key_problems()
    if settings.PUBLIC_BASE_URL and not settings.PUBLIC_BASE_URL.startswith('https://'):
        found.append('PUBLIC_BASE_URL must start with https://.')
    if not agent.is_active or not agent.business.is_active:
        found.append('The agent and its business must be active.')
    if '{{' in agent.greeting + build_prompt(agent):
        found.append('Remove "{{" from the texts. Fish Audio reads it as a variable.')
    return found


def warnings(agent):
    found = []
    if not settings.PUBLIC_BASE_URL:
        found.append('PUBLIC_BASE_URL is empty, so finished calls will not appear in "Calls".')
        if agent.available_tools().exists():
            found.append(
                'PUBLIC_BASE_URL is empty, so the tools are not included. The agent can talk '
                'and use the business information, but cannot look anything up.'
            )
    if not agent.voice_id:
        found.append(f'No voice ID is set. The Fish Audio voice "{DEFAULT_VOICE_ID}" will be used.')
    return found


# --- Sending -----------------------------------------------------------------


def _call(client, method, path, payload=None):
    try:
        response = client.request(method, path, json=payload)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise PublishError('Could not connect to Fish Audio. Try again later.') from exc
    except httpx.HTTPError as exc:
        raise PublishError(
            'The connection to Fish Audio broke. Check the Fish Audio console '
            'before trying again.'
        ) from exc
    if response.status_code == 404:
        raise NotFound('Fish Audio could not find this item.')
    if response.status_code in {401, 403}:
        raise PublishError(
            'Fish Audio refused the API key. Check the key and its "agents" permissions. '
            + _reason(response)
        )
    if response.status_code == 402:
        raise PublishError(f'The Fish Audio account has no credit left. {_reason(response)}')
    if response.status_code == 429:
        raise PublishError('Fish Audio is busy or a limit is reached. Try again later.')
    if not response.is_success:
        raise PublishError(f'Fish Audio error {response.status_code}. {_reason(response)}')
    try:
        return response.json() if response.content else {}
    except ValueError:
        return {}


def _reason(response):
    """Only the explanation, never the values that were sent."""
    try:
        answer = response.json()
    except ValueError:
        return ''
    if not isinstance(answer, dict):
        return ''
    errors = answer.get('errors')
    if isinstance(errors, list) and errors:
        lines = [
            f'{item.get("field", "")}: {item.get("message", "")}'
            for item in errors[:5] if isinstance(item, dict)
        ]
        return '; '.join(lines)[:600]
    return str(answer.get('message') or '')[:300]


def update_or_create(client, old_id, path, update, create, id_key):
    """Return the item. One that was deleted in Fish Audio is created again."""
    answer = None
    if old_id:
        try:
            answer = _call(client, 'PATCH', f'{path}/{old_id}', update)
        except NotFound:
            pass
    if answer is None:
        answer = _call(client, 'POST', path, create)
    if not isinstance(answer, dict) or not answer.get(id_key):
        raise PublishError('Fish Audio sent an unexpected answer. Check its console.')
    return answer


def _publish_agent_item(client, agent):
    """The empty agent. Its settings are sent together with the publish request."""
    values = {'name': agent_name(agent)}
    answer = update_or_create(
        client, agent.provider_agent_id, '/v1/agent/agents', values, values, 'agent_id'
    )
    # Saved at once: if a later step fails, nothing is created twice next time.
    agent.provider_agent_id = answer['agent_id']
    agent.save(update_fields=['provider_agent_id'])


def _publish_tool(client, agent, tool, token):
    record = PublishedTool.objects.filter(agent=agent, tool=tool).first()
    record = record or PublishedTool(agent=agent, tool=tool)
    payload = tool_payload(agent, tool, token)
    # The type of an existing tool cannot be changed.
    update = {key: value for key, value in payload.items() if key != 'tool_type'}
    answer = update_or_create(
        client, record.provider_tool_id, '/v1/agent/tools', update, payload, 'tool_id'
    )
    record.provider_tool_id = answer['tool_id']
    record.save()
    return record


def _webhook_secret():
    """We choose the secret. Fish Audio signs its reports about finished calls with it."""
    webhook = ProviderWebhook.objects.filter(url=webhook_url()).first()
    if webhook is None:
        webhook = ProviderWebhook(url=webhook_url())
        webhook.set_secret(secrets.token_urlsafe(32))
        webhook.save()
    return webhook.get_secret()


def _remove_old_tools(client, agent, current):
    for record in agent.published_tools.exclude(pk__in=[record.pk for record in current]):
        try:
            _call(client, 'DELETE', f'/v1/agent/tools/{record.provider_tool_id}')
        except NotFound:
            pass
        except PublishError:
            continue  # The agent no longer uses it. Tried again at the next publish.
        record.delete()


def publish(agent):
    """Raises PublishError when it did not work."""
    found = problems(agent)
    if found:
        raise PublishError(' '.join(found))
    new_fingerprint = fingerprint(agent)
    tools = tools_to_publish(agent)
    try:
        token = agent.get_gateway_token() if tools else ''
        webhook_secret = _webhook_secret() if settings.PUBLIC_BASE_URL else ''
    except SecretUnreadable as exc:
        raise PublishError(
            'The saved agent token or webhook secret cannot be read with this ENCRYPTION_KEY.'
        ) from exc
    with new_client() as client:
        _publish_agent_item(client, agent)
        records = [_publish_tool(client, agent, tool, token) for tool in tools]
        config = agent_config(
            agent, [record.provider_tool_id for record in records], webhook_secret
        )
        # Settings and publish succeed or fail together, so callers never get half an update.
        _call(
            client, 'POST', f'/v1/agent/agents/{agent.provider_agent_id}/publish',
            {'config': config},
        )
        _remove_old_tools(client, agent, records)
    agent.published_fingerprint = new_fingerprint
    agent.published_at = timezone.now()
    agent.save(update_fields=['published_fingerprint', 'published_at'])
