"""Create or update an agent in Bland AI.

Uses the v2 Agents API: https://docs.bland.ai/api-v2 (checked 2026-12-23). The parts of a
snapshot are described in https://github.com/CINTELLILABS/bland-plugins (v2/skills).
"""

import hashlib
import json
import secrets
import uuid

import httpx
from django.conf import settings
from django.utils import timezone

from ..models import ToolParameter
from .crypto import SecretUnreadable
from .prompts import build_prompt

API_URL = 'https://api.bland.ai'
# Bland uses these words for its own actions, so a tool cannot have such a name.
RESERVED_TOOL_NAMES = {
    'input', 'speak', 'transfer', 'switch', 'wait', 'finish', 'press', 'button', 'say',
    'pause', 'record', 'play', 'dial', 'hang',
}


class PublishError(Exception):
    """The text is shown to the admin."""


class NotFound(PublishError):
    pass


def new_client():
    return httpx.Client(
        base_url=API_URL, headers={'authorization': settings.BLAND_API_KEY}, timeout=30
    )


# --- What will be sent -------------------------------------------------------


def tools_to_publish(agent):
    """Bland can only reach tools through a public https address."""
    if not settings.PUBLIC_BASE_URL:
        return []
    return list(agent.available_tools().prefetch_related('parameters'))


def agent_name(agent):
    return f'{agent.business.name} - {agent.name}'


def agent_snapshot(agent, secret_id=''):
    """Everything Bland needs to know about the agent. Saved there as one version."""

    def new_id(name):
        # The same every time, so an unchanged agent gives the same snapshot.
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f'voice-platform/{agent.pk}/{name}'))

    def node(name, kind, data):
        return {'id': new_id(name), 'type': kind, 'position': {'x': 0, 'y': 0}, 'data': data}

    # Bland has no field for the first sentence of an agent, so the prompt asks for it.
    hub_prompt = (
        f'Start the call by saying exactly this, once: "{agent.greeting.strip()}"\n'
        'Then help the caller. When the caller needs nothing else, end the call.'
    )
    nodes = [
        node('inbound', 'inbound', {'number': ''}),
        node('hub', 'agent', {
            'prompt': hub_prompt,
            'loopWhile': '',
            'variables': [],
            'tools': [
                tool_payload(agent, tool, secret_id, new_id(f'tool/{tool.pk}'))
                for tool in tools_to_publish(agent)
            ],
        }),
        node('end', 'end-call', {
            'name': 'End call',
            'entry': _entry('End call', 'The caller says goodbye or needs nothing else.'),
            'prompt': 'Thank the caller and say goodbye in one short sentence.',
            **_step_defaults(),
        }),
    ]
    if agent.transfer_phone:
        nodes.append(_transfer_scenario(agent, node, new_id))
    return {
        'behavior': {
            'nodes': nodes,
            'edges': [{
                'id': new_id('start-edge'), 'type': 'straight',
                'source': new_id('inbound'), 'target': new_id('hub'),
            }],
        },
        'settings': {
            'displayName': agent_name(agent),
            'systemPrompt': build_prompt(agent),
            'voice': agent.voice_id,  # Empty = Bland's default voice
            'languages': ['en'],
            'enableMemory': False,
            'backgroundNoise': 'off',
            'voiceCall': {'record': False, 'maxDurationMinutes': agent.max_call_minutes},
        },
        'contact': {'inboundNumbers': []},
    }


def _entry(label, description):
    return {'mode': 'llm', 'label': label, 'description': description, 'alwaysPick': False}


def _step_defaults():
    return {
        'useStaticText': False, 'loopWhile': '', 'variables': [],
        'ignorePreviousExtractions': False, 'useAudioExtraction': False,
    }


def _transfer_scenario(agent, node, new_id):
    """In Bland a transfer is a step inside a small flow: start -> transfer -> end."""
    def edge(source, target, label):
        return {
            'id': new_id(f'{source}-{target}'), 'type': 'pathway',
            'source': new_id(source), 'target': new_id(target),
            'data': {'mode': 'llm', 'label': label, 'description': '', 'alwaysPick': False,
                     'conditions': []},
        }

    return node('transfer', 'complex-scenario', {
        'name': 'Transfer to a person',
        'entry': _entry(
            'Transfer to a person',
            'The caller asks for a person or accepts a transfer, or you cannot help the caller.',
        ),
        'rule': '',
        'target': {'kind': 'dialogue', 'label': 'Transfer'},
        'flow': {
            'nodes': [
                node('transfer-start', 'start', {}),
                node('transfer-call', 'transfer', {
                    'name': 'Transfer the call',
                    'prompt': 'Say that you are connecting the caller to a person now.',
                    **_step_defaults(),
                    'transferType': 'phone',
                    'transferNumber': agent.transfer_phone,
                    'transferExtension': '',
                    'warmTransfer': {
                        'enabled': False, 'agentPrompt': '', 'mergePrompt': '',
                        'holdMusicUrl': '', 'timeout': None, 'voicemailMessage': '',
                    },
                }),
                node('transfer-end', 'end', {}),
            ],
            'edges': [
                edge('transfer-start', 'transfer-call', ''),
                edge('transfer-call', 'transfer-end', 'done'),
            ],
        },
    })


def tool_payload(agent, tool, secret_id, row_id):
    """A tool that is saved inside the agent version, so both always change together.

    Bland accepts no other keys in "definition": one unknown key breaks the tool.
    """
    sources = ToolParameter.Source
    parameters = list(tool.parameters.all())
    asked = [parameter for parameter in parameters if parameter.source == sources.CALLER]
    # Every value is sent as text. The tool runner turns it into the right type.
    body = {
        'conversation_id': '{{call_id}}',
        'arguments': {parameter.name: f'{{{{input.{parameter.name}}}}}' for parameter in asked},
    }
    if any(parameter.source == sources.CALLER_PHONE for parameter in parameters):
        body['caller_phone'] = '{{from}}'
    return {
        'id': row_id,
        'name': tool.name,
        'description': tool.description,
        'behavior': 'feed_context',
        'toolType': 'custom_tool',
        'toolId': '',
        'maxCalls': 5,
        'definition': {
            'name': tool.name,
            'description': tool.description,
            'integration': 'rest_api',
            'action': 'post',
            'body': {
                'method': 'POST',
                'url': f'{settings.PUBLIC_BASE_URL.rstrip("/")}/api/gateway/{agent.pk}/{tool.name}/',
                'headers': [
                    {'key': 'Content-Type', 'value': 'application/json'},
                    # Only a reference. The token itself is in Bland's secret store.
                    {'key': 'X-Agent-Token', 'value': f'{{{{secret.id.{secret_id}}}}}'},
                ],
                'body': json.dumps(body),
            },
            'input_schema': {
                'type': 'object',
                'properties': {
                    parameter.name: {
                        'type': parameter.data_type, 'description': parameter.description,
                    }
                    for parameter in asked
                },
                'required': [parameter.name for parameter in asked if parameter.required],
            },
            # Without this the agent would not wait for the answer.
            'response_data': [
                {'name': f'{tool.name}_result', 'data': '$.data.rest_api_post_data'},
            ],
            'speech': 'One moment, please.',
            # A little longer than our own limit, so our clear message always arrives.
            'timeout': max(5, tool.connection.timeout_seconds + 3) * 1000,
        },
    }


def fingerprint(agent):
    """Changes whenever something that is sent to Bland changes."""
    content = json.dumps(agent_snapshot(agent), sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


def is_up_to_date(agent):
    return bool(agent.published_fingerprint) and agent.published_fingerprint == fingerprint(agent)


def key_problems():
    if settings.BLAND_API_KEY:
        return []
    return ['BLAND_API_KEY is empty. Add it to the server settings and restart the server.']


def problems(agent):
    """Reasons why publishing is not possible."""
    found = key_problems()
    if settings.PUBLIC_BASE_URL and not settings.PUBLIC_BASE_URL.startswith('https://'):
        found.append('PUBLIC_BASE_URL must start with https://.')
    if not agent.is_active or not agent.business.is_active:
        found.append('The agent and its business must be active.')
    if agent.voice_id and not _is_uuid(agent.voice_id):
        found.append(
            'The voice ID is not a Bland voice ID. It looks like '
            '2f9fdbc7-4bf2-4792-8a18-21ce3c93978f. Empty = default voice.'
        )
    tools = tools_to_publish(agent)
    texts = [agent.greeting, build_prompt(agent)]
    for tool in tools:
        texts += [tool.description, *(item.description for item in tool.parameters.all())]
        if tool.name in RESERVED_TOOL_NAMES:
            found.append(f'Bland does not allow a tool with the name "{tool.name}". Rename it.')
    if '{{' in ' '.join(texts):
        found.append('Remove "{{" from the texts. Bland reads it as a variable.')
    return found


def _is_uuid(text):
    try:
        return str(uuid.UUID(text)) == text.lower()
    except ValueError:
        return False


def warnings(agent):
    found = []
    if not settings.PUBLIC_BASE_URL and agent.available_tools().exists():
        found.append(
            'PUBLIC_BASE_URL is empty, so the tools are not included. '
            'The agent can talk and use the business information, but cannot look anything up.'
        )
    if not agent.voice_id:
        found.append("No voice ID is set. Bland's default voice will be used.")
    return found


# --- Sending -----------------------------------------------------------------


def call(client, method, path, payload=None, headers=None):
    try:
        response = client.request(method, path, json=payload, headers=headers)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise PublishError('Could not connect to Bland. Try again later.') from exc
    except httpx.HTTPError as exc:
        raise PublishError(
            'The connection to Bland broke. Check the Bland dashboard before trying again.'
        ) from exc
    if response.status_code == 404:
        raise NotFound(f'Bland could not find this item. {_reason(response)}'.strip())
    if response.status_code in {401, 403}:
        raise PublishError(
            'Bland refused the API key. Check the key, its role and your plan. '
            + _reason(response)
        )
    if response.status_code == 429:
        raise PublishError('Bland is busy or a limit is reached. Try again later.')
    if not response.is_success:
        raise PublishError(f'Bland error {response.status_code}. {_reason(response)}')
    try:
        answer = response.json()
    except ValueError:
        return {}
    if not isinstance(answer, dict):
        return {'data': answer}
    if answer.get('status') == 'error':  # The older v1 addresses can say this with a 200.
        raise PublishError(f'Bland error. {_reason(response)}')
    return answer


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
        lines = [str(item.get('message', '')) for item in errors[:5] if isinstance(item, dict)]
        return '; '.join(line for line in lines if line)[:600]
    return str(answer.get('message') or '')[:300]


def _pick(answer, *keys):
    for key in keys:
        answer = answer.get(key) if isinstance(answer, dict) else None
    return answer


def _save(instance, **values):
    # Saved after every step: if a later step fails, nothing is created twice next time.
    for name, value in values.items():
        setattr(instance, name, value)
    instance.save(update_fields=list(values))


def _publish_secret(client, agent):
    """Keep the agent token in Bland's secret store, so nobody can read it in the agent."""
    token = agent.get_gateway_token()
    if agent.provider_secret_id:
        try:
            call(client, 'PATCH', f'/v1/secrets/{agent.provider_secret_id}', {'secret': token})
            return
        except NotFound:
            pass  # Deleted in Bland, so it is created again.
    # Names must be unique in Bland, also when two servers use the same account.
    name = f'voice_platform_{agent.pk}_{secrets.token_hex(4)}'
    answer = call(client, 'POST', '/v1/secrets', {'name': name, 'secret': token})
    secret_id = _pick(answer, 'data', 'id') or answer.get('id')
    if not secret_id:
        found = call(client, 'GET', '/v1/secrets').get('data')
        secret_id = next(
            (item.get('id') for item in (found if isinstance(found, list) else [])
             if isinstance(item, dict) and item.get('name') == name),
            None,
        )
    if not secret_id:
        raise PublishError('Bland did not return the ID of the secret. Check its dashboard.')
    _save(agent, provider_secret_id=str(secret_id))


def _publish_name(client, agent):
    """Create the agent, or rename the existing one."""
    payload = {'name': agent_name(agent)}
    if agent.provider_agent_id:
        try:
            call(client, 'PATCH', f'/v2/agents/{agent.provider_agent_id}', payload)
            return
        except NotFound:
            pass  # Deleted in Bland, so it is created again.
    agent_id = _pick(call(client, 'POST', '/v2/agents', payload), 'data', 'agent', 'id')
    if not agent_id:
        raise PublishError('Bland sent an unexpected answer. Check its dashboard.')
    _save(agent, provider_agent_id=agent_id)


def publish(agent):
    """Raises PublishError when it did not work."""
    found = problems(agent)
    if found:
        raise PublishError(' '.join(found))
    new_fingerprint = fingerprint(agent)
    with new_client() as client:
        if tools_to_publish(agent):
            try:
                _publish_secret(client, agent)
            except SecretUnreadable as exc:
                raise PublishError(
                    'The agent token cannot be read with this ENCRYPTION_KEY.'
                ) from exc
        _publish_name(client, agent)
        address = f'/v2/agents/{agent.provider_agent_id}'
        # First saved as a version, then made live. Until then callers get the old version.
        answer = call(client, 'POST', f'{address}/publish', {
            'snapshot': agent_snapshot(agent, agent.provider_secret_id), 'bump': 'patch',
        })
        version_id = _pick(answer, 'data', 'version', 'id')
        if not version_id:
            raise PublishError('Bland sent an unexpected answer. Check its dashboard.')
        call(client, 'POST', f'{address}/promote', {'version_id': version_id})
    _save(agent, published_fingerprint=new_fingerprint, published_at=timezone.now())
