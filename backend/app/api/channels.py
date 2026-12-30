"""Connecting Empik and Shopify accounts. Credentials are accepted, never returned."""
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError

from app.core.secret_box import encrypt_secret
from app.core.tenant import TenantScope, get_scope
from app.models.account import Account
from app.schemas.account import AccountRead
from app.schemas.channel import ChannelConnectResult, EmpikConnect, ShopifyConnect
from app.services.channels.base import (
    ChannelAuthError,
    ChannelError,
    ChannelIdentity,
    ChannelInputError,
)
from app.services.channels.empik import EmpikClient
from app.services.channels.shopify import ShopifyClient
from app.services.dashboard_cache import clear_tenant

logger = logging.getLogger("apos.channels")

router = APIRouter(prefix="/channels", tags=["channels"])

_DEFAULT_COLORS = {"empik": "#c2185b", "shopify": "#5e8e3e"}


@router.post("/empik/connect", response_model=ChannelConnectResult, status_code=201)
def connect_empik(data: EmpikConnect, scope: TenantScope = Depends(get_scope)):
    target = _owned_target(scope, "empik", data.account_id)
    api_key = data.api_key.get_secret_value().strip()
    identity = _verify(lambda: EmpikClient(api_key))
    return _save(scope, "empik", identity, data, target, access_token=api_key)


@router.post("/shopify/connect", response_model=ChannelConnectResult, status_code=201)
def connect_shopify(data: ShopifyConnect, scope: TenantScope = Depends(get_scope)):
    target = _owned_target(scope, "shopify", data.account_id)
    token = data.access_token.get_secret_value().strip() if data.access_token else None
    client_id = (data.client_id or "").strip() or None
    client_secret = data.client_secret.get_secret_value().strip() if data.client_secret else None
    clients: list[ShopifyClient] = []

    def make_client() -> ShopifyClient:
        clients.append(ShopifyClient(
            data.shop, access_token=token or None, client_id=client_id,
            client_secret=client_secret or None,
        ))
        return clients[-1]

    identity = _verify(make_client)
    client = clients[-1]
    credentials = None
    expires_at = None
    if client_id:
        credentials = json.dumps({"client_id": client_id, "client_secret": client_secret})
        expires_at = client.token_expires_at
    return _save(
        scope, "shopify", identity, data, target, access_token=client.access_token,
        credentials=credentials, expires_at=expires_at,
    )


def _owned_target(scope: TenantScope, channel: str, account_id: int | None) -> Account | None:
    """The account being reconnected, checked before any credential leaves the server."""
    if account_id is None:
        return None
    account = scope.db.get(Account, account_id)
    scope.assert_owns(account)
    if account.channel != channel:
        raise HTTPException(409, "To konto należy do innego kanału sprzedaży.")
    return account


def _verify(make_client) -> ChannelIdentity:
    try:
        return make_client().verify()
    except (ChannelAuthError, ChannelInputError) as exc:
        raise HTTPException(400, str(exc))
    except ChannelError as exc:
        raise HTTPException(502, str(exc))


def _save(
    scope: TenantScope, channel: str, identity: ChannelIdentity, data, target: Account | None, *,
    access_token: str, credentials: str | None = None, expires_at=None,
) -> ChannelConnectResult:
    external_id = identity.external_id[:128]
    if target is not None and target.external_account_id != external_id:
        raise HTTPException(409, "Te dane dostępowe należą do innego sklepu. Dodaj go jako osobne konto.")
    account = target or scope.db.query(Account).filter(
        Account.tenant_id == scope.tenant_id,
        Account.channel == channel,
        Account.external_account_id == external_id,
    ).first()
    if account is None:
        account = Account(
            tenant_id=scope.tenant_id, channel=channel, external_account_id=external_id,
            name=identity.name[:255], color=_DEFAULT_COLORS[channel],
            allegro_client_id="", allegro_client_secret="",
        )
        scope.db.add(account)
    if data.name and data.name.strip():
        account.name = data.name.strip()
    if data.color:
        account.color = data.color
    account.access_token = encrypt_secret(access_token)
    account.api_credentials = encrypt_secret(credentials) if credentials else None
    account.refresh_token = None
    account.token_expires_at = expires_at
    try:
        scope.db.commit()
    except IntegrityError:
        scope.db.rollback()
        raise HTTPException(409, "To konto jest właśnie dodawane. Odśwież ustawienia.")
    clear_tenant(scope.tenant_id)
    scope.db.refresh(account)

    warnings = []
    if identity.currency != "PLN":
        warnings.append(
            f"Waluta sklepu to {identity.currency}. Kwoty w walutach innych niż PLN są pomijane w wynikach."
        )
    if channel == "shopify" and not identity.has_read_all_orders:
        warnings.append(
            "Shopify udostępnia tylko zamówienia z ostatnich 60 dni. "
            "Aby pobierać starsze, dodaj aplikacji uprawnienie read_all_orders."
        )
    return ChannelConnectResult(
        account=AccountRead.from_orm_with_status(account),
        currency=identity.currency,
        warnings=warnings,
    )
