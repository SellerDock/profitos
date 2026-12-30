"""Empik and Shopify data end to end: database rows and dashboard numbers."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text

from app.api.orders import recent_orders
from app.core.secret_box import encrypt_secret
from app.core.tenant import TenantScope
from app.models.account import Account
from app.models.raw_data import BillingRaw, OfferCache, OrderRaw, PaymentRefundRaw, SyncLog, SyncStageStatus
from app.models.sku import SkuAlias, SkuMaster
from app.models.user import User
from app.services.channels import http
from app.services.channels.base import ChannelBusyError, scoped_id
from app.services.dashboard_engine import DashboardEngine, get_custom_period
from app.services.import_service import ImportService
from app.services.sku_linking import link_skus
from tests.channel_fakes import (
    EMPIK_KEY,
    SHOPIFY_SECRET,
    SHOPIFY_TOKEN,
    FakeEmpik,
    FakeShopify,
    drop_tenant,
    empik_line,
    empik_order,
    make_tenant,
    shopify_fee,
    shopify_line,
    shopify_order,
    shopify_refund,
    shopify_variant,
    stamp,
)

D = Decimal


@pytest.fixture
def tenant(db_session):
    tenant_id = make_tenant(db_session)
    yield tenant_id
    drop_tenant(db_session, tenant_id)


def add_account(db, tenant_id, channel, external_id, **kwargs):
    token = EMPIK_KEY if channel == "empik" else "unused"
    account = Account(
        tenant_id=tenant_id, channel=channel, external_account_id=external_id, name=channel,
        allegro_client_id="", allegro_client_secret="", access_token=encrypt_secret(token), **kwargs,
    )
    db.add(account)
    db.commit()
    return account


def serve(monkeypatch, fake):
    monkeypatch.setattr(http, "default_transport", httpx.MockTransport(fake))
    monkeypatch.setattr(http, "default_sleep", lambda seconds: None)


def engine_for(db, tenant_id):
    return DashboardEngine(TenantScope(db, User(id=1, tenant_id=tenant_id)))


def period():
    today = date.today()
    return get_custom_period((today - timedelta(days=10)).isoformat(), (today + timedelta(days=1)).isoformat())


def empik_fixture():
    return FakeEmpik(
        orders=[
            empik_order("O1", [empik_line("O1-1", sku="SKU-A", offer_id=1, quantity=2, price=246.00,
                                          commission=24.60, shipping_price=10)], shipping_price=10),
            empik_order("O2", [empik_line(
                "O2-1", sku="SKU-A", offer_id=1, quantity=3, price=369.00, commission=36.90,
                refunds=[{"id": "R2", "state": "REFUNDED", "amount": 123.00, "quantity": 1,
                          "commission_total_amount": 12.30}],
            )]),
            empik_order("O3", [empik_line(
                "O3-1", sku="SKU-B", offer_id=2, quantity=1, price=61.50, commission=6.15, state="REFUNDED",
                refunds=[{"id": "R3", "state": "REFUNDED", "amount": 61.50, "quantity": 1,
                          "commission_total_amount": 6.15}],
            )]),
            empik_order("O4", [empik_line("O4-1", sku="SKU-B", offer_id=2, quantity=1, price=500.00,
                                          commission=50.00, state="CANCELED")], state="CANCELED"),
        ],
        offers=[
            {"offer_id": 1, "shop_sku": "SKU-A", "product_title": "Kubek", "price": 123, "quantity": 8,
             "active": True, "currency_iso_code": "PLN"},
            {"offer_id": 2, "shop_sku": "SKU-B", "product_title": "Talerz", "price": 61.5, "quantity": 3,
             "active": True, "currency_iso_code": "PLN"},
        ],
    )


def assert_empik_numbers(db, tenant_id, account_id):
    engine = engine_for(db, tenant_id)
    for scope_account in (None, account_id):
        summary = engine.summary(period(), account_id=scope_account)
        assert summary.sales_gross_value == "676.50"  # 246 + 369 + 61.50; cancelled 500 is not a sale
        assert (summary.revenue_gross, summary.revenue_net) == ("492.00", "400.00")  # - 123 - 61.50
        assert (summary.units_sold, summary.orders_count) == (4, 2)
        # 24.60 + 36.90 - 12.30 + 6.15 - 6.15
        assert (summary.commission_cost, summary.total_allegro, summary.total_allegro_net) == ("49.20", "49.20", "40.00")
        assert summary.other_cost == "0.00" and summary.unknown_billing_types == []
        assert summary.buyer_shipping_revenue == "10.00"
        assert (summary.neutral_cancelled_orders_count, summary.neutral_cancelled_units,
                summary.neutral_cancelled_value) == (2, 3, "684.50")
    rows = {row.sku_key: row for row in engine.products(period())}
    assert (rows["SKU-A"].units_sold, rows["SKU-A"].revenue_net, rows["SKU-A"].total_allegro_net) == (4, "400.00", "40.00")
    if "SKU-B" in rows:
        assert (rows["SKU-B"].units_sold, rows["SKU-B"].revenue_net, rows["SKU-B"].total_allegro_net) == (0, "0.00", "0.00")


def snapshot(db, tenant_id):
    db.expire_all()
    return (
        sorted((o.line_item_id, o.status, o.quantity, o.unit_price) for o in db.query(OrderRaw).filter_by(tenant_id=tenant_id)),
        sorted((b.entry_id, b.amount) for b in db.query(BillingRaw).filter_by(tenant_id=tenant_id)),
        sorted((r.refund_id, r.total_amount, r.status) for r in db.query(PaymentRefundRaw).filter_by(tenant_id=tenant_id)),
        db.execute(text("SELECT count(*) FROM payment_refund_line_items_raw WHERE tenant_id = :t"), {"t": tenant_id}).scalar(),
    )


def test_empik_sync_numbers_and_idempotent_resync(db_session, tenant, monkeypatch):
    db = db_session
    account = add_account(db, tenant, "empik", "2001")
    fake = empik_fixture()
    serve(monkeypatch, fake)

    result = ImportService(db).sync_account(account.id, days=90)

    assert result.error is None, result.error
    assert (result.channel, result.orders_count, result.offers_count) == ("empik", 4, 2)
    assert_empik_numbers(db, tenant, account.id)
    assert {m.sku_key: m.name for m in db.query(SkuMaster).filter_by(tenant_id=tenant)} == {"SKU-A": "Kubek", "SKU-B": "Talerz"}
    stages = {s.stage for s in db.query(SyncStageStatus).filter_by(account_id=account.id)}
    assert stages == {"orders", "billing", "offers", "payment_refunds"}
    assert all(line.buyer_login is None for line in db.query(OrderRaw).filter_by(tenant_id=tenant))

    before = snapshot(db, tenant)
    assert ImportService(db).sync_account(account.id, days=2).error is None
    assert snapshot(db, tenant) == before
    assert_empik_numbers(db, tenant, account.id)

    # The first order is cancelled later: its sale and commission disappear.
    fake.orders[0]["order_state"] = "CANCELED"
    assert ImportService(db).sync_account(account.id, days=2).error is None
    db.expire_all()
    summary = engine_for(db, tenant).summary(period())
    assert (summary.revenue_gross, summary.commission_cost) == ("246.00", "24.60")


def test_shopify_sync_numbers_and_shared_sku(db_session, tenant, monkeypatch):
    db = db_session
    empik = add_account(db, tenant, "empik", "2001")
    serve(monkeypatch, empik_fixture())
    assert ImportService(db).sync_account(empik.id).error is None

    shop = add_account(db, tenant, "shopify", "test-shop.myshopify.com",
                       api_credentials=encrypt_secret(f'{{"client_id": "cid", "client_secret": "{SHOPIFY_SECRET}"}}'))
    fake = FakeShopify(
        orders=[shopify_order(9001, [
            shopify_line(1, sku="SKU-A", variant=11, quantity=1, price="123.00"),
            shopify_line(2, sku="SKU-B", variant=12, quantity=1, price="61.50"),
        ], financial="PARTIALLY_REFUNDED", transactions=[shopify_fee(1, "3.69")],
            refunds=[shopify_refund(1, total="18.45")])],
        variants=[shopify_variant(11, sku="SKU-A", stock=2), shopify_variant(12, sku="SKU-B", stock=1)],
    )
    serve(monkeypatch, fake)

    result = ImportService(db).sync_account(shop.id)

    assert result.error is None, result.error
    db.expire_all()
    assert fake.tokens_issued == 1 and shop.access_token.startswith("enc:v1:") and shop.token_expires_at
    engine = engine_for(db, tenant)
    summary = engine.summary(period(), account_id=shop.id)
    assert (summary.revenue_gross, summary.revenue_net) == ("166.05", "135.00")
    assert (summary.units_sold, summary.orders_count) == (2, 1)
    # reverse-charge fee: tax 0, so net equals gross
    assert (summary.commission_cost, summary.total_allegro_net) == ("3.69", "3.69")
    rows = {row.sku_key: row for row in engine.products(period(), shop.id)}
    assert (rows["SKU-A"].revenue_net, rows["SKU-A"].total_allegro_net) == ("90.00", "2.46")
    assert (rows["SKU-B"].revenue_net, rows["SKU-B"].total_allegro_net) == ("45.00", "1.23")

    total = engine.summary(period())
    assert (total.revenue_gross, total.commission_cost) == ("658.05", "52.89")
    combined = {row.sku_key: row for row in engine.products(period())}
    assert combined["SKU-A"].units_sold == 5
    assert db.query(SkuMaster).filter_by(tenant_id=tenant).count() == 2

    before = snapshot(db, tenant)
    assert ImportService(db).sync_account(shop.id).error is None
    assert snapshot(db, tenant) == before
    assert fake.tokens_issued == 1


def test_return_with_a_withheld_fee_returns_units_but_only_the_refunded_money(db_session, tenant, monkeypatch):
    db = db_session
    shop = add_account(db, tenant, "shopify", "test-shop.myshopify.com")
    shop.access_token = encrypt_secret(SHOPIFY_TOKEN)
    db.commit()
    serve(monkeypatch, FakeShopify(orders=[shopify_order(9002, [
        shopify_line(1, sku="SKU-A", variant=11, quantity=2, price="123.00", current=1),
        shopify_line(2, sku="SKU-B", variant=12, quantity=1, price="61.50", current=0),
    ], financial="PARTIALLY_REFUNDED", refunds=[
        # 184.50 of goods returned, 36.90 kept as a return fee
        shopify_refund(1, total="147.60", lines=[(1, 1, "123.00", "23.00"), (2, 1, "61.50", "11.50")]),
    ])]))
    result = ImportService(db).sync_account(shop.id)
    assert result.error is None, result.error
    db.expire_all()

    summary = engine_for(db, tenant).summary(period())
    assert summary.sales_gross_value == "307.50"
    assert (summary.revenue_gross, summary.revenue_net) == ("159.90", "130.00")  # 307.50 - 147.60
    assert (summary.units_sold, summary.orders_count) == (1, 1)
    assert (summary.neutral_cancelled_units, summary.neutral_cancelled_value) == (2, "147.60")

    rows = {row.sku_key: row for row in engine_for(db, tenant).products(period())}
    # SKU-A: one unit kept (123.00) plus 2/3 of the fee (24.60); SKU-B: 1/3 of the fee (12.30)
    assert (rows["SKU-A"].units_sold, rows["SKU-A"].cogs_units, rows["SKU-A"].revenue_net) == (1, "1.00", "120.00")
    assert (rows["SKU-B"].units_sold, rows["SKU-B"].cogs_units, rows["SKU-B"].revenue_net) == (0, "0.00", "10.00")

    orders = recent_orders(
        limit=50, account_id=shop.id, smart_only=False, scope=TenantScope(db, User(id=1, tenant_id=tenant)),
    )
    order = next(row for row in orders if row["order_id"] == "9002")
    refund = order["refund"]
    assert (refund["total_gross"], refund["goods_gross"], refund["delivery_gross"]) == ("147.60", "147.60", "0.00")
    assert D(refund["goods_net"]).quantize(D("0.01")) == D("120.00")
    assert refund["kind"] == "partial"
    assert sorted(item["refunded_units"] for item in order["items"]) == [1, 1]


def test_sync_never_overwrites_rows_of_another_account(db_session, tenant, monkeypatch):
    db = db_session
    other_tenant = make_tenant(db)
    try:
        account = add_account(db, tenant, "empik", "2001")
        other = add_account(db, other_tenant, "empik", "2001")
        line_id = scoped_id("em", account.id, "O1-1")
        db.add(OrderRaw(tenant_id=other_tenant, account_id=other.id, line_item_id=line_id, order_id="X",
                        quantity=9, unit_price=D("1.00"), status="CANCELLED", currency="PLN"))
        db.commit()
        serve(monkeypatch, empik_fixture())
        assert ImportService(db).sync_account(account.id).error is None
        db.expire_all()
        foreign = db.query(OrderRaw).filter_by(line_item_id=line_id).one()
        assert (foreign.tenant_id, foreign.quantity, foreign.status) == (other_tenant, 9, "CANCELLED")
    finally:
        drop_tenant(db, other_tenant)


def test_failures_are_logged_without_secrets_and_keep_old_data(db_session, tenant, monkeypatch):
    db = db_session
    account = add_account(db, tenant, "empik", "2001")
    serve(monkeypatch, empik_fixture())
    assert ImportService(db).sync_account(account.id).error is None
    before = snapshot(db, tenant)

    serve(monkeypatch, lambda request: httpx.Response(401))
    result = ImportService(db).sync_account(account.id)
    assert "odrzucił klucz" in result.error and EMPIK_KEY not in result.error
    assert snapshot(db, tenant) == before

    account.access_token = "enc:v1:broken"
    db.commit()
    result = ImportService(db).sync_account(account.id)
    assert result.error == "Nie można odczytać zapisanego klucza API. Połącz konto ponownie."
    assert db.query(SyncLog).filter_by(account_id=account.id).count() == 3


def test_offers_stage_failure_keeps_sales_fees_and_refunds(db_session, tenant, monkeypatch):
    db = db_session
    account = add_account(db, tenant, "empik", "2001")
    fake = empik_fixture()

    def handler(request):
        return httpx.Response(500) if request.url.path == "/api/offers" else fake(request)

    serve(monkeypatch, handler)
    result = ImportService(db).sync_account(account.id)
    assert result.error and result.orders_count == 4
    db.expire_all()
    assert engine_for(db, tenant).summary(period()).revenue_gross == "492.00"
    assert db.query(OfferCache).filter_by(tenant_id=tenant).count() == 0


def test_only_one_sync_per_account_at_a_time(db_session, tenant, monkeypatch):
    db = db_session
    account = add_account(db, tenant, "empik", "2001")
    serve(monkeypatch, empik_fixture())
    service = ImportService(db)._channel_service()
    with service._account_lock(account.id):
        with pytest.raises(ChannelBusyError):
            ImportService(db).sync_account(account.id)
    assert ImportService(db).sync_account(account.id).error is None


def test_scheduler_uses_90_days_until_a_full_import_succeeded(db_session, tenant, monkeypatch):
    from app import scheduler

    db = db_session
    account = add_account(db, tenant, "empik", "2001")
    seen = []

    def fake_sync(self, account_id, days=90):
        if account_id == account.id:
            seen.append(days)
        raise RuntimeError("not needed")

    monkeypatch.setattr(ImportService, "sync_account", fake_sync)
    for log_days, error in [(None, None), (2, None), (90, "boom"), (90, None)]:
        if log_days:
            db.add(SyncLog(tenant_id=tenant, account_id=account.id, days_fetched=log_days, error=error))
            db.commit()
        scheduler.hourly_sync_job()
    assert seen == [90, 90, 90, 2]


def test_export_completeness_uses_the_stages_of_the_channel(db_session, tenant, monkeypatch):
    from scripts.export_sku_profit_components import _load_completeness

    db = db_session
    account = add_account(db, tenant, "empik", "2001")
    serve(monkeypatch, empik_fixture())
    assert ImportService(db).sync_account(account.id).error is None
    result = _load_completeness(db, tenant, [account.id], date.today() - timedelta(days=1))
    assert result[account.id]["partial"] is False
    assert set(result[account.id]["stages"]) == {"orders", "billing", "offers", "payment_refunds"}


def test_orders_count_is_distinct_orders_not_lines(db_session, tenant, monkeypatch):
    db = db_session
    shop = add_account(db, tenant, "shopify", "test-shop.myshopify.com")
    shop.access_token = encrypt_secret(SHOPIFY_TOKEN)
    db.commit()
    empik = add_account(db, tenant, "empik", "2001")
    serve(monkeypatch, FakeShopify(orders=[
        shopify_order(9101, [shopify_line(1, sku="SKU-A", variant=11, quantity=1, price="10.00"),
                             shopify_line(2, sku="SKU-B", variant=12, quantity=2, price="10.00")]),
        shopify_order(9102, [shopify_line(3, sku="SKU-A", variant=11, quantity=1, price="10.00")]),
    ]))
    shopify_result = ImportService(db).sync_account(shop.id)
    serve(monkeypatch, FakeEmpik(orders=[empik_order("O9", [
        empik_line("O9-1", sku="SKU-A", offer_id=1, quantity=1, price=10, commission=1),
        empik_line("O9-2", sku="SKU-B", offer_id=2, quantity=1, price=10, commission=1),
    ])]))
    empik_result = ImportService(db).sync_account(empik.id)

    assert (shopify_result.error, empik_result.error) == (None, None)
    assert (shopify_result.orders_count, empik_result.orders_count) == (2, 1)
    logs = {log.account_id: log.orders_count for log in db.query(SyncLog).filter_by(tenant_id=tenant)}
    assert logs == {shop.id: 2, empik.id: 1}


def test_shopify_fee_of_a_cancelled_order_is_a_cost_without_a_sale(db_session, tenant, monkeypatch):
    db = db_session
    shop = add_account(db, tenant, "shopify", "test-shop.myshopify.com")
    shop.access_token = encrypt_secret(SHOPIFY_TOKEN)
    db.commit()
    # SKU-GONE is only on the cancelled order and its variant is not an offer any more,
    # so the order line is the only link between the fee and the SKU.
    serve(monkeypatch, FakeShopify(
        orders=[
            shopify_order(9201, [shopify_line(1, sku="SKU-A", variant=11, quantity=1, price="123.00")],
                          transactions=[shopify_fee(1, "3.69")]),
            shopify_order(9202, [shopify_line(2, sku="SKU-GONE", variant=99, quantity=1, price="200.00")],
                          financial="REFUNDED", cancelled=stamp(1),
                          transactions=[shopify_fee(2, "4.41", "1.01")],
                          refunds=[shopify_refund(2, total="200.00", lines=[(2, 1, "200.00", "0.00")])]),
        ],
        variants=[shopify_variant(11, sku="SKU-A")],
    ))
    result = ImportService(db).sync_account(shop.id)
    assert result.error is None, result.error
    assert result.orders_count == 2
    engine = engine_for(db, tenant)
    today = date.today()
    ordered = date.fromisoformat(stamp()[:10])

    def custom(first, last):
        return get_custom_period(first.isoformat(), last.isoformat())

    # Short (narrowed CTEs) and long periods, one account and all accounts.
    for window in (period(), custom(today - timedelta(days=40), today), custom(ordered, ordered)):
        for account_id in (None, shop.id):
            summary = engine.summary(window, account_id=account_id)
            assert (summary.sales_gross_value, summary.revenue_gross) == ("123.00", "123.00")
            assert (summary.units_sold, summary.orders_count) == (1, 1)
            # 3.69 + 5.42; net: 3.69 (no VAT) + 4.41
            assert (summary.commission_cost, summary.total_allegro, summary.total_allegro_net) == ("9.11", "9.11", "8.10")
        rows = {row.sku_key: row for row in engine.products(window)}
        gone = rows["SKU-GONE"]
        assert (gone.units_sold, gone.cogs_units, gone.revenue_gross) == (0, "0.00", "0.00")
        assert (gone.commission_cost, gone.total_allegro, gone.total_allegro_net) == ("5.42", "5.42", "4.41")
        assert rows["SKU-A"].total_allegro == "3.69"
        detail = engine.product_detail("SKU-GONE", window, None, "PLN")
        assert (detail.units_sold, detail.commission_cost, detail.total_allegro_net) == (0, "5.42", "4.41")

    # The cost belongs to the order's date, not to any other day.
    other_day = custom(ordered + timedelta(days=1), ordered + timedelta(days=1))
    assert engine.summary(other_day).commission_cost == "0.00"


def test_allegro_cancelled_order_commission_stays_out_of_the_results(db_session, tenant):
    db = db_session
    account = Account(tenant_id=tenant, name="allegro", allegro_client_id="cid", allegro_client_secret="s")
    db.add(account)
    db.flush()
    bought = datetime.combine(date.today() - timedelta(days=2), time(10))
    for number, status, fees in (("sold", "READY_FOR_PROCESSING", ["-5.00"]), ("gone", "CANCELLED", ["-16.02", "10.00"])):
        db.add(OrderRaw(
            tenant_id=tenant, account_id=account.id, line_item_id=f"al-{tenant}-{number}", order_id=f"al-{tenant}-{number}",
            offer_id="al-offer", sku="SKU-AL", quantity=1, unit_price=Decimal("100.00"),
            delivery_amount=Decimal("0"), currency="PLN", status=status, bought_at=bought,
        ))
        db.add_all(BillingRaw(
            tenant_id=tenant, account_id=account.id, entry_id=f"al-{tenant}-{number}-{index}",
            order_id=f"al-{tenant}-{number}", offer_id="al-offer", type="SUC", amount=Decimal(amount),
            currency="PLN", occurred_at=bought,
        ) for index, amount in enumerate(fees))
    db.add(SkuMaster(tenant_id=tenant, sku_key="SKU-AL", name="Allegro"))
    db.commit()

    engine = engine_for(db, tenant)
    summary = engine.summary(period())
    assert (summary.revenue_gross, summary.commission_cost, summary.total_allegro) == ("100.00", "5.00", "5.00")
    rows = {row.sku_key: row for row in engine.products(period())}
    assert (rows["SKU-AL"].commission_cost, rows["SKU-AL"].total_allegro) == ("5.00", "5.00")
    assert engine.product_detail("SKU-AL", period(), None, "PLN").commission_cost == "5.00"


def add_card(db, tenant_id, account_id, offer_id, sku, ean, vat=8, stock=None, multiplier=1):
    if not db.query(SkuMaster).filter_by(tenant_id=tenant_id, sku_key=sku).first():
        card = SkuMaster(tenant_id=tenant_id, sku_key=sku, name=sku, vat_rate=vat)
        db.add(card)
        db.flush()
        db.add(SkuAlias(tenant_id=tenant_id, account_id=account_id, sku_master_id=card.id, raw_name=sku,
                        multiplier=multiplier))
    db.add(OfferCache(tenant_id=tenant_id, account_id=account_id, offer_id=offer_id, sku=sku, name=sku,
                      currency="PLN", ean=ean, stock_available=stock))
    db.commit()


def allegro_account(db, tenant_id):
    account = Account(tenant_id=tenant_id, channel="allegro", name="allegro", allegro_client_id="",
                      allegro_client_secret="")
    db.add(account)
    db.commit()
    return account.id


def test_empik_ean_used_as_sku_links_to_the_existing_card(db_session, tenant, monkeypatch):
    db = db_session
    allegro = allegro_account(db, tenant)
    add_card(db, tenant, allegro, "a1", "MAGNEZ", "5901234567890")
    add_card(db, tenant, allegro, "a2", "MAGNEZ", "5901234567890")  # second offer of the same card
    add_card(db, tenant, allegro, "a3", "UPC", "737870171362")
    add_card(db, tenant, allegro, "a4", "ZESTAW-1", "5900000000001")
    add_card(db, tenant, allegro, "a5", "ZESTAW-2", "5900000000001")
    account = add_account(db, tenant, "empik", "2001")
    skus = ["5901234567890", "0737870171362", "5900000000001", "5909999999999", "NOWY"]
    serve(monkeypatch, FakeEmpik(
        orders=[empik_order(f"O{n}", [empik_line(f"O{n}-1", sku=sku, offer_id=n, quantity=1, price=108,
                                                 commission=10, taxes=[])]) for n, sku in enumerate(skus)],
        offers=[{"offer_id": n, "shop_sku": sku, "product_title": f"Produkt {n}", "price": 108, "quantity": 1,
                 "active": True} for n, sku in enumerate(skus)],
    ))
    expected = {"0": "MAGNEZ", "1": "UPC", "2": "5900000000001", "3": "5909999999999", "4": "NOWY"}

    for _ in range(2):  # the second sync must not undo or change the links
        assert ImportService(db).sync_account(account.id, days=90).error is None
        db.expire_all()
        assert dict(db.query(OrderRaw.offer_id, OrderRaw.sku).filter_by(account_id=account.id).all()) == expected
        assert dict(db.query(OfferCache.offer_id, OfferCache.sku).filter_by(account_id=account.id).all()) == expected
        assert {m.sku_key for m in db.query(SkuMaster).filter_by(tenant_id=tenant)} == {
            "MAGNEZ", "UPC", "ZESTAW-1", "ZESTAW-2", "5900000000001", "5909999999999", "NOWY",
        }
    row = {r.sku_key: r for r in engine_for(db, tenant).products(period(), account_id=account.id)}["MAGNEZ"]
    assert (row.units_sold, row.revenue_net) == (1, "100.00")  # 8% VAT from the card


def test_shopify_barcode_links_orders_already_on_the_first_sync(db_session, tenant, monkeypatch):
    db = db_session
    add_card(db, tenant, allegro_account(db, tenant), "a1", "MAGNEZ", "5901234567890")
    account = add_account(db, tenant, "shopify", "test-shop.myshopify.com")
    account.access_token = encrypt_secret(SHOPIFY_TOKEN)
    db.commit()
    serve(monkeypatch, FakeShopify(
        orders=[shopify_order(1, [shopify_line(11, sku="mg-60", variant=7, quantity=1, price="50.00")])],
        variants=[shopify_variant(7, sku="mg-60", barcode="5901234567890")],
    ))
    assert ImportService(db).sync_account(account.id, days=90).error is None
    db.expire_all()
    assert [o.sku for o in db.query(OrderRaw).filter_by(account_id=account.id)] == ["MAGNEZ"]
    assert [m.sku_key for m in db.query(SkuMaster).filter_by(tenant_id=tenant)] == ["MAGNEZ"]


def test_ean_shared_by_several_cards(db_session, tenant):
    db = db_session
    allegro = allegro_account(db, tenant)
    db.query(Account).filter_by(id=allegro).update({"access_token": "token"})
    # Old spelling, current SKU and a set: the active single unit wins.
    add_card(db, tenant, allegro, "a1", "FS BOSWELLIA", "5900000000011")
    add_card(db, tenant, allegro, "a2", "FS Boswellia", "5900000000011", stock=5)
    add_card(db, tenant, allegro, "a3", "2 x FS Boswellia", "5900000000011", stock=2, multiplier=2)
    # Two active single units, and a set without a single unit: no guessing.
    add_card(db, tenant, allegro, "a4", "A", "5900000000022", stock=1)
    add_card(db, tenant, allegro, "a5", "B", "5900000000022", stock=1)
    add_card(db, tenant, allegro, "a6", "2 x C", "5900000000033", stock=1, multiplier=2)
    products = [(code, None) for code in ("5900000000011", "5900000000022", "5900000000033")]
    assert link_skus(db, tenant, products) == {("5900000000011", None): "FS Boswellia"}


def test_ean_never_links_to_another_company(db_session, tenant):
    other = make_tenant(db_session)
    try:
        add_card(db_session, other, allegro_account(db_session, other), "a1", "OBCY", "5901234567890")
        assert link_skus(db_session, tenant, [("5901234567890", None)]) == {}
        assert link_skus(db_session, other, [("5901234567890", None)]) == {("5901234567890", None): "OBCY"}
    finally:
        drop_tenant(db_session, other)
