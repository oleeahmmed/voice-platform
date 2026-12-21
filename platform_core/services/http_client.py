"""One careful HTTP call to a client's API.

- Only public addresses, so a wrong setting cannot reach the internal network.
- Connects to the exact address that was checked (DNS cannot change in between).
- No redirects, no retries, a hard time limit and a size limit.
"""

import ipaddress
import socket
import time

import httpx
from django.conf import settings

from ..validators import LOCAL_HOSTS

MAX_RESPONSE_BYTES = 1_000_000


class CallFailed(Exception):
    """`sent` tells whether the API may have received the request."""

    def __init__(self, reason, sent):
        super().__init__(reason)
        self.reason = reason
        self.sent = sent


def resolve_address(host):
    if settings.DEBUG and host in LOCAL_HOSTS:
        return '127.0.0.1'
    try:
        found = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)
    except OSError as exc:
        raise CallFailed('address_not_found', sent=False) from exc
    addresses = [item[4][0] for item in found]
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global or ip.is_multicast:
            raise CallFailed('address_not_allowed', sent=False)
    return addresses[0]


def new_client():
    return httpx.Client(follow_redirects=False, trust_env=False)


def send(method, url, *, headers, params, json, auth, timeout):
    """Return (status code, body bytes) or raise CallFailed."""
    deadline = time.monotonic() + timeout
    try:
        target = httpx.URL(url)
        host = target.host
        request_args = {
            'headers': {**headers, 'Host': target.netloc.decode()},
            'params': params or None,
            'json': json,
            'auth': auth,
            'timeout': timeout,
            # The certificate is still checked against the real host name.
            'extensions': {'sni_hostname': host},
        }
        target = target.copy_with(host=resolve_address(host))
        with new_client() as client, client.stream(method, target, **request_args) as response:
            body = b''
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_RESPONSE_BYTES:
                    raise CallFailed('answer_too_large', sent=True)
                if time.monotonic() > deadline:
                    raise CallFailed('timeout', sent=True)
            return response.status_code, body
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise CallFailed('cannot_connect', sent=False) from exc
    except httpx.TimeoutException as exc:
        raise CallFailed('timeout', sent=True) from exc
    except httpx.HTTPError as exc:
        raise CallFailed(type(exc).__name__, sent=True) from exc
    except (httpx.InvalidURL, ValueError) as exc:
        # For example a key with characters that are not allowed in a header.
        raise CallFailed('invalid_request_settings', sent=False) from exc
