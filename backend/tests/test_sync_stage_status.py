from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models.account import Account
from app.models.raw_data import OrderRaw, SYNC_STAGES, SyncLog, SyncStageStatus
from app.models.tenant import Tenant
from app.services import import_service


@pytest.fixture
def sync_setup(db_session, monkeypatch):
    suffix = uuid4().hex
    tenant = Tenant(name="Stage test", slug=f"stage-{suffix}")
    db_session.add(tenant)
    db_session.flush()
    account = Account(tenant_id=tenant.id, name="Stage test", allegro_client_id=suffix,
                      allegro_client_secret="test", access_token="test")
    db_session.add(account)
    db_session.commit()
    tenant_id, account_id = tenant.id, account.id
    fake_allegro = SimpleNamespace(
        get_all_orders=lambda *args: [{
            "line_item_id": f"stage-{suffix}", "order_id": f"order-{suffix}",
            "offer_id": "offer", "sku": None, "buyer_login": "buyer",
            "quantity": 1, "unit_price": "10", "currency": "PLN",
            "status": "READY_FOR_PROCESSING", "bought_at": "2026-01-01T00:00:00Z",
        }],
        get_all_billing=lambda *args: [],
    )
    monkeypatch.setattr(import_service, "AllegroService", lambda db: fake_allegro)
    monkeypatch.setattr(import_service, "auto_import_from_orders", lambda *args: None)
    service = import_service.ImportService(db_session)
    monkeypatch.setattr(service, "_remove_expired_smart_estimates", lambda *args: None)
    monkeypatch.setattr(service, "_sync_billing_types_if_stale", lambda *args: None)
    monkeypatch.setattr(service, "_remove_replaced_smart_estimates", lambda *args: None)
    monkeypatch.setattr(service, "_sync_offers", lambda *args: SimpleNamespace(offers=0))
    monkeypatch.setattr(service, "_sync_customer_returns", lambda *args: 0)
    monkeypatch.setattr(service, "_sync_payment_refunds", lambda *args: 0)
    monkeypatch.setattr(service, "_sync_order_events", lambda *args: 0)
    yield service, tenant_id, account_id
    db_session.rollback()
    db_session.query(SyncLog).filter_by(account_id=account_id).delete()
    db_session.query(OrderRaw).filter_by(account_id=account_id).delete()
    db_session.query(Account).filter_by(id=account_id).delete()
    db_session.query(Tenant).filter_by(id=tenant_id).delete()
    db_session.commit()


def test_all_stages_succeed(sync_setup):
    service, tenant_id, account_id = sync_setup
    result = service.sync_account(account_id)
    statuses = service.db.query(SyncStageStatus).filter_by(tenant_id=tenant_id, account_id=account_id).all()
    assert result.error is None
    assert {status.stage for status in statuses} == set(SYNC_STAGES)
    assert all(status.last_success_at is not None and status.last_error_at is None for status in statuses)


def test_billing_failure_preserves_orders_and_records_error(sync_setup, monkeypatch):
    service, tenant_id, account_id = sync_setup
    message = "billing failed " + "x" * 600

    def fail(*args):
        raise ValueError(message)

    monkeypatch.setattr(service.allegro, "get_all_billing", fail)
    result = service.sync_account(account_id)
    statuses = {status.stage: status for status in service.db.query(SyncStageStatus).filter_by(
        tenant_id=tenant_id, account_id=account_id).all()}
    assert set(statuses) == {"orders", "billing"}
    assert statuses["orders"].last_success_at is not None
    assert statuses["billing"].last_error_at is not None
    assert statuses["billing"].last_error == message[:500]
    assert result.error == message
    assert service.db.query(SyncLog).filter_by(account_id=account_id).one().error == message
    assert service.db.query(OrderRaw).filter_by(account_id=account_id).count() == 1
