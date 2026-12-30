"""Sales channels other than Allegro (Empik, Shopify)."""
from __future__ import annotations

import json

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.secret_box import decrypt_secret, encrypt_secret
from app.models.account import Account
from app.services.channels.base import ChannelAuthError, ChannelClient, ChannelError
from app.services.channels.empik import EmpikClient
from app.services.channels.shopify import ShopifyClient


def build_client(account: Account, db: Session) -> ChannelClient:
    """Client for a stored account, with its decrypted credentials."""
    if not account.access_token:
        raise ChannelAuthError("Konto nie jest połączone. Połącz je w ustawieniach.")
    if account.channel == "empik":
        return EmpikClient(decrypt_secret(account.access_token), account.id)
    if account.channel != "shopify":
        raise ChannelError("Nieobsługiwany kanał sprzedaży.")
    token = decrypt_secret(account.access_token)
    if not account.api_credentials:
        return ShopifyClient(account.external_account_id, account.id, access_token=token)
    stored = account.api_credentials
    credentials = json.loads(decrypt_secret(stored))
    account_id = account.id

    def save_token(new_token: str, expires_at) -> None:
        # Conditional, so a refresh cannot reconnect an account disconnected meanwhile.
        result = db.execute(
            update(Account)
            .where(Account.id == account_id, Account.api_credentials == stored,
                   Account.access_token.isnot(None))
            .values(access_token=encrypt_secret(new_token), token_expires_at=expires_at)
        )
        db.commit()
        if not result.rowcount:
            raise ChannelAuthError("Konto zostało w międzyczasie odłączone lub zmienione.")

    return ShopifyClient(
        account.external_account_id, account_id, access_token=token,
        client_id=credentials["client_id"], client_secret=credentials["client_secret"],
        token_expires_at=account.token_expires_at, on_token=save_token,
    )
