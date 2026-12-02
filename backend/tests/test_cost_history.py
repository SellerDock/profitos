from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.tenant import TenantScope
from app.models.account import Account
from app.models.raw_data import OrderRaw
from app.models.sku import EncryptedSkuCost, EncryptedSkuCostHistory, FinancialVault, SkuMaster
from app.models.tenant import Tenant
from app.services.cost_history import pick_history_entry
from app.services.dashboard_engine import DashboardEngine, Period


def entry(id, start, end=None):
    return {"id": id, "valid_from": date.fromisoformat(start),
            "valid_to": date.fromisoformat(end) if end else None}


def test_pick_history_entry():
    a = entry(1, "2026-01-01", "2026-02-01")
    b = entry(2, "2026-02-01")
    overlap = entry(3, "2026-01-15", "2026-01-20")
    same_start = entry(4, "2026-01-15", "2026-01-20")
    assert pick_history_entry([a, b], date(2026, 1, 10)) == (a, "history")
    assert pick_history_entry([a, b], date(2026, 2, 1)) == (b, "history")
    assert pick_history_entry([a, overlap, same_start], date(2026, 1, 16)) == (same_start, "history")
    assert pick_history_entry([overlap, b], date(2026, 1, 25)) == (overlap, "history")
    assert pick_history_entry([b, a], date(2025, 12, 20)) == (a, "before_history")
    assert pick_history_entry([], date(2026, 1, 1)) is None


def test_dashboard_products_cost_history(db_session):
    suffix = uuid4().hex
    sku = f"cost-history-{suffix}"
    bundle_sku = f"2 x {sku}"
    try:
        if db_session.get(Tenant, 1) is None:
            db_session.add(Tenant(id=1, name="Operator", slug="operator", is_active=True))
            db_session.flush()
        account = Account(tenant_id=1, name=sku, allegro_client_id=sku,
                          allegro_client_secret="test", color="#111827")
        base = SkuMaster(tenant_id=1, sku_key=sku, name=sku, vat_rate=Decimal("23"))
        bundle = SkuMaster(tenant_id=1, sku_key=bundle_sku, name=bundle_sku, vat_rate=Decimal("23"))
        db_session.add_all([account, base, bundle])
        db_session.flush()
        vault = db_session.query(FinancialVault).filter_by(tenant_id=1, scope="global").first()
        if vault is None:
            vault = FinancialVault(tenant_id=1, scope="global", kdf="argon2id", salt="test",
                                   memory_cost=131072, time_cost=4, parallelism=1,
                                   verify_nonce="test", verify_ciphertext="test", key_version=1)
            db_session.add(vault)
            db_session.flush()
        db_session.add(EncryptedSkuCost(tenant_id=1, sku_master_id=base.id, vault_id=vault.id,
                                        ciphertext="current", nonce="nonce", key_version=1,
                                        aad_context=f"profitos:sku-cost:{base.id}:current:v1"))
        history = []
        for start, end, ciphertext in [(date(2026, 1, 1), date(2026, 2, 1), "A"),
                                       (date(2026, 2, 1), None, "B")]:
            item = EncryptedSkuCostHistory(tenant_id=1, sku_master_id=base.id, vault_id=vault.id,
                                           ciphertext=ciphertext, nonce="nonce", key_version=1,
                                           aad_context=f"profitos:sku-cost:{base.id}:history:{start}:v1",
                                           valid_from=start, valid_to=end)
            history.append(item)
            db_session.add(item)
        for index, (order_sku, when, quantity) in enumerate([
            (sku, datetime(2025, 12, 20, 12), 1),
            (sku, datetime(2026, 1, 15, 12), 1),
            (sku, datetime(2026, 2, 10, 12), 3),
            (bundle_sku, datetime(2026, 1, 15, 12), 1),
            (bundle_sku, datetime(2026, 2, 10, 12), 3),
        ]):
            db_session.add(OrderRaw(tenant_id=1, account_id=account.id, line_item_id=f"{suffix}-{index}",
                                    order_id=f"{suffix}-{index}", offer_id=f"{suffix}-{index}",
                                    sku=order_sku, buyer_login="buyer", quantity=quantity,
                                    unit_price=Decimal("10"), vat_rate=Decimal("23"),
                                    delivery_amount=Decimal("0"), currency="PLN",
                                    status="READY_FOR_PROCESSING", bought_at=when))
        db_session.flush()
        engine = DashboardEngine(TenantScope(db_session, SimpleNamespace(id=1, tenant_id=1)))
        period = Period(date_from=datetime(2026, 1, 1), date_to=datetime(2026, 2, 28, 23, 59), label="history")
        rows = {row.sku_key: row for row in engine.products(period, account.id, None, "PLN")}
        expected = [(history[0].id, "1.0000"), (history[1].id, "3.0000")]
        for key in (sku, bundle_sku):
            assert [(s["history_id"], s["units"]) for s in rows[key].cost_segments] == expected
        assert rows[bundle_sku].cost_multiplier == "2.0000"
        detail = engine.product_detail(bundle_sku, period, account.id, "PLN")
        assert [(s["history_id"], s["units"]) for s in detail.cost_segments] == expected
        before = Period(date_from=datetime(2025, 12, 1), date_to=datetime(2025, 12, 31, 23, 59), label="before")
        row = next(row for row in engine.products(before, account.id, None, "PLN") if row.sku_key == sku)
        assert [(s["history_id"], s["source"], s["units"]) for s in row.cost_segments] == [
            (history[0].id, "before_history", "1.0000")]
    finally:
        db_session.rollback()


def _seed_history_sales(db_session):
    suffix = uuid4().hex
    sku = f"cost-history-orders-{suffix}"
    if db_session.get(Tenant, 1) is None:
        db_session.add(Tenant(id=1, name="Operator", slug="operator", is_active=True))
        db_session.flush()
    account = Account(tenant_id=1, name=sku, allegro_client_id=sku,
                      allegro_client_secret="test", color="#111827")
    base = SkuMaster(tenant_id=1, sku_key=sku, name=sku, vat_rate=Decimal("23"))
    db_session.add_all([account, base])
    db_session.flush()
    vault = db_session.query(FinancialVault).filter_by(tenant_id=1, scope="global").first()
    if vault is None:
        vault = FinancialVault(tenant_id=1, scope="global", kdf="argon2id", salt="test",
                               memory_cost=131072, time_cost=4, parallelism=1,
                               verify_nonce="test", verify_ciphertext="test", key_version=1)
        db_session.add(vault)
        db_session.flush()
    db_session.add(EncryptedSkuCost(tenant_id=1, sku_master_id=base.id, vault_id=vault.id,
                                    ciphertext="current", nonce="nonce", key_version=1,
                                    aad_context=f"profitos:sku-cost:{base.id}:current:v1"))
    history = []
    for start, end, ciphertext in [(date(2026, 1, 1), date(2026, 2, 1), "A"), (date(2026, 2, 1), None, "B")]:
        item = EncryptedSkuCostHistory(tenant_id=1, sku_master_id=base.id, vault_id=vault.id,
                                       ciphertext=ciphertext, nonce="nonce", key_version=1,
                                       aad_context=f"profitos:sku-cost:{base.id}:history:{start}:v1",
                                       valid_from=start, valid_to=end)
        history.append(item)
        db_session.add(item)
    # 31.01 23:30 UTC is already 01.02 in Warsaw, so it must use the February cost (B).
    for index, (when, quantity) in enumerate([(datetime(2026, 1, 15, 12), 1),
                                              (datetime(2026, 1, 31, 23, 30), 1),
                                              (datetime(2026, 2, 10, 12), 3)]):
        db_session.add(OrderRaw(tenant_id=1, account_id=account.id, line_item_id=f"{suffix}-{index}",
                                order_id=f"{suffix}-{index}", offer_id=f"{suffix}-{index}",
                                sku=sku, buyer_login="buyer", quantity=quantity,
                                unit_price=Decimal("10"), vat_rate=Decimal("23"),
                                delivery_amount=Decimal("0"), currency="PLN",
                                status="READY_FOR_PROCESSING", bought_at=when))
    db_session.flush()
    return suffix, sku, account, history


def test_recent_orders_use_cost_valid_on_sale_date(db_session):
    from app.api.orders import recent_orders

    try:
        suffix, _sku, account, _history = _seed_history_sales(db_session)
        scope = TenantScope(db_session, SimpleNamespace(id=1, tenant_id=1))
        orders = {o["order_id"]: o for o in recent_orders(limit=10, smart_only=False, account_id=account.id, scope=scope)}
        items = {oid: o["items"][0] for oid, o in orders.items()}
        assert items[f"{suffix}-0"]["historical_encrypted_cost"]["ciphertext"] == "A"
        assert items[f"{suffix}-1"]["historical_encrypted_cost"]["ciphertext"] == "B"
        assert items[f"{suffix}-2"]["historical_encrypted_cost"]["ciphertext"] == "B"
        assert {i["historical_cost_source"] for i in items.values()} == {"history"}
        # The current cost stays available for the "current costs" view.
        assert {i["encrypted_cost"]["ciphertext"] for i in items.values()} == {"current"}
    finally:
        db_session.rollback()


def test_export_includes_cost_segments_and_keeps_format_1(db_session):
    from scripts.export_sku_profit_components import build_export

    try:
        _suffix, sku, account, history = _seed_history_sales(db_session)
        payload = build_export(db_session, tenant_id=1, date_from=date(2026, 1, 1),
                               date_to=date(2026, 2, 28), account_ids=[account.id])
        assert payload["format"] == 1
        row = next(r for r in payload["rows"] if r["sku_key"] == sku)
        assert row["encrypted_cost"]["ciphertext"] == "current"
        assert [(s["history_id"], s["units"]) for s in row["cost_segments"]] == [
            (history[0].id, "1.0000"), (history[1].id, "4.0000")]
    finally:
        db_session.rollback()


def test_recent_orders_bundle_uses_base_cost_and_history(db_session):
    from app.api.orders import recent_orders

    try:
        suffix, sku, account, _history = _seed_history_sales(db_session)
        order = db_session.query(OrderRaw).filter_by(tenant_id=1, order_id=f"{suffix}-0").one()
        order.sku = f"2 x {sku}"
        db_session.flush()
        scope = TenantScope(db_session, SimpleNamespace(id=1, tenant_id=1))
        orders = {o["order_id"]: o for o in recent_orders(limit=10, smart_only=False, account_id=account.id, scope=scope)}
        item = orders[f"{suffix}-0"]["items"][0]
        assert item["sku_id"] is None
        assert item["encrypted_cost"]["ciphertext"] == "current"
        assert item["historical_encrypted_cost"]["ciphertext"] == "A"
        assert item["historical_cost_source"] == "history"
        assert item["cost_multiplier"] == "2.0000"
    finally:
        db_session.rollback()


def test_recent_orders_offer_alias_uses_source_cost(db_session):
    from app.api.orders import recent_orders
    from app.models.raw_data import OfferCache
    from app.models.sku import SkuAlias

    try:
        suffix, sku, account, _history = _seed_history_sales(db_session)
        base = db_session.query(SkuMaster).filter_by(tenant_id=1, sku_key=sku).one()
        order = db_session.query(OrderRaw).filter_by(tenant_id=1, order_id=f"{suffix}-0").one()
        order.sku = f"alias-{suffix}"
        db_session.add(OfferCache(tenant_id=1, account_id=account.id, offer_id=order.offer_id,
                                  sku=order.sku, name=f"offer-{suffix}"))
        db_session.add(SkuAlias(tenant_id=1, sku_master_id=base.id, account_id=account.id,
                                raw_name=f"offer-{suffix}", multiplier=Decimal("3")))
        db_session.flush()
        scope = TenantScope(db_session, SimpleNamespace(id=1, tenant_id=1))
        orders = {o["order_id"]: o for o in recent_orders(limit=10, smart_only=False, account_id=account.id, scope=scope)}
        item = orders[f"{suffix}-0"]["items"][0]
        assert item["sku_id"] is None
        assert item["cost_source_sku_id"] == base.id
        assert item["encrypted_cost"]["ciphertext"] == "current"
        assert item["historical_encrypted_cost"]["ciphertext"] == "A"
        assert item["cost_multiplier"] == "3.0000"
    finally:
        db_session.rollback()


def test_recent_orders_own_cost_keeps_unit_multiplier(db_session):
    from app.api.orders import recent_orders

    try:
        suffix, _sku, account, _history = _seed_history_sales(db_session)
        scope = TenantScope(db_session, SimpleNamespace(id=1, tenant_id=1))
        orders = {o["order_id"]: o for o in recent_orders(limit=10, smart_only=False, account_id=account.id, scope=scope)}
        item = orders[f"{suffix}-0"]["items"][0]
        assert item["cost_source_sku_id"] == item["sku_id"]
        assert item["encrypted_cost"]["ciphertext"] == "current"
        assert item["historical_encrypted_cost"]["ciphertext"] == "A"
        assert item["cost_multiplier"] == "1.0000"
    finally:
        db_session.rollback()
