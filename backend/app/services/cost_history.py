"""Select encrypted cost history using the local dates of sold units."""
from collections import defaultdict
from decimal import Decimal
from collections.abc import Mapping

from sqlalchemy import text


def _value(entry, key):
    return entry[key] if isinstance(entry, Mapping) else getattr(entry, key)


def pick_history_entry(entries, sale_date):
    if not entries:
        return None
    earlier = [entry for entry in entries if _value(entry, "valid_from") <= sale_date]
    active = [entry for entry in earlier if _value(entry, "valid_to") is None or sale_date < _value(entry, "valid_to")]
    key = lambda entry: (_value(entry, "valid_from"), _value(entry, "id"))
    if active:
        return max(active, key=key), "history"
    if earlier:
        return max(earlier, key=key), "history"
    return min(entries, key=key), "before_history"


def build_cost_segments(db, tenant_id, sku_to_source, df, dt, currency, account_id):
    if not sku_to_source:
        return {}
    account_filter = "AND o.account_id = :account_id" if account_id else ""
    sales = db.execute(text(f"""
        SELECT trim(o.sku) AS sku,
               ((o.bought_at AT TIME ZONE 'UTC') AT TIME ZONE 'Europe/Warsaw')::date AS sale_date,
               SUM(o.quantity) AS units
        FROM orders_raw o
        WHERE o.tenant_id = :tenant_id AND o.status = 'READY_FOR_PROCESSING'
          AND o.fulfillment_status IS DISTINCT FROM 'CANCELLED'
          AND o.bought_at >= :df AND o.bought_at < :dt
          AND (o.currency = :currency OR o.currency IS NULL)
          AND trim(o.sku) = ANY(:skus)
          {account_filter}
        GROUP BY trim(o.sku), sale_date
    """), {"tenant_id": tenant_id, "df": df, "dt": dt, "currency": currency,
           "account_id": account_id, "skus": list(sku_to_source)}).mappings().all()
    history = db.execute(text("""
        SELECT id, sku_master_id, valid_from, valid_to, ciphertext, nonce, key_version, aad_context
        FROM encrypted_sku_cost_history
        WHERE tenant_id = :tenant_id AND sku_master_id = ANY(:source_ids)
    """), {"tenant_id": tenant_id, "source_ids": list(set(sku_to_source.values()))}).mappings().all()
    by_source = defaultdict(list)
    for entry in history:
        by_source[entry["sku_master_id"]].append(entry)
    grouped = defaultdict(dict)
    totals = defaultdict(Decimal)
    for sale in sales:
        sku = sale["sku"]
        selected = pick_history_entry(by_source[sku_to_source[sku]], sale["sale_date"])
        if selected is None:
            continue
        entry, source = selected
        units = Decimal(sale["units"] or 0)
        key = (entry["id"], source)
        if key not in grouped[sku]:
            grouped[sku][key] = [entry, source, Decimal(0)]
        grouped[sku][key][2] += units
        totals[sku] += units
    result = {}
    for sku, groups in grouped.items():
        if not totals[sku]:
            continue
        segments = []
        for entry, source, units in groups.values():
            segments.append({
                "history_id": entry["id"], "valid_from": entry["valid_from"].isoformat(),
                "valid_to": entry["valid_to"].isoformat() if entry["valid_to"] else None,
                "source": source, "share": units / totals[sku],
                "encrypted_cost": {key: entry[key] for key in ("ciphertext", "nonce", "key_version", "aad_context")},
            })
        result[sku] = sorted(segments, key=lambda segment: (segment["valid_from"], segment["history_id"], segment["source"]))
    return result
