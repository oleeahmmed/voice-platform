"""Send the calls of a Twilio number to Fish Audio over a SIP trunk."""

import httpx

from .fish import PublishError

NUMBERS_URL = 'https://api.twilio.com/2010-04-01'
TRUNKS_URL = 'https://trunking.twilio.com/v1/Trunks'
TRUNK_NAME = 'voice-platform-fish'

# Twilio cannot log in to a SIP server, so Fish Audio recognizes it by address.
# https://www.twilio.com/docs/sip-trunking/ip-addresses (signaling, checked 2026-12-23)
SIGNALING_ADDRESSES = [
    '54.172.60.0/30',  # Virginia
    '54.244.51.0/30',  # Oregon
    '54.171.127.192/30',  # Ireland
    '35.156.191.128/30',  # Frankfurt
    '54.65.63.192/30',  # Tokyo
    '54.169.127.128/30',  # Singapore
    '54.252.254.64/30',  # Sydney
    '177.71.206.192/30',  # Sao Paulo
]


def new_client(account_sid, token):
    return httpx.Client(auth=(account_sid, token), timeout=30)


def route_to_sip(number, token, sip_uri):
    """Every step looks first at what exists, so repeating it changes nothing."""
    account = f'{NUMBERS_URL}/Accounts/{number.twilio_account_sid}'
    with new_client(number.twilio_account_sid, token) as client:
        found = _call(
            client, 'GET', f'{account}/IncomingPhoneNumbers.json',
            params={'PhoneNumber': number.phone_number},
        ).get('incoming_phone_numbers', [])
        # Twilio also returns numbers that only contain the searched one.
        twilio_number = next(
            (item for item in found if item['phone_number'] == number.phone_number), None
        )
        if twilio_number is None:
            raise PublishError('This Twilio account does not have this number.')
        trunk_sid = _trunk(client, sip_uri)
        if twilio_number.get('trunk_sid') != trunk_sid:
            _call(
                client, 'POST', f'{account}/IncomingPhoneNumbers/{twilio_number["sid"]}.json',
                data={'TrunkSid': trunk_sid},
            )


def _trunk(client, sip_uri):
    trunks = _call(client, 'GET', TRUNKS_URL, params={'PageSize': 1000}).get('trunks', [])
    trunk = next((item for item in trunks if item['friendly_name'] == TRUNK_NAME), None)
    if trunk is None:
        trunk = _call(client, 'POST', TRUNKS_URL, data={
            'FriendlyName': TRUNK_NAME,
            'TransferMode': 'enable-all',  # Needed to transfer a caller to a person
        })
    urls_path = f'{TRUNKS_URL}/{trunk["sid"]}/OriginationUrls'
    urls = _call(client, 'GET', urls_path).get('origination_urls', [])
    if not any(item['sip_url'] == sip_uri and item['enabled'] for item in urls):
        _call(client, 'POST', urls_path, data={
            'FriendlyName': 'Fish Audio', 'SipUrl': sip_uri,
            'Weight': 10, 'Priority': 10, 'Enabled': 'true',
        })
    return trunk['sid']


def _call(client, method, url, **kwargs):
    try:
        response = client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise PublishError('Could not reach Twilio. Press Connect again later.') from exc
    if response.status_code in {401, 403}:
        raise PublishError('Twilio refused the login. Check the Account SID and Auth Token.')
    try:
        answer = response.json()
    except ValueError:
        answer = {}
    if not response.is_success:
        raise PublishError(
            f'Twilio error {response.status_code}. {str(answer.get("message") or "")[:300]}'
        )
    return answer
