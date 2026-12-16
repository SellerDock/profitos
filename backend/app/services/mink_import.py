"""Transactional import of reconciled daily Mink spending from an operator job."""
import json
import sys
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models.account import Account
from app.models.raw_data import AllegroAdsImport

# This key is reserved in the manual importer. One aggregate per offer/day.
MINK_CAMPAIGN = "__profitos_mink_daily_v1__"


def import_days(db, *, tenant_id, account_id, merchant_id, days):
    account = db.scalar(select(Account.id).where(
        Account.tenant_id == tenant_id, Account.id == account_id,
        Account.allegro_user_id == str(merchant_id),
    ).with_for_update())
    if not account or not days:
        raise ValueError("Missing daily report or account mismatch")

    rows = []
    total = Decimal(0)
    for day, report in days.items():
        ad_date = date.fromisoformat(day)
        costs = report["offers"]
        day_total = Decimal(0)
        for offer, raw in costs.items():
            cost = Decimal(raw)
            if not offer.isdigit() or not cost.is_finite() or cost < 0 or cost != cost.quantize(Decimal(".01")):
                raise ValueError("Invalid offer cost")
            day_total += cost
            if cost:
                rows.append(dict(tenant_id=tenant_id, account_id=account_id, ad_date=ad_date,
                                 offer_id=offer, campaign_name=MINK_CAMPAIGN, cost=cost,
                                 imported_filename="Mink MCP"))
        if day_total != Decimal(report["total"]):
            raise ValueError("Mink offer costs do not match the daily report")
        total += day_total

    # Replace only complete days from this source, including corrections to zero.
    model = AllegroAdsImport
    scoped = (model.tenant_id == tenant_id, model.account_id == account_id,
              model.campaign_name == MINK_CAMPAIGN,
              model.ad_date.in_([date.fromisoformat(day) for day in days]))
    existing = db.scalars(select(model).where(*scoped)).all()
    if any(row.imported_filename != "Mink MCP" for row in existing):
        raise ValueError("Campaign key already in use")
    old = {(r.ad_date, r.offer_id): r for r in existing}
    changed = []
    for row in rows:
        prior = old.pop((row["ad_date"], row["offer_id"]), None)
        if prior is None or prior.cost != row["cost"]:
            changed.append(row)
    for stale in old.values():
        db.delete(stale)
    if changed:
        stmt = insert(model).values(changed)
        db.execute(stmt.on_conflict_do_update(
            constraint="uq_ads_import_key",
            set_={"cost": stmt.excluded.cost, "imported_at": stmt.excluded.imported_at},
        ))
    return dict(days=len(days), rows=len(rows), offers=len({r["offer_id"] for r in rows}),
                total=str(total), changed=len(changed), removed=len(old))


if __name__ == "__main__":
    from app.core.database import SessionLocal

    with SessionLocal.begin() as session:
        result = import_days(session, **json.load(sys.stdin))
    print(json.dumps(result))
