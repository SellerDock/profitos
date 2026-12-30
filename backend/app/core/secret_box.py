"""Encryption at rest for sales channel credentials (Empik, Shopify)."""
import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import settings

_PREFIX = "enc:v1:"
_INFO = b"profitos-channel-credentials-v1"
_UNREADABLE = "Nie można odczytać zapisanego klucza API. Połącz konto ponownie."


class SecretBoxError(Exception):
    """A stored secret cannot be decrypted. The message never contains the secret."""


def _fernet() -> Fernet:
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO).derive(
        settings.SECRET_KEY.encode("utf-8")
    )
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_secret(value: str) -> str:
    return _PREFIX + _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str | None) -> str:
    if not value or not value.startswith(_PREFIX):
        raise SecretBoxError(_UNREADABLE)
    try:
        return _fernet().decrypt(value[len(_PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        raise SecretBoxError(_UNREADABLE) from None
