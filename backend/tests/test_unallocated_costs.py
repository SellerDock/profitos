from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.core.tenant import TenantScope
from app.models.account import Account
from app.models.raw_data import AllegroAdsImport, OfferCache, OrderRaw
from app.models.sku import SkuMaster
from app.models.tenant import Tenant
from app.services.dashboard_engine import DashboardEngine, Period


def test_imported_ads_for_sku_without_sales(db_session):
    suffix = uuid4().hex
    ads_sku, sold_sku = f"ads-{suffix}", f"sold-{suffix}"
    try:
        if db_session.get(Tenant, 1) is None:
            db_session.add(Tenant(id=1, name="Operator", slug="operator", is_active=True))
            db_session.flush()
        account = Account(tenant_id=1, name=suffix, allegro_client_id=suffix,
                          allegro_client_secret="test", color="#111827")
        db_session.add_all([account, SkuMaster(tenant_id=1, sku_key=ads_sku, name=ads_sku),
                            SkuMaster(tenant_id=1, sku_key=sold_sku, name=sold_sku)])
        db_session.flush()
        db_session.add_all([
            OfferCache(tenant_id=1, account_id=account.id, offer_id=suffix, sku=ads_sku),
            AllegroAdsImport(tenant_id=1, account_id=account.id, offer_id=suffix,
                             campaign_name="test", ad_date=date(2026, 4, 15), cost=Decimal("123")),
            OrderRaw(tenant_id=1, account_id=account.id, line_item_id=f"{suffix}-1",
                     order_id=f"{suffix}-1", offer_id=f"{suffix}-sold", sku=sold_sku,
                     buyer_login="buyer", quantity=1, unit_price=Decimal("10"),
                     vat_rate=Decimal("23"), delivery_amount=Decimal("0"), currency="PLN",
                     status="READY_FOR_PROCESSING", bought_at=datetime(2026, 4, 15, 12)),
        ])
        db_session.flush()
        engine = DashboardEngine(TenantScope(db_session, SimpleNamespace(id=1, tenant_id=1)))
        period = Period(date_from=datetime(2026, 4, 1), date_to=datetime(2026, 4, 30, 23, 59), label="test")
        rows = {row.sku_key: row for row in engine.products(period, account.id, None, "PLN")}
        assert sold_sku in rows
        assert rows[ads_sku].units_sold == 0
        assert Decimal(rows[ads_sku].revenue_gross) == 0
        assert Decimal(rows[ads_sku].ads_imported_cost) == Decimal("123")
        assert Decimal(rows[ads_sku].ads_cost) == Decimal("123")
    finally:
        db_session.rollback()
