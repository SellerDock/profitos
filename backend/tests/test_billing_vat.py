from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.tenant import TenantScope
from app.models.raw_data import BillingRaw
from app.services.allegro import AllegroService
from app.services.dashboard_engine import DashboardEngine, Period
from app.services.import_service import ImportService


@pytest.mark.parametrize("tax, expected, annotation", [
    ({"percentage": "23"}, Decimal("23"), None),
    ({"percentage": "23.00"}, Decimal("23.00"), None),
    ({"percentage": 23}, Decimal("23"), None),
    ({"percentage": "8,0"}, Decimal("8.0"), None),
    (None, None, None),
    ({"annotation": "VAT_EXEMPT"}, None, "VAT_EXEMPT"),
    ({"percentage": "101"}, None, None),
    ({"percentage": "NaN"}, None, None),
])
def test_parse_billing_tax(monkeypatch, tax, expected, annotation):
    service = AllegroService(None)
    monkeypatch.setattr(service, "refresh_token_if_needed", lambda account_id: object())
    monkeypatch.setattr(service, "_paginate_by_date_windows", lambda *a, **k: [{"id": "1", "tax": tax}])
    row = service.get_all_billing(1, "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z")[0]
    assert row["tax_percentage"] == expected
    assert row["tax_annotation"] == annotation


@pytest.mark.parametrize("rates, annotations, amounts, expected, default_share", [
    ([None, None], [None, None], ["-123", "-123"], "200.00", Decimal("1")),
    ([Decimal("0"), None], [None, "VAT_EXEMPT"], ["-123", "-123"], "246.00", Decimal("0")),
    ([Decimal("23"), Decimal("8")], [None, None], ["-123", "-108"], "200.00", Decimal("0")),
])
def test_dashboard_billing_vat(seeded_db, rates, annotations, amounts, expected, default_share):
    db = seeded_db["db"]
    account_id = seeded_db["account_id"]
    for i, (rate, annotation, amount) in enumerate(zip(rates, annotations, amounts)):
        db.add(BillingRaw(tenant_id=1, account_id=account_id, entry_id=f"contract-billing-vat-{i}",
                          type="INS", amount=Decimal(amount), currency="PLN", occurred_at=datetime(2024, 1, 10, 12),
                          tax_percentage=rate, tax_annotation=annotation))
    db.commit()
    period = Period(date_from=datetime(2024, 1, 9, 23), date_to=datetime(2024, 1, 10, 22, 59, 59), label="VAT")
    scope = TenantScope(db, SimpleNamespace(id=1, tenant_id=1))
    summary = DashboardEngine(scope).summary(period, account_id, "PLN")
    assert summary.total_allegro_net == expected
    assert Decimal(summary.billing_vat_default_share) == default_share


def test_sync_updates_existing_tax(seeded_db, monkeypatch):
    db = seeded_db["db"]
    account_id = seeded_db["account_id"]
    row = BillingRaw(tenant_id=1, account_id=account_id, entry_id="contract-billing-vat-upsert", type="INS",
                     amount=Decimal("-123"), currency="PLN", occurred_at=datetime(2024, 1, 10, 12))
    db.add(row)
    db.commit()
    service = ImportService(db)
    monkeypatch.setattr(service.allegro, "get_all_billing", lambda *a: [{
        "entry_id": row.entry_id, "offer_id": None, "order_id": None, "type": "INS",
        "amount": "-123", "currency": "PLN", "occurred_at": "2024-01-10T12:00:00Z",
        "tax_percentage": Decimal("8"), "tax_annotation": None,
    }])
    assert service._sync_billing(account_id, 1, "2024-01-10", "2024-01-11") == 1
    db.expire_all()
    assert db.query(BillingRaw).filter_by(entry_id="contract-billing-vat-upsert").one().tax_percentage == Decimal("8")


def test_sku_billing_vat_uses_allocated_entries(seeded_db):
    from datetime import date
    from app.services.dashboard_engine import _build_attributed_sku_billing_sql, _build_attributed_sku_detail_billing_sql

    db = seeded_db["db"]
    account_id = seeded_db["account_id"]
    for i, (amount, rate) in enumerate((("-123", "23"), ("-108", "8"))):
        db.add(BillingRaw(tenant_id=1, account_id=account_id, entry_id=f"contract-billing-vat-sku-{i}",
                          offer_id="contract-offer-a", type="CPF", amount=Decimal(amount), currency="PLN",
                          occurred_at=datetime(2024, 1, 10, 12), tax_percentage=Decimal(rate)))
    db.commit()
    params = {"tenant_id": 1, "currency": "PLN", "df_date": date(2024, 1, 10),
              "dt_date": date(2024, 1, 10), "sku": "TEST-A"}
    detail = db.execute(_build_attributed_sku_detail_billing_sql(account_id), params).mappings().one()
    rows = db.execute(_build_attributed_sku_billing_sql(account_id), params).mappings().all()
    product = next(row for row in rows if row["sku"] == "TEST-A")
    for row in (detail, product):
        net = Decimal(row["coins_cost"]) / Decimal("1.23") + Decimal(row["coins_cost_vat_delta"])
        assert net.quantize(Decimal("0.01")) == Decimal("-200.00")
