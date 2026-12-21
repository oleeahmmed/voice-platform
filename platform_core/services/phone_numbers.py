"""Connect a Twilio number to an agent through ElevenLabs."""

from django.utils import timezone

from . import elevenlabs
from .crypto import SecretUnreadable
from .elevenlabs import PublishError


def problems(number):
    found = elevenlabs.key_problems()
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
    label = number.label or number.phone_number
    old_id = number.provider_phone_id
    with elevenlabs.new_client() as client:
        new_id = elevenlabs.update_or_create(
            client,
            old_id and f'/v1/convai/phone-numbers/{old_id}',
            {'agent_id': agent_id, 'label': label},
            '/v1/convai/phone-numbers',
            {
                'provider': 'twilio',
                'phone_number': number.phone_number,
                'label': label,
                'sid': number.twilio_account_sid,
                'token': token,
                'agent_id': agent_id,
                'enable_sms': False,
            },
            'phone_number_id',
        )
    if new_id:
        number.provider_phone_id = new_id
    number.connected_agent_id = agent_id or ''
    number.connected_at = timezone.now()
    number.save(update_fields=['provider_phone_id', 'connected_agent_id', 'connected_at'])


def status(number):
    if not number.provider_phone_id:
        return 'Not connected'
    wanted = number.agent.provider_agent_id if number.agent else ''
    if number.connected_agent_id != wanted:
        return 'Changed. Press Connect again to use the change.'
    if not wanted:
        return 'Connected to ElevenLabs, but no agent answers'
    return f'Connected. {number.agent.name} answers this number.'
