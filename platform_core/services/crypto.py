"""Encrypt client secrets before they reach the database."""

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class SecretUnreadable(Exception):
    """The saved secret does not match the current ENCRYPTION_KEY."""


def encrypt(text):
    return Fernet(settings.ENCRYPTION_KEY).encrypt(text.encode()).decode()


def decrypt(token):
    try:
        return Fernet(settings.ENCRYPTION_KEY).decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise SecretUnreadable('Saved secret cannot be read. Enter it again.') from exc
