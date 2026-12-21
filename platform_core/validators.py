import re
from urllib.parse import urlsplit
from zoneinfo import available_timezones

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator, URLValidator

LOCAL_HOSTS = {'localhost', '127.0.0.1'}
PLACEHOLDER = re.compile(r'\{([a-z][a-z0-9_]*)\}')

phone_validator = RegexValidator(
    r'^\+[1-9]\d{7,14}$',
    'Use international format, for example +15125550101.',
)
twilio_sid_validator = RegexValidator(
    r'^AC[0-9a-fA-F]{32}$', 'The Account SID starts with AC and has 34 characters.'
)
identifier_validator = RegexValidator(
    r'^[a-z][a-z0-9_]{1,59}$',
    'Use small letters, numbers and _ only, for example order_status.',
)
header_validator = RegexValidator(
    r'^[A-Za-z][A-Za-z0-9-]*$', 'Use letters, numbers and - only, for example X-API-Key.'
)


def validate_timezone(value):
    if value not in available_timezones():
        raise ValidationError('Unknown timezone. Example: America/New_York.')


def validate_base_url(value):
    URLValidator(schemes=['http', 'https'])(value)
    parts = urlsplit(value)
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValidationError('Use only the address, without login, ? or #.')
    is_local_test = settings.DEBUG and parts.hostname in LOCAL_HOSTS
    if parts.scheme != 'https' and not is_local_test:
        raise ValidationError('The address must start with https://.')


def validate_path(value):
    if not value.startswith('/') or value.startswith('//'):
        raise ValidationError('The path must start with one /.')
    if '..' in value or re.search(r'[\s?#\\]', value):
        raise ValidationError('The path cannot contain spaces, "..", ?, # or \\.')
    if re.search(r'[{}]', PLACEHOLDER.sub('', value)):
        raise ValidationError('Write placeholders like {order_number}.')


def validate_response_fields(value):
    for line in value.split():
        if not re.fullmatch(r'[\w-]+(\.[\w-]+)*', line):
            raise ValidationError(f'"{line}" is not valid. Example: order.status')
