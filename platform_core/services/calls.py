"""Check Bland post-call webhooks and save the call."""

import hashlib
import hmac
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils.dateparse import parse_datetime

from ..models import Agent, Call, PhoneNumber


def is_genuine(body, signature):
    """The signature is the sha256 HMAC of the exact body. It has no time in it."""
    secret = settings.BLAND_WEBHOOK_SECRET
    # Bland sends an empty signature when the account has no signing secret.
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.strip().encode())


def save_call(event):
    """Return the saved call, or None when the event is not a finished call of our agents."""
    call_id = event.get('call_id')
    # Bland can also report steps during a call. Only the final report is complete.
    if not call_id or event.get('completed') is not True:
        return None
    agent = _agent_of(event)
    if agent is None:
        return None

    summary = str(event.get('summary') or '').strip()
    values = {
        'agent': agent,
        'caller_phone': str(event.get('from') or '')[:32],
        'direction': 'outbound' if event.get('inbound') is False else 'inbound',
        'started_at': _moment(event.get('started_at') or event.get('created_at')),
        'duration_seconds': _seconds(event),
        'result': str(event.get('status') or 'unknown')[:20],
        'title': summary.split('. ')[0][:200],
        'summary': summary,
        'end_reason': _end_reason(event)[:200],
        'cost_usd': _money(event.get('price')),
    }
    transcript = _transcript(event.get('transcripts'), agent.name)
    if transcript:  # A repeated report can come without it. Then keep the saved one.
        values['transcript'] = transcript
    # Bland may send the same call again, so the call ID decides.
    call, _ = Call.objects.update_or_create(
        conversation_id=str(call_id)[:100], defaults=values
    )
    return call


def _agent_of(event):
    """Bland does not send the agent, but the called number tells who answered."""
    number = PhoneNumber.objects.filter(phone_number=str(event.get('to') or '-')).first()
    if number is None or not number.connected_agent_id:
        return None
    return Agent.objects.filter(provider_agent_id=number.connected_agent_id).first()


def _end_reason(event):
    if event.get('error_message'):
        return str(event['error_message'])
    if event.get('transferred_to'):
        return f'Transferred to {event["transferred_to"]}'
    ended_by = str(event.get('call_ended_by') or '')
    return f'Ended by {ended_by.lower()}' if ended_by else ''


def _transcript(turns, agent_name):
    speakers = {'assistant': agent_name, 'user': 'Caller'}
    lines = []
    for turn in turns if isinstance(turns, list) else []:
        if isinstance(turn, dict) and turn.get('text') and turn.get('user') in speakers:
            lines.append(f'{speakers[turn["user"]]}: {str(turn["text"]).strip()}')
    return '\n'.join(lines)


def _moment(text):
    try:
        return parse_datetime(str(text or ''))
    except ValueError:
        return None


def _seconds(event):
    """"corrected_duration" is in seconds, "call_length" in minutes."""
    exact = _number(event.get('corrected_duration'))
    if exact is None:
        exact = (_number(event.get('call_length')) or 0) * 60
    return max(0, round(exact))


def _money(value):
    amount = _number(value)
    return amount if amount is None or abs(amount) < 10_000 else None


def _number(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and abs(number) < 1_000_000 else None
