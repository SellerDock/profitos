"""Match products of other sales channels to existing product cards by EAN."""
from __future__ import annotations

import re
from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.sku import SkuMaster

_GTIN = re.compile(r"[0-9]{8,14}")


def _gtin(value: str | None) -> str | None:
    """EAN/UPC without leading zeros (channels pad the same code differently)."""
    value = (value or "").strip()
    return value.lstrip("0") or None if _GTIN.fullmatch(value) else None


def link_skus(db: Session, tenant_id: int, products: Iterable[tuple[str | None, str | None]]) -> dict[tuple, str]:
    """Map (sku, ean) to the SKU of an existing product card.

    Only SKUs without a card of their own are mapped, by the EAN or by the SKU
    itself when it is an EAN (common in Empik). Sets ("2 x ...") share the EAN of
    a single unit and are never chosen. Of several single-unit cards, e.g. old
    spellings of a SKU, the only one with an active offer wins; otherwise the
    EAN is ambiguous and the SKU stays as it is.
    """
    products = {(sku, ean) for sku, ean in products if sku}
    if not products:
        return {}
    known = {
        key for (key,) in db.query(SkuMaster.sku_key)
        .filter(SkuMaster.tenant_id == tenant_id, SkuMaster.sku_key.in_({sku for sku, _ in products}))
    }
    codes = {
        product: _gtin(product[1]) or _gtin(product[0])
        for product in products if product[0] not in known
    }
    wanted = sorted({code for code in codes.values() if code})
    if not wanted:
        return {}
    singles: dict[str, dict[str, bool]] = {}
    for code, sku_key, active in db.execute(
        text("""
            SELECT ltrim(trim(oc.ean), '0'), sm.sku_key,
                   BOOL_OR(oc.stock_available IS NOT NULL AND a.access_token IS NOT NULL)
            FROM offers_cache oc
            JOIN accounts a ON a.id = oc.account_id AND a.tenant_id = :tenant_id
            JOIN sku_masters sm ON sm.tenant_id = :tenant_id AND sm.sku_key = trim(oc.sku)
            WHERE oc.tenant_id = :tenant_id AND ltrim(trim(oc.ean), '0') = ANY(:codes)
              AND COALESCE((SELECT MIN(sa.multiplier) FROM sku_aliases sa
                            WHERE sa.tenant_id = :tenant_id AND sa.sku_master_id = sm.id), 1) = 1
            GROUP BY 1, 2
        """),
        {"tenant_id": tenant_id, "codes": wanted},
    ):
        singles.setdefault(code, {})[sku_key] = active
    cards = {code: _only_card(candidates) for code, candidates in singles.items()}
    return {product: cards[code] for product, code in codes.items() if code and cards.get(code)}


def _only_card(candidates: dict[str, bool]) -> str | None:
    """The single candidate, or the single one with an active offer."""
    if len(candidates) > 1:
        candidates = {sku_key: active for sku_key, active in candidates.items() if active}
    return next(iter(candidates)) if len(candidates) == 1 else None
