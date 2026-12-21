"""Run one configured tool for an agent and return only what the agent may see."""

import json
import math
import time
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx

from ..models import ApiConnection, Tool, ToolCall, ToolParameter
from . import http_client
from .crypto import SecretUnreadable

MAX_TEXT = 2000
MAX_LIST_ITEMS = 10
MAX_FIELD_NAMES = 60

Outcome = ToolCall.Outcome

MESSAGES = {
    Outcome.UNKNOWN_TOOL: 'This tool is not available. Tell the caller you cannot do this now.',
    Outcome.NOT_FOUND: 'No matching record was found. Check the details with the caller once.',
    Outcome.REJECTED: 'The system did not accept these details. Check them with the caller.',
    Outcome.UNAVAILABLE: (
        'The system is not available right now. Nothing was done. Apologize and do not guess.'
    ),
    Outcome.UNCERTAIN: (
        'It is not known whether this was completed. Do not try again. '
        'Tell the caller that the team will check it.'
    ),
}


@dataclass
class ToolResult:
    outcome: str
    message: str
    data: dict = field(default_factory=dict)
    http_status: int | None = None
    detail: str = ''
    duration_ms: int = 0
    # Names only, to help an admin fill in "Response fields". The agent never gets them.
    answer_fields: list = field(default_factory=list)

    @property
    def success(self):
        return self.outcome == Outcome.SUCCESS

    @property
    def outcome_label(self):
        return Outcome(self.outcome).label

    def for_agent(self):
        return {'success': self.success, 'message': self.message, 'data': self.data}


class BadValue(Exception):
    pass


class MissingInformation(Exception):
    def __init__(self, names):
        super().__init__(', '.join(names))


class SecretMissing(Exception):
    pass


def failure(outcome, http_status=None, detail=''):
    return ToolResult(outcome, MESSAGES[outcome], http_status=http_status, detail=detail)


def run_tool(agent, tool_name, arguments, *, caller_phone='', conversation_id=''):
    tool = agent.available_tools().filter(name=tool_name).first()
    return _run_and_log(
        tool, arguments, caller_phone,
        agent=agent, tool_name=tool_name[:60], conversation_id=conversation_id[:100],
    )


def test_tool(tool, arguments, *, caller_phone=''):
    """Run a tool from the admin panel. This is a real call to the client's API."""
    return _run_and_log(tool, arguments, caller_phone, tool_name=tool.name, is_test=True)


def preview_tool(tool, arguments, *, caller_phone=''):
    """Describe the request that would be sent, without the secret. Sends nothing."""
    try:
        request = _build_request(tool, arguments, caller_phone)
    except MissingInformation as exc:
        return f'Not possible: missing or wrong value for {exc}.'
    except SecretMissing:
        return 'Not possible: the connection has no key, token or password saved.'
    except SecretUnreadable as exc:
        return f'Not possible: {exc}'
    types = ApiConnection.AuthType
    connection = tool.connection
    login = {
        types.NONE: 'no login',
        types.API_KEY: f'{connection.header_name}: (hidden)',
        types.BEARER: 'Authorization: Bearer (hidden)',
        types.BASIC: f'username {connection.username}, password (hidden)',
    }[connection.auth_type]
    url = httpx.URL(request['url'], params=request['params'] or None)
    body = 'none' if request['json'] is None else json.dumps(
        request['json'], indent=2, ensure_ascii=False
    )
    return f"{request['method']} {url}\nLogin: {login}\nJSON body: {body}"


def _run_and_log(tool, arguments, caller_phone, **log):
    started = time.monotonic()
    if tool is None:
        result = failure(Outcome.UNKNOWN_TOOL)
    else:
        result = _run(tool, arguments, caller_phone)
    result.duration_ms = round((time.monotonic() - started) * 1000)
    ToolCall.objects.create(
        tool=tool,
        outcome=result.outcome,
        http_status=result.http_status,
        detail=result.detail[:200],
        arguments=_masked_arguments(tool, arguments),
        duration_ms=result.duration_ms,
        **log,
    )
    return result


def _build_request(tool, arguments, caller_phone):
    values, problems = _collect_values(tool, arguments, caller_phone)
    if problems:
        raise MissingInformation(problems)
    headers, auth = _login(tool.connection)
    locations = ToolParameter.Location
    path = tool.path
    for name, value in values[locations.PATH].items():
        path = path.replace(f'{{{name}}}', quote(_as_text(value), safe=''))
    has_body = tool.method in {Tool.Method.POST, Tool.Method.PUT, Tool.Method.PATCH}
    return {
        'method': tool.method,
        'url': tool.connection.base_url.rstrip('/') + path,
        'headers': headers,
        'params': {key: _as_text(value) for key, value in values[locations.QUERY].items()},
        'json': values[locations.BODY] if has_body or values[locations.BODY] else None,
        'auth': auth,
        'timeout': tool.connection.timeout_seconds,
    }


def _run(tool, arguments, caller_phone):
    try:
        request = _build_request(tool, arguments, caller_phone)
    except MissingInformation as exc:
        return ToolResult(
            Outcome.MISSING_INFORMATION, f'Ask the caller for a correct value for: {exc}.'
        )
    except SecretMissing:
        return failure(Outcome.UNAVAILABLE, detail='secret_missing')
    except SecretUnreadable:
        return failure(Outcome.UNAVAILABLE, detail='secret_unreadable')

    # When a call that changes something breaks halfway, nobody knows if it was done.
    broken = Outcome.UNAVAILABLE if tool.method == Tool.Method.GET else Outcome.UNCERTAIN
    try:
        status, raw = http_client.send(request.pop('method'), request.pop('url'), **request)
    except http_client.CallFailed as exc:
        return failure(broken if exc.sent else Outcome.UNAVAILABLE, detail=exc.reason)

    if 200 <= status < 300:
        return _success(tool, status, raw)
    if status in {404, 410}:
        return failure(Outcome.NOT_FOUND, status)
    if status in {400, 409, 422}:
        return failure(Outcome.REJECTED, status)
    if status >= 500:
        return failure(broken, status)
    # Wrong login, redirect, rate limit and so on: the API refused, so nothing was done.
    return failure(Outcome.UNAVAILABLE, status, detail='refused_by_api')


def _collect_values(tool, arguments, caller_phone):
    sources = ToolParameter.Source
    values = {location: {} for location in ToolParameter.Location.values}
    problems = []
    for parameter in tool.parameters.all():
        if parameter.source == sources.FIXED:
            raw = parameter.fixed_value
        elif parameter.source == sources.CALLER_PHONE:
            raw = caller_phone
        else:
            raw = arguments.get(parameter.name)
        if isinstance(raw, str):
            raw = raw.strip()
        if raw is None or raw == '':
            if parameter.required:
                problems.append(parameter.name)
            continue
        try:
            value = _convert(raw, parameter.data_type)
        except BadValue:
            problems.append(parameter.name)
            continue
        if parameter.location == ToolParameter.Location.PATH:
            # "." and ".." would change the path itself.
            if _as_text(value) in {'.', '..'}:
                problems.append(parameter.name)
                continue
            key = parameter.name
        else:
            key = parameter.api_name or parameter.name
        values[parameter.location][key] = value
    return values, problems


def _convert(raw, data_type):
    types = ToolParameter.DataType
    if not isinstance(raw, (str, int, float)) or len(str(raw)) > MAX_TEXT:
        raise BadValue
    if data_type == types.BOOLEAN:
        value = {'true': True, 'yes': True, 'false': False, 'no': False}.get(str(raw).lower())
        if value is None:
            raise BadValue
        return value
    if isinstance(raw, bool):
        raise BadValue
    if data_type == types.STRING:
        return str(raw)
    try:
        number = float(raw)
        if not math.isfinite(number):
            raise BadValue
        if data_type == types.NUMBER:
            return number
        if isinstance(raw, float) and not raw.is_integer():
            raise BadValue
        return int(raw)
    except (ValueError, OverflowError) as exc:
        raise BadValue from exc


def _as_text(value):
    return str(value).lower() if isinstance(value, bool) else str(value)


def _login(connection):
    types = ApiConnection.AuthType
    if connection.auth_type != types.NONE and not connection.has_secret:
        raise SecretMissing
    secret = connection.get_secret()
    if connection.auth_type == types.API_KEY:
        return {connection.header_name: secret}, None
    if connection.auth_type == types.BEARER:
        return {'Authorization': f'Bearer {secret}'}, None
    if connection.auth_type == types.BASIC:
        return {}, (connection.username, secret)
    return {}, None


def _success(tool, status, raw):
    try:
        answer = json.loads(raw) if raw else None
    except ValueError:
        answer = None
    data = {}
    for path in tool.response_field_list:
        value = _pick(answer, path.split('.'))
        if value is not None:
            data[path] = value
    if tool.response_field_list and not data:
        message = 'The request succeeded but gave no details. Do not guess them.'
        result = ToolResult(Outcome.SUCCESS, message, {}, status, 'no_expected_fields')
    else:
        result = ToolResult(Outcome.SUCCESS, 'Done.', data, status)
    result.answer_fields = _field_names(answer)[:MAX_FIELD_NAMES]
    return result


def _field_names(value, prefix=''):
    if isinstance(value, list):
        return _field_names(value[0], prefix) if value else [prefix] if prefix else []
    if not isinstance(value, dict):
        return [prefix] if prefix else []
    names = []
    for key, item in value.items():
        names += _field_names(item, f'{prefix}.{key}' if prefix else str(key))
        if len(names) >= MAX_FIELD_NAMES:
            break
    return names


def _pick(value, keys):
    """Follow order.status; for a list, collect the field of every item."""
    if not keys:
        return _shorten(value)
    key, rest = keys[0], keys[1:]
    if isinstance(value, dict):
        return _pick(value.get(key), rest)
    if isinstance(value, list):
        if key.isdigit():
            index = int(key)
            return _pick(value[index], rest) if index < len(value) else None
        found = [_pick(item, keys) for item in value[:MAX_LIST_ITEMS]]
        return [item for item in found if item is not None] or None
    return None


def _shorten(value):
    if isinstance(value, str):
        return value[:MAX_TEXT]
    if isinstance(value, list):
        return [_shorten(item) for item in value[:MAX_LIST_ITEMS]]
    if isinstance(value, dict):
        return {key: _shorten(item) for key, item in value.items()}
    return value


def _masked_arguments(tool, arguments):
    """Keep only the first character, enough to see that a value was given."""
    if tool is None:
        return {}
    known = {parameter.name for parameter in tool.parameters.all()}
    return {
        name: f'{str(value)[:1]}***' for name, value in arguments.items()
        if name in known and value not in (None, '')
    }
