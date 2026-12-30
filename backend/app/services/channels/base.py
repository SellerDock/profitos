"""Channel-neutral data model shared by the Empik and Shopify clients.

Each client normalises its API into these records; ChannelImportService stores
them in the same raw tables that Allegro data uses.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Protocol

CENT = Decimal("0.01")
# orders_raw.line_item_id, billing_raw.entry_id and payment_refunds_raw.refund_id
_MAX_ID = 64

STATUS_READY = "READY_FOR_PROCESSING"
STATUS_CANCELLED = "CANCELLED"
STATUS_PENDING = "FILLED_IN"

EMPIK_COMMISSION = "EMPIK_COMMISSION"
SHOPIFY_PAYMENTS_FEE = "SHOPIFY_PAYMENTS_FEE"
CHANNEL_BILLING_TYPES = {"empik": (EMPIK_COMMISSION,), "shopify": (SHOPIFY_PAYMENTS_FEE,)}


class ChannelError(Exception):
    """A channel failure with a user-facing Polish message (never contains secrets)."""


class ChannelAuthError(ChannelError):
    pass


class ChannelInputError(ChannelError):
    """The user entered something invalid; nothing was sent to the channel."""


class ChannelBusyError(ChannelError):
    pass


@dataclass(frozen=True)
class ChannelIdentity:
    external_id: str
    name: str
    currency: str
    has_read_all_orders: bool = True


@dataclass(frozen=True)
class ChannelOrderLine:
    line_item_id: str
    order_id: str
    offer_id: str | None
    sku: str | None
    buyer_login: str | None
    quantity: int
    unit_price: Decimal  # gross
    vat_rate: Decimal | None
    delivery_amount: Decimal  # gross, per order (repeated on every line)
    currency: str
    status: str
    bought_at: datetime | None  # naive UTC


@dataclass(frozen=True)
class ChannelBillingEntry:
    entry_id: str
    order_id: str | None
    offer_id: str | None
    type: str
    amount: Decimal  # negative = cost
    currency: str
    tax_percentage: Decimal | None
    occurred_at: datetime | None


@dataclass(frozen=True)
class ChannelRefundLine:
    line_item_id: str
    refund_type: str  # "QUANTITY" | "AMOUNT"
    quantity: int | None
    value_amount: Decimal | None
    currency: str


@dataclass(frozen=True)
class ChannelRefund:
    refund_id: str
    order_id: str
    status: str
    created_at: datetime | None
    total_amount: Decimal
    delivery_amount: Decimal
    currency: str
    reason: str | None
    lines: tuple[ChannelRefundLine, ...] = ()


@dataclass(frozen=True)
class ChannelOffer:
    offer_id: str
    sku: str | None
    name: str | None
    price: Decimal | None
    vat_rate: Decimal | None
    stock_available: int | None
    currency: str
    ean: str | None
    active: bool


@dataclass
class ChannelOrdersBatch:
    orders: list[ChannelOrderLine] = field(default_factory=list)
    billing: list[ChannelBillingEntry] = field(default_factory=list)
    refunds: list[ChannelRefund] = field(default_factory=list)


class ChannelClient(Protocol):
    def verify(self) -> ChannelIdentity: ...

    def fetch_orders(self, updated_from: datetime) -> ChannelOrdersBatch: ...

    def fetch_offers(self) -> list[ChannelOffer]: ...


def decimal_value(value) -> Decimal:
    """Exact Decimal of an API number; a missing value is zero."""
    if value is None or value == "":
        return Decimal("0")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ChannelError("Kanał sprzedaży zwrócił niepoprawną kwotę.") from None
    if not result.is_finite():
        raise ChannelError("Kanał sprzedaży zwrócił niepoprawną kwotę.")
    return result


def money(value) -> Decimal:
    return decimal_value(value).quantize(CENT, rounding=ROUND_HALF_UP)


def parse_datetime(value: str | None) -> datetime | None:
    """ISO 8601 to naive UTC, the convention of the raw tables."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def iso_utc(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def scoped_id(prefix: str, account_id: int, *parts) -> str:
    """Account-prefixed key for columns that are unique across all tenants."""
    value = f"{prefix}{account_id}:" + ":".join(str(part) for part in parts)
    if len(value) <= _MAX_ID:
        return value
    # Keep a readable head and replace the tail with a hash of the whole key.
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]
    return value[:_MAX_ID - len(digest)] + digest
