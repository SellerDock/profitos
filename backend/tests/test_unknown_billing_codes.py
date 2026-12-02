from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.tenant import TenantScope
from app.models.account import Account
from app.models.raw_data import BillingRaw, OrderRaw
from app.models.sku import SkuMaster
from app.models.tenant import Tenant
from app.services.dashboard_engine import DashboardEngine, Period


@pytest.fixture
def scenario(db_session):
    unique = uuid4().hex
    tenant = Tenant(name="Unknown billing test", slug=f"unknown-{unique}", is_active=True)
    db_session.add(tenant)
    db_session.flush()
    account = Account(tenant_id=tenant.id, name="Test", allegro_client_id=unique,
                      allegro_client_secret="test", color="#111827")
    db_session.add(account)
    db_session.flush()
    db_session.add(SkuMaster(tenant_id=tenant.id, sku_key="UNKNOWN-TEST", name="Test product", vat_rate=Decimal("23")))
    db_session.add(OrderRaw(tenant_id=tenant.id, line_item_id=f"line-{unique}",
        order_id=f"order-{unique}", account_id=account.id, offer_id=f"offer-{unique}",
        sku="UNKNOWN-TEST", buyer_login="buyer", quantity=1, unit_price=Decimal("100"),
        vat_rate=Decimal("23"), delivery_amount=Decimal("0"), currency="PLN",
        status="READY_FOR_PROCESSING", bought_at=datetime(2026, 5, 6, 10)))
    db_session.flush()
    engine = DashboardEngine(TenantScope(db_session, SimpleNamespace(id=1, tenant_id=tenant.id)))
    period = Period(date_from=datetime(2026, 5, 5, 22), date_to=datetime(2026, 5, 6, 22), label="test")

    def add(code, amount, suffix=""):
        db_session.add(BillingRaw(tenant_id=tenant.id, account_id=account.id,
            entry_id=f"{unique}-{code}-{suffix}", type=code, amount=Decimal(amount),
            currency="PLN", occurred_at=datetime(2026, 5, 6, 10)))
        db_session.flush()

    yield engine, period, account.id, add
    db_session.rollback()


def test_unknown_cost_is_in_summary_and_allocated_to_product(scenario):
    engine, period, account, add = scenario
    before = engine.summary(period, account, "PLN")
    add("ITR", "-10.00")
    summary = engine.summary(period, account, "PLN")
    assert summary.other_cost == "10.00"
    assert Decimal(summary.total_allegro) - Decimal(before.total_allegro) == Decimal("10.00")
    assert summary.unknown_billing_types == ["ITR"]
    products = engine.products(period, account, currency="PLN")
    assert len(products) == 1
    assert products[0].other_cost == "10.00"
    assert engine.product_detail("UNKNOWN-TEST", period, account, "PLN").other_cost == "10.00"
    assert engine.summary(period, None, "PLN").unknown_billing_types == ["ITR"]


def test_classified_and_excluded_codes(scenario):
    engine, period, account, add = scenario
    before = engine.summary(period, account, "PLN")
    add("DPG", "-5.00")
    add("FLS", "-0.18")
    add("PAD", "-100.00")
    summary = engine.summary(period, account, "PLN")
    assert summary.featuring_cost == "5.00"
    assert summary.fulfillment_storage_cost == "0.18"
    assert summary.other_cost == "0.00"
    assert summary.unknown_billing_types == []
    assert Decimal(summary.total_allegro) - Decimal(before.total_allegro) == Decimal("5.18")


def test_unknown_types_sorted_and_net_zero_omitted(scenario):
    engine, period, account, add = scenario
    add("ZZZ", "-3")
    add("AAA", "-1")
    add("ITR", "-10", "debit")
    add("ITR", "10", "credit")
    assert engine.summary(period, account, "PLN").unknown_billing_types == ["AAA", "ZZZ"]
