from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException

from app.core.tenant import TenantScope, get_scope
from app.models.account import Account
from app.models.raw_data import SyncLog
from app.models.tenant import Tenant
from app.services.billing_state import imports_allowed
from app.services.channels.base import ChannelBusyError
from app.services.dashboard_cache import clear_tenant
from app.services.import_service import ImportService

router = APIRouter(prefix="/import", tags=["import"])
SYNC_HEALTH_MAX_AGE = timedelta(hours=3)


@router.post("/sync/{account_id}")
def sync_account(account_id: int, days: int = 90, scope: TenantScope = Depends(get_scope)):
    account = scope.db.get(Account, account_id)
    scope.assert_owns(account)
    if not account.access_token:
        raise HTTPException(status_code=400, detail="Konto nie jest połączone – połącz je w ustawieniach.")

    service = ImportService(scope.db)
    try:
        result = service.sync_account(account_id, days=days)
    except ChannelBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    # Also after an error: earlier stages may already be committed.
    clear_tenant(scope.tenant_id)

    if result.error:
        raise HTTPException(status_code=502, detail=result.error)
    return result.to_dict()


@router.get("/status")
def get_sync_status(scope: TenantScope = Depends(get_scope)):
    """Return last sync log entry per account."""
    accounts = (
        scope.db.query(Account)
        .filter(Account.tenant_id == scope.tenant_id, Account.access_token.isnot(None))
        .all()
    )
    tenant = scope.db.get(Tenant, scope.tenant_id)
    paused = not tenant or not imports_allowed(scope.db, tenant)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    out = []
    for account in accounts:
        last = (
            scope.db.query(SyncLog)
            .filter(SyncLog.tenant_id == scope.tenant_id, SyncLog.account_id == account.id)
            .order_by(SyncLog.synced_at.desc(), SyncLog.id.desc())
            .first()
        )
        success = (
            scope.db.query(SyncLog)
            .filter(SyncLog.tenant_id == scope.tenant_id, SyncLog.account_id == account.id, SyncLog.error.is_(None))
            .order_by(SyncLog.synced_at.desc(), SyncLog.id.desc())
            .first()
        )
        current_error = last if last and last.error is not None and (not success or last.synced_at > success.synced_at) else None
        if paused:
            health = "paused"
        elif not last:
            health = "never"
        elif current_error:
            health = "error"
        elif not success or now - success.synced_at > SYNC_HEALTH_MAX_AGE:
            health = "stale"
        else:
            health = "ok"
        out.append({
            "account_id": account.id,
            "account_name": account.name,
            "channel": account.channel,
            "color": account.color,
            "is_connected": True,
            "last_success_at": success.synced_at.isoformat() if success else None,
            "last_error_at": current_error.synced_at.isoformat() if current_error else None,
            "last_error": current_error.error if current_error else None,
            "health": health,
            "imports_paused": paused,
            "last_sync": {
                "synced_at": last.synced_at.isoformat() if last else None,
                "days_fetched": last.days_fetched if last else None,
                "orders_count": last.orders_count if last else 0,
                "billing_count": last.billing_count if last else 0,
                "offers_count": last.offers_count if last else 0,
                "error": last.error if last else None,
            } if last else None,
        })
    return out
