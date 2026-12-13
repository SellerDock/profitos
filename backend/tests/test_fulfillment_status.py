from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from app.services.allegro import AllegroService
from app.services.dashboard_engine import DashboardEngine, get_custom_period
from app.services.import_service import ImportService
from tests.finance_fixtures import add_billing, add_order, finance_scope


@pytest.mark.parametrize("status", ["CANCELLED", "NEW", "SENT", None])
def test_form_fulfillment_is_extracted(monkeypatch, status):
    service = AllegroService(db=None)
    monkeypatch.setattr(service, "refresh_token_if_needed", lambda _: object())
    form = {"id": "order", "lineItems": [{"id": "line"}]}
    if status is not None:
        form["fulfillment"] = {"status": status}
    monkeypatch.setattr(service, "_paginate_by_date_windows", lambda *a, **kw: [form])
    assert service.get_all_orders(1, "2026-04-12T00:00:00Z", "2026-04-12T23:59:59Z")[0]["fulfillment_status"] == status


def test_sales_and_billing_of_cancelled_order(finance_scope):
    scope, account = finance_scope
    for status in ("CANCELLED", "NEW", "SENT", None):
        order = add_order(scope, account, price=Decimal("10"), quantity=2)
        order.sku = "FULFILLMENT-TEST"
        order.fulfillment_status = status
        if status == "CANCELLED":
            add_billing(scope, account, order, type="SUC", amount=Decimal("-5"))
            add_billing(scope, account, order, type="SUC", amount=Decimal("2"))
    scope.db.flush()
    engine = DashboardEngine(scope)
    period = get_custom_period("2026-04-12", "2026-04-12")
    summary = engine.summary(period, account_id=account.id)
    assert Decimal(summary.revenue_gross) == Decimal("60")
    assert summary.units_sold == 6
    assert summary.orders_count == 3
    assert Decimal(summary.commission_cost) == Decimal("3")
    product = next(row for row in engine.products(period, account.id) if row.sku_key == "FULFILLMENT-TEST")
    assert Decimal(product.revenue_gross) == Decimal("60")
    assert product.units_sold == 6


def test_event_refresh_and_older_import_cannot_overwrite(finance_scope, monkeypatch):
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("10"))
    service = ImportService(scope.db)
    base = {"line_item_id": order.line_item_id, "order_id": order.order_id,
            "offer_id": order.offer_id, "sku": None, "buyer_login": None,
            "quantity": 1, "unit_price": "10", "currency": "PLN",
            "status": "READY_FOR_PROCESSING", "bought_at": "2026-04-12T10:00:00Z"}
    form = {"fulfillment": {"status": "CANCELLED"}}
    calls = []
    def fetch_form(account_id, order_id):
        calls.append((account_id, order_id))
        return form
    service.allegro = SimpleNamespace(get_checkout_form=fetch_form,
                                      get_all_orders=lambda *args: [base])
    monkeypatch.setattr(service, "_upsert_smart_shipping_estimates", lambda *args: 0)
    monkeypatch.setattr("app.services.import_service.auto_import_from_orders", lambda *args: None)
    newer = datetime(2026, 4, 13, 12)
    older = datetime(2026, 4, 13, 11)
    monkeypatch.setattr("app.services.import_service._now", lambda: newer)
    event = {"type": "FULFILLMENT_STATUS_CHANGED", "order": {"checkoutForm": {"id": order.order_id, "revision": "2"}}}
    assert service._apply_order_events_to_orders([event, event], account.id, scope.tenant_id) == 1
    assert calls == [(account.id, order.order_id)]
    scope.db.commit()
    monkeypatch.setattr("app.services.import_service._now", lambda: older)
    base["fulfillment_status"] = "NEW"
    service._sync_orders(account.id, scope.tenant_id, "from", "to")
    scope.db.expire_all()
    assert order.fulfillment_status == "CANCELLED"
    assert order.fulfillment_status_at == newer
    monkeypatch.setattr("app.services.import_service._now", lambda: datetime(2026, 4, 13, 13))
    base["fulfillment_status"] = None
    service._sync_orders(account.id, scope.tenant_id, "from", "to")
    scope.db.expire_all()
    assert order.fulfillment_status == "CANCELLED"
    assert order.fulfillment_status_at == newer


@pytest.mark.parametrize("status", ["CANCELLED", "NEW", "SENT"])
def test_sync_persists_fulfillment(finance_scope, monkeypatch, status):
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("10"))
    row = {"line_item_id": order.line_item_id, "order_id": order.order_id,
           "offer_id": order.offer_id, "sku": None, "buyer_login": None,
           "quantity": 1, "unit_price": "10", "currency": "PLN",
           "status": "READY_FOR_PROCESSING", "fulfillment_status": status,
           "bought_at": "2026-04-12T10:00:00Z"}
    service = ImportService(scope.db)
    service.allegro = SimpleNamespace(get_all_orders=lambda *args: [row])
    monkeypatch.setattr(service, "_upsert_smart_shipping_estimates", lambda *args: 0)
    monkeypatch.setattr("app.services.import_service.auto_import_from_orders", lambda *args: None)
    service._sync_orders(account.id, scope.tenant_id, "from", "to")
    scope.db.expire_all()
    assert order.fulfillment_status == status


def test_failed_form_refresh_does_not_stop_other_orders(finance_scope):
    scope, account = finance_scope
    broken = add_order(scope, account, price=Decimal("10"))
    ok = add_order(scope, account, price=Decimal("10"))
    scope.db.flush()
    service = ImportService(scope.db)

    def fetch_form(account_id, order_id):
        if order_id == broken.order_id:
            raise RuntimeError("404")
        return {"fulfillment": {"status": "CANCELLED"}}

    service.allegro = SimpleNamespace(get_checkout_form=fetch_form)
    events = [
        {"type": "FULFILLMENT_STATUS_CHANGED", "order": {"checkoutForm": {"id": broken.order_id}}},
        {"type": "FULFILLMENT_STATUS_CHANGED", "order": {"checkoutForm": {"id": ok.order_id}}},
    ]
    assert service._apply_order_events_to_orders(events, account.id, scope.tenant_id) == 1
    scope.db.expire_all()
    assert ok.fulfillment_status == "CANCELLED"
    assert broken.fulfillment_status is None
