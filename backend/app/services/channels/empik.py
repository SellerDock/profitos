"""Empik Marketplace client (Mirakl seller API)."""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal

from app.core.config import settings
from app.services.channels.base import (
    CENT,
    EMPIK_COMMISSION,
    STATUS_CANCELLED,
    STATUS_PENDING,
    STATUS_READY,
    ChannelBillingEntry,
    ChannelError,
    ChannelIdentity,
    ChannelOffer,
    ChannelOrderLine,
    ChannelOrdersBatch,
    ChannelRefund,
    ChannelRefundLine,
    decimal_value,
    iso_utc,
    money,
    parse_datetime,
    scoped_id,
)
from app.services.channels.http import ChannelHttp, check_credential

logger = logging.getLogger("apos.channels.empik")

PAGE_SIZE = 100
_PREFIX = "em"
_READY_STATES = frozenset({
    "SHIPPING", "SHIPPED", "TO_COLLECT", "RECEIVED", "CLOSED", "REFUNDED",
    "INCIDENT_OPEN", "INCIDENT_CLOSED", "WAITING_REFUND", "WAITING_REFUND_PAYMENT",
})
_CANCELLED_STATES = frozenset({"REFUSED", "CANCELED"})
_PENDING_STATES = frozenset({
    "STAGING", "WAITING_ACCEPTANCE", "WAITING_DEBIT", "WAITING_DEBIT_PAYMENT",
})


# ── Interpretation of Mirakl amounts ───────────────────────────────────────────
# Assumption for all functions below, to be confirmed on a live account:
# order_lines[].price, quantity and total_commission are the ORIGINAL values and
# are not reduced by refunds[] or cancelations[].

def line_status(line_state: str | None, order_state: str | None) -> str:
    """Status of one line; a refused or cancelled order cancels every line.

    Assumes price/quantity/commission keep their original values after refunds,
    so refunded lines remain sales and the refund is recorded separately.
    """
    if order_state in _CANCELLED_STATES:
        return STATUS_CANCELLED
    state = line_state or order_state
    if state in _READY_STATES:
        return STATUS_READY
    if state in _CANCELLED_STATES:
        return STATUS_CANCELLED
    if state not in _PENDING_STATES:
        logger.warning("Unknown Empik order state: %s", state)
    return STATUS_PENDING


def tax_sum(taxes) -> Decimal:
    """Total of a Mirakl taxes[] list (assumed to apply to the original amount)."""
    return sum((money(tax.get("amount")) for tax in taxes or []), Decimal("0"))


def single_vat_rate(taxes) -> Decimal | None:
    """VAT percentage when exactly one tax carries a rate, otherwise unknown.

    Assumes a percentage (23); a value below 1 can only be a fraction (0.23).
    """
    rates = [decimal_value(tax["rate"]) for tax in taxes or [] if tax.get("rate") not in (None, "")]
    return _percentage(rates[0]) if len(rates) == 1 else None


def _percentage(rate: Decimal) -> Decimal | None:
    if 0 < rate < 1:
        rate *= 100
    return rate.quantize(CENT) if 0 <= rate <= 100 else None


def line_commission(line: dict) -> Decimal | None:
    """Gross commission of the original line, positive; None when not reported.

    Assumes total_commission is not reduced by refunds (those carry their own
    commission amounts, see returned_commission).
    """
    if line.get("total_commission") is not None:
        return money(line["total_commission"])
    if line.get("commission_fee") is None:
        return None
    return money(line["commission_fee"]) + money(line.get("commission_vat"))


def returned_commission(adjustment: dict) -> Decimal:
    """Commission returned to the seller by one refund or cancelation, positive.

    Assumes it is not already netted out of the line's total_commission.
    """
    if adjustment.get("commission_total_amount") is not None:
        return abs(money(adjustment["commission_total_amount"]))
    return abs(money(adjustment.get("commission_amount")) + money(adjustment.get("commission_tax_amount")))


def adjustment_amounts(adjustment: dict, tax_excluded: bool) -> tuple[Decimal, Decimal]:
    """Gross (goods, shipping) of one refund or cancelation.

    Assumes `amount` excludes shipping and both values are positive deductions
    from the original line.
    """
    goods = abs(money(adjustment.get("amount")))
    shipping = abs(money(adjustment.get("shipping_amount")))
    if tax_excluded:
        goods += abs(tax_sum(adjustment.get("taxes")))
        shipping += abs(tax_sum(adjustment.get("shipping_taxes")))
    return goods, shipping


def adjustment_type(quantity: int, goods: Decimal, unit_price: Decimal) -> str:
    """QUANTITY when the money equals whole units at the original unit price.

    The 0.02 per unit tolerance covers rounding of price / quantity.
    """
    if quantity > 0 and abs(goods - quantity * unit_price) <= Decimal("0.02") * quantity:
        return "QUANTITY"
    return "AMOUNT"


class EmpikClient:
    def __init__(self, api_key: str, account_id: int = 0, *, transport=None, sleep=None):
        self._api_key = check_credential(api_key)
        self.account_id = account_id
        self.base_url = settings.EMPIK_API_BASE_URL.rstrip("/")
        self.http = ChannelHttp("Empik", transport=transport, sleep=sleep)

    def _get(self, path: str, params: dict | None = None) -> dict:
        response = self.http.request(
            "GET", f"{self.base_url}{path}", params=params,
            headers={"Authorization": self._api_key, "Accept": "application/json"},
        )
        return self.http.json(response)

    def _paginate(self, path: str, key: str, params: dict) -> list[dict]:
        rows: list[dict] = []
        offset = 0
        while True:
            data = self._get(path, {**params, "max": PAGE_SIZE, "offset": offset})
            page = data.get(key)
            if not isinstance(page, list):
                raise ChannelError("Empik zwrócił niepoprawną odpowiedź.")
            rows.extend(page)
            offset += len(page)
            total = data.get("total_count")
            if not page or (offset >= int(total) if total is not None else len(page) < PAGE_SIZE):
                return rows

    def verify(self) -> ChannelIdentity:
        data = self._get("/api/account")
        shop_id = data.get("shop_id")
        if shop_id in (None, ""):
            raise ChannelError("Empik nie zwrócił identyfikatora sklepu.")
        return ChannelIdentity(
            external_id=str(shop_id),
            name=data.get("shop_name") or f"Empik {shop_id}",
            currency=data.get("currency_iso_code") or "PLN",
        )

    def fetch_orders(self, updated_from: datetime) -> ChannelOrdersBatch:
        orders = self._paginate(
            "/api/orders", "orders",
            {"start_update_date": iso_utc(updated_from), "paginate": "true"},
        )
        batch = ChannelOrdersBatch()
        # An order updated while paging can appear twice; the later copy wins.
        for order in {order["order_id"]: order for order in orders}.values():
            self._add_order(batch, order)
        return batch

    def _add_order(self, batch: ChannelOrdersBatch, order: dict) -> None:
        order_id = str(order["order_id"])
        currency = order.get("currency_iso_code") or "PLN"
        excluded = order.get("order_tax_mode") == "TAX_EXCLUDED"
        created = parse_datetime(order.get("created_date"))
        lines = [
            (line, line_status(line.get("order_line_state"), order.get("order_state")))
            for line in order.get("order_lines") or []
        ]
        active = [line for line, status in lines if status != STATUS_CANCELLED]
        if any(line.get("shipping_price") is not None for line in active):
            delivery = sum((money(line.get("shipping_price")) for line in active), Decimal("0"))
        else:
            delivery = money(order.get("shipping_price"))
        if excluded:
            delivery += sum((tax_sum(line.get("shipping_taxes")) for line in active), Decimal("0"))

        for line, status in lines:
            line_id = scoped_id(_PREFIX, self.account_id, line["order_line_id"])
            quantity = int(line.get("quantity") or 0)
            total = money(line.get("price"))
            if excluded:
                total += tax_sum(line.get("taxes"))
            unit_price = money(total / quantity) if quantity > 0 else Decimal("0.00")
            offer_id = str(line["offer_id"]) if line.get("offer_id") is not None else None
            batch.orders.append(ChannelOrderLine(
                line_item_id=line_id,
                order_id=order_id,
                offer_id=offer_id,
                sku=line.get("offer_sku") or None,
                buyer_login=None,  # data minimisation: no buyer data is stored
                quantity=quantity,
                unit_price=unit_price,
                vat_rate=single_vat_rate(line.get("taxes")),
                delivery_amount=delivery,
                currency=currency,
                status=status,
                bought_at=created,
            ))

            commission_vat = line.get("commission_rate_vat")
            commission_vat = _percentage(decimal_value(commission_vat)) if commission_vat is not None else None

            def commission(entry_id: str, amount: Decimal, *, offer_id=offer_id,
                           commission_vat=commission_vat) -> None:
                batch.billing.append(ChannelBillingEntry(
                    entry_id=entry_id, order_id=order_id, offer_id=offer_id,
                    type=EMPIK_COMMISSION, amount=amount, currency=currency,
                    tax_percentage=commission_vat, occurred_at=created,
                ))

            gross_commission = line_commission(line)
            if gross_commission is not None:
                amount = -gross_commission if status == STATUS_READY else Decimal("0.00")
                commission(scoped_id(_PREFIX, self.account_id, "c", line["order_line_id"]), amount)
            elif status == STATUS_READY:
                logger.warning("Empik line without commission data order=%s", order_id)

            if status != STATUS_READY:
                continue
            remaining = quantity
            # Cancelations of a live line first: they happened before any shipment.
            adjustments = [("x", item) for item in line.get("cancelations") or []]
            adjustments += [("r", item) for item in line.get("refunds") or []]
            for index, (kind, item) in enumerate(adjustments):
                external_id = item.get("id") or f"{line['order_line_id']}:{index}"
                goods, shipping = adjustment_amounts(item, excluded)
                requested = int(item.get("quantity") or 0)
                units = min(requested, remaining)
                refund_type = adjustment_type(requested, goods, unit_price)
                refund_lines: tuple[ChannelRefundLine, ...] = ()
                if refund_type == "QUANTITY":
                    if units > 0:
                        refund_lines = (ChannelRefundLine(line_id, "QUANTITY", units, None, currency),)
                        remaining -= units
                elif goods > 0:
                    refund_lines = (ChannelRefundLine(line_id, "AMOUNT", None, goods, currency),)
                state = item.get("state") or item.get("refund_state")
                batch.refunds.append(ChannelRefund(
                    refund_id=scoped_id(_PREFIX, self.account_id, kind, external_id),
                    order_id=order_id,
                    status="SUCCESS" if kind == "x" or state == "REFUNDED" else "IN_PROGRESS",
                    created_at=parse_datetime(item.get("created_date")) or created,
                    total_amount=goods + shipping,
                    delivery_amount=shipping,
                    currency=currency,
                    reason=(item.get("reason_code") or None),
                    lines=refund_lines,
                ))
                returned = returned_commission(item)
                if returned:
                    commission(scoped_id(_PREFIX, self.account_id, kind + "c", external_id), returned)

    def fetch_offers(self) -> list[ChannelOffer]:
        offers: dict[str, ChannelOffer] = {}
        for offer in self._paginate("/api/offers", "offers", {}):
            offer_id = str(offer["offer_id"])
            active = bool(offer.get("active"))
            price = offer.get("price")
            stock = offer.get("quantity")
            ean = next(
                (ref.get("reference") for ref in offer.get("product_references") or []
                 if ref.get("reference_type") == "EAN"),
                None,
            )
            offers[offer_id] = ChannelOffer(
                offer_id=offer_id,
                sku=offer.get("shop_sku") or None,
                name=offer.get("product_title") or offer.get("shop_sku"),
                price=money(price) if active and price is not None else None,
                vat_rate=None,
                stock_available=max(int(stock), 0) if active and stock is not None else None,
                currency=offer.get("currency_iso_code") or "PLN",
                ean=ean,
                active=active,
            )
        return list(offers.values())
