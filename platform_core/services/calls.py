"""Check Fish Audio post-call webhooks and save the call."""

import hashlib
import hmac
import time

from django.utils.dateparse import parse_datetime

from ..models import Agent, Call, ProviderWebhook
from .crypto import SecretUnreadable

MAX_AGE_SECONDS = 5 * 60


def is_genuine(body, header, now=None):
    """The header looks like: t=1784808000,v1=<sha256 of "t.body">. It can have several v1."""
    parts = [part.strip().partition('=') for part in header.split(',')]
    times = [value for key, _, value in parts if key == 't']
    signatures = [value for key, _, value in parts if key == 'v1' and value]
    if len(times) != 1 or not (times[0].isascii() and times[0].isdigit()):
        return False
    sent_at = times[0]
    if abs((now or time.time()) - int(sent_at)) > MAX_AGE_SECONDS:
        return False
    for webhook in ProviderWebhook.objects.all():
        try:
            secret = webhook.get_secret()
        except SecretUnreadable:
            continue
        expected = hmac.new(
            secret.encode(), sent_at.encode() + b'.' + body, hashlib.sha256
        ).hexdigest()
        if any(hmac.compare_digest(expected.encode(), item.encode()) for item in signatures):
            return True
    return False


def save_call(event):
    """Return the saved call, or None when the event is not about one of our agents."""
    session = event.get('session')
    # "call.analyzed" is the last event of every call and the only one with the transcript.
    if event.get('event') != 'call.analyzed' or not isinstance(session, dict):
        return None
    session_id = session.get('session_id')
    agent = Agent.objects.filter(provider_agent_id=session.get('agent_id') or '-').first()
    if agent is None or not session_id:
        return None

    analysis = event.get('analysis') or {}
    is_phone = session.get('source') == 'phone'
    values = {
        'agent': agent,
        'caller_phone': str(session.get('caller_number') or '')[:32],
        'direction': str(session.get('direction') or 'phone')[:20] if is_phone else 'browser',
        'started_at': _moment(session.get('started_at')),
        'duration_seconds': _whole_number(session.get('duration_seconds')),
        'result': str(_named(analysis.get('criteria_results'), 'caller_helped', 'result') or 'unknown')[:20],
        'title': str(_named(analysis.get('data'), 'call_title', 'value') or '')[:200],
        'summary': str(analysis.get('summary') or ''),
        'end_reason': str(session.get('end_reason') or '')[:200],
    }
    transcript = _transcript(event.get('items'), agent.name)
    if transcript:  # A repeated analysis can come without it. Then keep the saved one.
        values['transcript'] = transcript
    # Fish Audio may send the same call again, so the session ID decides.
    call, _ = Call.objects.update_or_create(
        conversation_id=str(session_id)[:100], defaults=values
    )
    return call


def _named(entries, name, key):
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and entry.get('name') == name:
            return entry.get(key)
    return None


def _transcript(items, agent_name):
    speakers = {'assistant': agent_name, 'user': 'Caller'}
    lines = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get('type') == 'message' and item.get('content'):
            speaker = speakers.get(item.get('role'))
            if speaker:
                lines.append(f'{speaker}: {item["content"]}')
    return '\n'.join(lines)


def _moment(text):
    try:
        return parse_datetime(str(text or ''))
    except ValueError:
        return None


def _whole_number(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0
