"""Encryption at rest for wallet secrets.

WALLET_ENCRYPTION_KEYS holds one or more Fernet keys. The first key encrypts; every key can
decrypt, so a new key can be placed first and older rows re-encrypted with
``manage.py rotate_wallet_encryption``.
"""

import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models


CIPHERTEXT_PREFIX = 'enc:v1:'


class SecretDecryptionError(Exception):
    """Raised when a stored secret cannot be decrypted with the configured keys."""


def _configured_keys():
    keys = tuple(
        str(key).strip()
        for key in (getattr(settings, 'WALLET_ENCRYPTION_KEYS', None) or ())
        if str(key).strip()
    )
    if keys:
        return keys
    if not getattr(settings, 'WALLET_ENCRYPTION_ALLOW_DERIVED_KEY', False):
        raise ImproperlyConfigured('WALLET_ENCRYPTION_KEYS is required when DJANGO_DEBUG is off.')
    digest = hashlib.sha256(f'defitome-wallet-development:{settings.SECRET_KEY}'.encode('utf-8')).digest()
    return (base64.urlsafe_b64encode(digest).decode('ascii'),)


@lru_cache(maxsize=4)
def _cipher(keys):
    try:
        return MultiFernet([Fernet(key) for key in keys])
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured(
            'WALLET_ENCRYPTION_KEYS must contain comma-separated Fernet keys.'
        ) from exc


def is_encrypted(value):
    return isinstance(value, str) and value.startswith(CIPHERTEXT_PREFIX)


def encrypt_secret(value):
    """Encrypt a secret. Empty values stay empty."""
    if value in (None, ''):
        return value
    token = _cipher(_configured_keys()).encrypt(str(value).encode('utf-8'))
    return CIPHERTEXT_PREFIX + token.decode('ascii')


def decrypt_secret(value):
    """Decrypt a stored secret. Values written before encryption are returned unchanged."""
    if not is_encrypted(value):
        return value
    try:
        token = value[len(CIPHERTEXT_PREFIX):].encode('ascii')
        return _cipher(_configured_keys()).decrypt(token).decode('utf-8')
    except (InvalidToken, UnicodeError) as exc:
        raise SecretDecryptionError(
            'A stored wallet secret cannot be decrypted. '
            'Check that WALLET_ENCRYPTION_KEYS still includes the key that encrypted it.'
        ) from exc


class EncryptedTextField(models.TextField):
    """Text that is encrypted in the database and plaintext on model instances."""

    description = 'Encrypted text'

    def get_lookup(self, lookup_name):
        # Ciphertext is randomized, so comparing it in a query can never match.
        return super().get_lookup(lookup_name) if lookup_name == 'isnull' else None

    def from_db_value(self, value, expression, connection):
        return decrypt_secret(value)

    def to_python(self, value):
        return decrypt_secret(super().to_python(value))

    def get_db_prep_save(self, value, connection):
        if hasattr(value, 'as_sql'):
            # Expressions such as bulk_update's CASE prepare their own literal values.
            return value
        return encrypt_secret(super().get_db_prep_save(value, connection))

    def value_to_string(self, obj):
        # Keep dumpdata output encrypted.
        return encrypt_secret(self.value_from_object(obj))
