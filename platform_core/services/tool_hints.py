"""Tell the admin, in plain words, why a tool test did not work."""

from ..models import ToolCall

BY_DETAIL = {
    'secret_missing': 'The connection has no key, token or password. Add it in API connections.',
    'secret_unreadable': 'The saved key cannot be read. Enter it again in API connections.',
    'address_not_found': 'This address does not exist. Check the base URL for a typing mistake.',
    'address_not_allowed': 'The base URL points to an internal address, which is blocked.',
    'cannot_connect': 'Could not connect. Check the base URL and that the API is running.',
    'timeout': 'The API was too slow. Try again, or raise the timeout in the connection.',
    'answer_too_large': 'The API sent too much data. Use a more specific path.',
    'invalid_request_settings': 'The key or address contains a character that is not allowed.',
    'no_expected_fields': (
        'It worked, but none of the "Response fields" were in the answer. '
        'Compare them with the field names below.'
    ),
}
BY_STATUS = {
    400: 'The API did not accept the values. Check parameter names, types and location.',
    401: 'The API refused the login. Check the key and the login type.',
    403: 'The API refused the login, or this key has no permission for this action.',
    404: 'Either the record does not exist, or the path is wrong.',
    405: 'This path does not accept this method. Check GET or POST.',
    409: 'The API says this conflicts with something that already exists.',
    422: 'The API did not accept the values. Check parameter names, types and location.',
    429: 'Too many requests. Wait a little and try again.',
}


def explain(result):
    if result.detail in BY_DETAIL:
        return BY_DETAIL[result.detail]
    status = result.http_status
    if status in BY_STATUS:
        return BY_STATUS[status]
    if status and 300 <= status < 400:
        return 'The API redirects to another address. Use the final address, often with https or a / at the end.'
    if status and status >= 500:
        return "The client's API has an internal error. Contact its owner."
    if result.outcome == ToolCall.Outcome.MISSING_INFORMATION:
        return 'A value is empty or has the wrong type.'
    if not result.success:
        return 'The connection broke during the call. Try again later.'
    return ''
