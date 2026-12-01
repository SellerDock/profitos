from enum import IntEnum

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.raw_data import StockSetting


class StockAggregation(IntEnum):
    SHARED = 0
    ALLOCATED = 1


STOCK_ALIASES_CTE = """
    WITH aliases AS (
        SELECT DISTINCT ON (account_id, sku_master_id, raw_name)
               account_id, sku_master_id, raw_name, multiplier
        FROM sku_aliases
        WHERE tenant_id = :tenant_id
        ORDER BY account_id, sku_master_id, raw_name, id
    )
"""


def allegro_quantities(db: Session, tenant_id: int, account_id: int | None = None) -> dict[str, int]:
    setting = db.get(StockSetting, (tenant_id, "stock_aggregation"))
    use_sum = setting is not None and setting.value == StockAggregation.ALLOCATED
    account_filter = "AND oc.account_id = :account_id" if account_id is not None else ""

    rows = db.execute(text(f"""
        {STOCK_ALIASES_CTE}
        SELECT oc.sku,
               CASE WHEN :use_sum THEN SUM(oc.stock_available * COALESCE(alias.multiplier, 1))
                    ELSE MAX(oc.stock_available * COALESCE(alias.multiplier, 1)) END AS quantity
        FROM offers_cache oc
        JOIN accounts a ON a.id = oc.account_id AND a.tenant_id = oc.tenant_id
        JOIN sku_masters sm ON sm.tenant_id = oc.tenant_id AND sm.sku_key = oc.sku
        LEFT JOIN aliases alias ON alias.account_id = oc.account_id
            AND alias.sku_master_id = sm.id AND alias.raw_name = COALESCE(oc.name, oc.sku)
        WHERE oc.tenant_id = :tenant_id AND oc.stock_available IS NOT NULL
          AND a.access_token IS NOT NULL
          {account_filter}
        GROUP BY oc.sku
    """), {"tenant_id": tenant_id, "account_id": account_id, "use_sum": use_sum})
    return {row.sku: int(row.quantity) for row in rows}
