"""Check ElevenLabs post-call webhooks and save the call."""

import hashlib
import hmac
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from ..models import Agent, Call, ProviderWebhook
from .crypto import SecretUnreadable

MAX_AGE_SECONDS = 30 * 60


def is_genuine(body, header, now=None):
    """The header looks like: t=1739537297,v0=<sha256 of "t.body">."""
    parts = dict(part.split('=', 1) for part in header.split(',') if '=' in part)
    sent_at, signature = parts.get('t', ''), parts.get('v0', '')
    if not (sent_at.isascii() and sent_at.isdigit()) or not signature:
        return False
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
        if hmac.compare_digest(expected.encode(), signature.encode()):
            return True
    return False


def save_call(event):
    """Return the saved call, or None when the event is not about one of our agents."""
    data = event.get('data')
    if event.get('type') != 'post_call_transcription' or not isinstance(data, dict):
        return None
    conversation_id = data.get('conversation_id')
    agent = Agent.objects.filter(provider_agent_id=data.get('agent_id') or '-').first()
    if agent is None or not conversation_id:
        return None

    metadata = data.get('metadata') or {}
    analysis = data.get('analysis') or {}
    phone_call = metadata.get('phone_call') or {}
    # ElevenLabs may send the same call again, so the conversation ID decides.
    call, _ = Call.objects.update_or_create(
        conversation_id=str(conversation_id)[:100],
        defaults={
            'agent': agent,
            'caller_phone': str(phone_call.get('external_number') or '')[:32],
            'direction': str(phone_call.get('direction') or 'browser')[:20],
            'started_at': _moment(metadata.get('start_time_unix_secs')),
            'duration_seconds': _whole_number(metadata.get('call_duration_secs')),
            'result': str(analysis.get('call_successful') or 'unknown')[:20],
            'title': str(analysis.get('call_summary_title') or '')[:200],
            'summary': str(analysis.get('transcript_summary') or ''),
            'end_reason': str(metadata.get('termination_reason') or '')[:200],
            'cost_usd': _money(metadata.get('cost_fiat')),
            'transcript': _transcript(data.get('transcript'), agent.name),
        },
    )
    return call


def _transcript(turns, agent_name):
    lines = []
    for turn in turns if isinstance(turns, list) else []:
        if isinstance(turn, dict) and turn.get('message'):
            speaker = agent_name if turn.get('role') == 'agent' else 'Caller'
            lines.append(f'{speaker}: {turn["message"]}')
    return '\n'.join(lines)


def _moment(seconds):
    try:
        return datetime.fromtimestamp(int(seconds), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _whole_number(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _money(value):
    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() and abs(amount) < 10_000 else None
    except InvalidOperation:
        return None
