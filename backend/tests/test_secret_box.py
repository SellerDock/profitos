import pytest

from app.core.config import settings
from app.core.secret_box import SecretBoxError, decrypt_secret, encrypt_secret


def test_roundtrip_is_prefixed_and_not_plaintext():
    stored = encrypt_secret("klucz-ąę-123")
    assert stored.startswith("enc:v1:") and "klucz" not in stored
    assert decrypt_secret(stored) == "klucz-ąę-123"


@pytest.mark.parametrize("value", [None, "", "plain-token", "enc:v1:garbage", "enc:v1:ą"])
def test_unreadable_values_raise_without_echoing_them(value):
    with pytest.raises(SecretBoxError) as error:
        decrypt_secret(value)
    assert str(error.value) == "Nie można odczytać zapisanego klucza API. Połącz konto ponownie."


def test_another_secret_key_cannot_decrypt(monkeypatch):
    stored = encrypt_secret("token")
    monkeypatch.setattr(settings, "SECRET_KEY", "another-key-0123456789abcdef0123456789")
    with pytest.raises(SecretBoxError):
        decrypt_secret(stored)
