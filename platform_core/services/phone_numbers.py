"""Connect a Twilio number to an agent in Fish Audio."""

from django.utils import timezone

from . import fish, twilio
from .crypto import SecretUnreadable
from .fish import PublishError

DEFAULT_SIP_URI = 'sip:sip.fish.audio;transport=tcp'


def problems(number):
    found = fish.key_problems()
    if number.agent is None:
        if not number.provider_phone_id:
            found.append('Choose an agent first.')
    elif not number.agent.provider_agent_id:
        found.append('Publish the agent first.')
    if not number.encrypted_twilio_token:
        found.append('Enter the Twilio Auth Token first.')
    return found


def connect(number):
    """Import the number, or change which agent answers it."""
    found = problems(number)
    if found:
        raise PublishError(' '.join(found))
    try:
        token = number.get_twilio_token()
    except SecretUnreadable as exc:
        raise PublishError(str(exc)) from exc

    agent_id = number.agent.provider_agent_id if number.agent else None
    values = {'agent_id': agent_id, 'label': number.label or number.phone_number}
    with fish.new_client() as client:
        answer = fish.update_or_create(
            client, number.provider_phone_id, '/v1/agent/phone-numbers',
            values,
            {
                **values,
                'provider': 'sip',
                'phone_number': number.phone_number,
                'inbound_allowed_addresses': twilio.SIGNALING_ADDRESSES,
            },
            'phone_number_id',
        )
    number.provider_phone_id = answer['phone_number_id']
    number.save(update_fields=['provider_phone_id'])

    # Last, so Twilio sends calls only when Fish Audio is ready for them.
    twilio.route_to_sip(number, token, answer.get('sip_origination_uri') or DEFAULT_SIP_URI)
    number.connected_agent_id = agent_id or ''
    number.connected_at = timezone.now()
    number.save(update_fields=['connected_agent_id', 'connected_at'])


def status(number):
    if not number.connected_at:
        return 'Not connected'
    wanted = number.agent.provider_agent_id if number.agent else ''
    if number.connected_agent_id != wanted:
        return 'Changed. Press Connect again to use the change.'
    if not wanted:
        return 'Connected to Fish Audio, but no agent answers'
    return f'Connected. {number.agent.name} answers this number.'
