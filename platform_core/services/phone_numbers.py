"""Let an agent in Bland answer a number of the client's own Twilio account."""

from urllib.parse import quote

from django.conf import settings
from django.utils import timezone

from . import bland
from .bland import PublishError
from .crypto import SecretUnreadable


def problems(number):
    found = bland.key_problems()
    if number.agent is None:
        if not number.provider_phone_id:
            found.append('Choose an agent first.')
    elif not number.agent.published_at:
        found.append('Publish the agent first.')
    if not number.encrypted_twilio_token:
        found.append('Enter the Twilio Auth Token first.')
    if settings.PUBLIC_BASE_URL and not settings.BLAND_WEBHOOK_SECRET:
        found.append(
            'BLAND_WEBHOOK_SECRET is empty, so finished calls would not appear in "Calls". '
            'Generate the signing secret in Bland: Settings, Organization, Webhook.'
        )
    return found


def connect(number):
    """Import the number, or change which agent answers it."""
    found = problems(number)
    if found:
        raise PublishError(' '.join(found))
    agent_id = number.agent.provider_agent_id if number.agent else ''
    numbers = {'inbound_numbers': [number.phone_number]}
    with bland.new_client() as client:
        headers = {'encrypted_key': _account_key(client, number)}
        if not number.provider_phone_id:
            _import(client, number, headers)
        if agent_id:
            bland.call(client, 'POST', f'/v2/agents/{agent_id}/inbound/attach', numbers)
        elif number.connected_agent_id:
            bland.call(
                client, 'POST', f'/v2/agents/{number.connected_agent_id}/inbound/detach', numbers
            )
        # Saved now: if the last step fails, Bland already uses this agent.
        number.connected_agent_id = agent_id
        number.connected_at = None
        number.save(update_fields=['connected_agent_id', 'connected_at'])
        if agent_id and settings.PUBLIC_BASE_URL:
            # Only these keys. Others, such as "prompt", would disconnect the agent.
            bland.call(client, 'POST', _address(number), {
                'webhook': f'{settings.PUBLIC_BASE_URL.rstrip("/")}/api/webhooks/bland/',
                'timezone': number.agent.business.timezone,
            }, headers)
    number.connected_at = timezone.now()
    number.save(update_fields=['connected_at'])


def _address(number):
    return f'/v1/inbound/{quote(number.phone_number, safe="")}'


def _account_key(client, number):
    """Bland gives a key for the Twilio account once. All later requests need it."""
    try:
        key = number.get_provider_key()
        token = number.get_twilio_token()
    except SecretUnreadable as exc:
        raise PublishError(str(exc)) from exc
    if key:
        return key
    answer = bland.call(client, 'POST', '/v1/accounts', {
        'account_sid': number.twilio_account_sid, 'auth_token': token,
    })
    key = answer.get('encrypted_key')
    if not key:
        raise PublishError('Bland did not accept the Twilio account. Check the SID and token.')
    number.set_provider_key(key)
    number.save(update_fields=['encrypted_provider_key'])
    return key


def _import(client, number, headers):
    answer = bland.call(
        client, 'POST', '/v1/inbound/insert', {'numbers': [number.phone_number]}, headers
    )
    if number.phone_number not in (answer.get('inserted') or []):
        try:
            # Bland also leaves out a number that is already in the account.
            bland.call(client, 'GET', _address(number), headers=headers)
        except PublishError as exc:
            raise PublishError(
                'Bland could not import the number. Check that it belongs to this Twilio account.'
            ) from exc
    number.provider_phone_id = number.phone_number
    number.save(update_fields=['provider_phone_id'])


def status(number):
    if not number.provider_phone_id:
        return 'Not connected'
    wanted = number.agent.provider_agent_id if number.agent else ''
    if number.connected_agent_id != wanted or not number.connected_at:
        return 'Changed or not finished. Press Connect again.'
    if not wanted:
        return 'Connected to Bland, but no agent answers'
    return f'Connected. {number.agent.name} answers this number.'
