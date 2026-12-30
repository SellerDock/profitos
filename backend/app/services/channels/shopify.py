"""Shopify Admin GraphQL client. Customer, address and e-mail fields are never requested."""
from __future__ import annotations

import logging
import math
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Callable

from app.core.config import settings
from app.services.channels.base import (
    CENT,
    SHOPIFY_PAYMENTS_FEE,
    STATUS_CANCELLED,
    STATUS_PENDING,
    STATUS_READY,
    ChannelAuthError,
    ChannelBillingEntry,
    ChannelError,
    ChannelIdentity,
    ChannelInputError,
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

logger = logging.getLogger("apos.channels.shopify")

_PREFIX = "sh"
_SHOP_DOMAIN = re.compile(r"[a-z0-9][a-z0-9-]{0,60}\.myshopify\.com")
REQUIRED_SCOPES = ("read_orders", "read_products")
ORDERS_PAGE_SIZE = 25
OFFERS_PAGE_SIZE = 100
_MAX_THROTTLE_RETRIES = 8
_TOKEN_MARGIN = timedelta(minutes=10)


def normalize_shop_domain(value: str) -> str:
    """Accept a shop handle, domain or admin URL; only *.myshopify.com is ever contacted."""
    host = (value or "").strip().lower()
    host = re.sub(r"^https?://", "", host).split("/", 1)[0]
    if host and "." not in host:
        host += ".myshopify.com"
    if not _SHOP_DOMAIN.fullmatch(host):
        raise ChannelInputError("Podaj adres sklepu w postaci nazwa-sklepu.myshopify.com.")
    return host


_MONEY = "{shopMoney{amount currencyCode}}"
_LINE_FIELDS = (
    "pageInfo{hasNextPage endCursor} nodes{id name sku quantity currentQuantity "
    f"discountedUnitPriceAfterAllDiscountsSet{_MONEY} "
    f"taxLines{{ratePercentage priceSet{_MONEY}}} variant{{legacyResourceId}}}}"
)
_SHIPPING_FIELDS = (
    "pageInfo{hasNextPage endCursor} "
    f"nodes{{discountedPriceSet{_MONEY} taxLines{{priceSet{_MONEY}}}}}"
)
_REFUND_LINE_FIELDS = (
    "pageInfo{hasNextPage endCursor} "
    f"nodes{{quantity lineItem{{id}} subtotalSet{_MONEY} totalTaxSet{_MONEY}}}"
)
_REFUND_SHIPPING_FIELDS = (
    "pageInfo{hasNextPage endCursor} "
    f"nodes{{subtotalAmountSet{_MONEY} taxAmountSet{_MONEY}}}"
)

VERIFY_QUERY = (
    "query Verify{shop{name myshopifyDomain currencyCode} "
    "currentAppInstallation{accessScopes{handle}}}"
)


def _orders_query(lines: int, shipping: int, refund_lines: int, refund_shipping: int) -> str:
    def sized(fields: str, field: str, size: int) -> str:
        return f"{field}(first:{size}){{{fields}}}"

    return (
        "query Orders($first:Int!,$after:String,$query:String!){"
        "orders(first:$first,after:$after,query:$query,sortKey:UPDATED_AT){"
        "pageInfo{hasNextPage endCursor} nodes{"
        "id legacyResourceId name createdAt processedAt cancelledAt test edited taxesIncluded currencyCode "
        "displayFinancialStatus displayFulfillmentStatus "
        f"{sized(_SHIPPING_FIELDS, 'shippingLines', shipping)} "
        f"{sized(_LINE_FIELDS, 'lineItems', lines)} "
        "transactions{id kind status test fees{id amount{amount currencyCode} "
        "taxAmount{amount currencyCode} type}} "
        f"refunds{{id legacyResourceId createdAt totalRefundedSet{_MONEY} "
        f"{sized(_REFUND_LINE_FIELDS, 'refundLineItems', refund_lines)} "
        f"{sized(_REFUND_SHIPPING_FIELDS, 'refundShippingLines', refund_shipping)}}}"
        "}}}"
    )


ORDERS_QUERY = _orders_query(50, 10, 50, 10)
# Used when even one order with the full nested pages exceeds the cost limit;
# the remaining nodes are then fetched page by page.
ORDERS_QUERY_SMALL = _orders_query(5, 2, 5, 2)
ORDER_LINES_QUERY = (
    "query OrderLines($id:ID!,$after:String){order(id:$id){"
    f"lineItems(first:50,after:$after){{{_LINE_FIELDS}}}}}}}"
)
ORDER_SHIPPING_QUERY = (
    "query OrderShipping($id:ID!,$after:String){order(id:$id){"
    f"shippingLines(first:10,after:$after){{{_SHIPPING_FIELDS}}}}}}}"
)
REFUND_LINES_QUERY = (
    "query RefundLines($id:ID!,$after:String){node(id:$id){... on Refund{"
    f"refundLineItems(first:50,after:$after){{{_REFUND_LINE_FIELDS}}}}}}}}}"
)
REFUND_SHIPPING_QUERY = (
    "query RefundShipping($id:ID!,$after:String){node(id:$id){... on Refund{"
    f"refundShippingLines(first:10,after:$after){{{_REFUND_SHIPPING_FIELDS}}}}}}}}}"
)
VARIANTS_QUERY = (
    "query Variants($first:Int!,$after:String){shop{currencyCode} "
    "productVariants(first:$first,after:$after){pageInfo{hasNextPage endCursor} nodes{"
    "legacyResourceId sku barcode displayName title price inventoryQuantity product{title status}}}}"
)


def _amount(money_bag: dict | None) -> Decimal:
    return money(((money_bag or {}).get("shopMoney") or {}).get("amount"))


def _gid_number(gid: str) -> str:
    return gid.rsplit("/", 1)[-1].split("?", 1)[0]


def order_status(order: dict) -> str:
    financial = order.get("displayFinancialStatus")
    if order.get("cancelledAt") or financial in ("VOIDED", "EXPIRED"):
        return STATUS_CANCELLED
    if financial in ("PAID", "PARTIALLY_PAID", "PARTIALLY_REFUNDED", "REFUNDED"):
        return STATUS_READY
    # Cash on delivery: unpaid, but the goods are already on their way.
    if order.get("displayFulfillmentStatus") in ("FULFILLED", "PARTIALLY_FULFILLED", "IN_PROGRESS"):
        return STATUS_READY
    return STATUS_PENDING


def split_by_weight(total: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Split money proportionally; the last weighted position takes the remainder."""
    if not weights:
        return []
    shares = [Decimal("0.00")] * len(weights)
    weight_sum = sum(weights, Decimal("0"))
    weighted = [i for i, weight in enumerate(weights) if weight > 0]
    if not weighted or weight_sum <= 0:
        shares[-1] = total
        return shares
    for i in weighted[:-1]:
        shares[i] = money(total * weights[i] / weight_sum)
    shares[weighted[-1]] = total - sum(shares, Decimal("0"))
    return shares


class ShopifyClient:
    def __init__(
        self,
        shop: str,
        account_id: int = 0,
        *,
        access_token: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        token_expires_at: datetime | None = None,
        on_token: Callable[[str, datetime], None] | None = None,
        transport=None,
        sleep=None,
    ):
        self.shop = normalize_shop_domain(shop)
        self.account_id = account_id
        self.access_token = check_credential(access_token) if access_token else None
        self.client_id = check_credential(client_id) if client_id else None
        self.client_secret = check_credential(client_secret) if client_secret else None
        self.token_expires_at = token_expires_at
        self.on_token = on_token
        self.http = ChannelHttp("Shopify", transport=transport, sleep=sleep)

    # ── Authentication ─────────────────────────────────────────────────────

    @property
    def _can_refresh(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def _refresh_token(self) -> None:
        response = self.http.request(
            "POST", f"https://{self.shop}/admin/oauth/access_token",
            data={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            headers={"Accept": "application/json"},
        )
        if response.status_code in (400, 401, 403):
            raise ChannelAuthError(
                "Shopify odrzucił Client ID i Secret. Sprawdź dane i czy aplikacja jest zainstalowana w sklepie."
            )
        data = self.http.json(response)
        token = data.get("access_token")
        if not token:
            raise ChannelAuthError("Shopify nie zwrócił tokenu dostępu.")
        self.access_token = check_credential(token)
        self.token_expires_at = (
            datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=int(data.get("expires_in") or 86399))
        )
        if self.on_token:
            self.on_token(self.access_token, self.token_expires_at)

    def _ensure_token(self) -> None:
        if not self._can_refresh:
            if not self.access_token:
                raise ChannelAuthError("Brak tokenu Shopify. Połącz konto ponownie.")
            return
        now = datetime.now(UTC).replace(tzinfo=None)
        if not self.access_token or not self.token_expires_at or self.token_expires_at - now < _TOKEN_MARGIN:
            self._refresh_token()

    # ── GraphQL ────────────────────────────────────────────────────────────

    def _graphql(self, query: str, variables: dict | None = None) -> dict:
        """Run one query. MAX_COST_EXCEEDED is raised as _CostExceeded for the pager."""
        self._ensure_token()
        url = f"https://{self.shop}/admin/api/{settings.SHOPIFY_API_VERSION}/graphql.json"
        refreshed = False
        throttled = 0
        while True:
            response = self.http.request(
                "POST", url, json={"query": query, "variables": variables or {}},
                headers={"X-Shopify-Access-Token": self.access_token, "Accept": "application/json"},
            )
            if response.status_code == 401 and self._can_refresh and not refreshed:
                refreshed = True
                self._refresh_token()
                continue
            payload = self.http.json(response)
            errors = payload.get("errors")
            if not errors:
                if not isinstance(payload.get("data"), dict):
                    raise ChannelError("Shopify zwrócił niepoprawną odpowiedź.")
                return payload["data"]
            if not isinstance(errors, list):
                raise ChannelError("Shopify zwrócił błąd zapytania.")
            codes = {(error.get("extensions") or {}).get("code") for error in errors}
            if "MAX_COST_EXCEEDED" in codes:
                raise _CostExceeded("Zapytanie do Shopify przekracza limit kosztu.")
            if "THROTTLED" in codes and throttled < _MAX_THROTTLE_RETRIES:
                throttled += 1
                self.http.sleep(_throttle_delay(payload))
                continue
            if "THROTTLED" in codes:
                raise ChannelError("Shopify ogranicza liczbę zapytań. Spróbuj ponownie później.")
            if "ACCESS_DENIED" in codes:
                raise ChannelAuthError(
                    "Shopify odmówił dostępu do danych. Sprawdź uprawnienia aplikacji "
                    "(read_orders, read_products)."
                )
            logger.warning("Shopify GraphQL errors: %s", sorted(str(code) for code in codes))
            raise ChannelError("Shopify zwrócił błąd zapytania.")

    def _pages(self, query: str, variables: dict, page_size: int):
        """Yield data of each page, shrinking the page when the query is too expensive."""
        cursor = None
        while True:
            try:
                data = self._graphql(query, {**variables, "first": page_size, "after": cursor})
            except _CostExceeded:
                if page_size <= 1:
                    raise
                page_size //= 2
                continue
            yield data
            connection = data.get("orders") or data.get("productVariants")
            info = connection["pageInfo"]
            if not info["hasNextPage"]:
                return
            cursor = _next_cursor(info, cursor)

    def _complete(self, connection: dict, query: str, node_id: str, root: str, key: str) -> list[dict]:
        """All nodes of a nested connection; never truncates."""
        nodes = list(connection["nodes"])
        info = connection["pageInfo"]
        cursor = None
        while info["hasNextPage"]:
            cursor = _next_cursor(info, cursor)
            parent = self._graphql(query, {"id": node_id, "after": cursor}).get(root)
            if not parent:
                raise ChannelError("Shopify nie zwrócił wszystkich pozycji zamówienia. Spróbuj ponownie.")
            nodes.extend(parent[key]["nodes"])
            info = parent[key]["pageInfo"]
        return nodes

    # ── Public API ─────────────────────────────────────────────────────────

    def verify(self) -> ChannelIdentity:
        data = self._graphql(VERIFY_QUERY)
        scopes = {
            scope.get("handle")
            for scope in (data.get("currentAppInstallation") or {}).get("accessScopes") or []
        }
        # A write_ scope includes reading.
        scopes |= {"read_" + scope[6:] for scope in scopes if scope and scope.startswith("write_")}
        missing = [scope for scope in REQUIRED_SCOPES if scope not in scopes]
        if missing:
            raise ChannelAuthError(f"Aplikacji Shopify brakuje uprawnień: {', '.join(missing)}.")
        shop = data["shop"]
        try:
            domain = normalize_shop_domain(shop["myshopifyDomain"])
        except ChannelInputError:
            raise ChannelError("Shopify zwrócił niepoprawny adres sklepu.") from None
        return ChannelIdentity(
            external_id=domain,
            name=shop.get("name") or domain,
            currency=shop.get("currencyCode") or "PLN",
            has_read_all_orders="read_all_orders" in scopes,
        )

    def fetch_orders(self, updated_from: datetime) -> ChannelOrdersBatch:
        query = f"updated_at:>='{iso_utc(updated_from)}'"
        orders: dict[str, dict] = {}
        try:
            self._collect_orders(orders, ORDERS_QUERY, query, ORDERS_PAGE_SIZE)
        except _CostExceeded:
            orders.clear()
            self._collect_orders(orders, ORDERS_QUERY_SMALL, query, ORDERS_PAGE_SIZE)
        batch = ChannelOrdersBatch()
        for order in orders.values():
            if not order.get("test"):
                self._add_order(batch, order)
        return batch

    def _collect_orders(self, orders: dict, graphql_query: str, search: str, page_size: int) -> None:
        for data in self._pages(graphql_query, {"query": search}, page_size):
            for order in data["orders"]["nodes"]:
                orders[order["id"]] = order

    def _add_order(self, batch: ChannelOrdersBatch, order: dict) -> None:
        order_id = str(order["legacyResourceId"])
        currency = order.get("currencyCode") or "PLN"
        tax_included = bool(order.get("taxesIncluded"))
        created = parse_datetime(order.get("createdAt"))
        status = order_status(order)
        items = self._complete(order["lineItems"], ORDER_LINES_QUERY, order["id"], "order", "lineItems")
        shipping = self._complete(
            order["shippingLines"], ORDER_SHIPPING_QUERY, order["id"], "order", "shippingLines",
        )
        delivery = sum((_amount(line.get("discountedPriceSet")) for line in shipping), Decimal("0"))
        if not tax_included:
            delivery += sum(
                (_amount(tax.get("priceSet")) for line in shipping for tax in line.get("taxLines") or []),
                Decimal("0"),
            )

        refunds = []
        refunded_units: dict[str, int] = {}
        for refund in order.get("refunds") or []:
            refund_lines = self._complete(
                refund["refundLineItems"], REFUND_LINES_QUERY, refund["id"], "node", "refundLineItems",
            )
            refund_shipping = self._complete(
                refund["refundShippingLines"], REFUND_SHIPPING_QUERY, refund["id"], "node",
                "refundShippingLines",
            )
            refunds.append((refund, refund_lines, refund_shipping))
            for line in refund_lines:
                key = line["lineItem"]["id"]
                refunded_units[key] = refunded_units.get(key, 0) + int(line.get("quantity") or 0)

        lines: list[ChannelOrderLine] = []
        by_gid: dict[str, ChannelOrderLine] = {}
        for item in items:
            gid = item["id"]
            ordered = int(item.get("quantity") or 0)
            # Units removed by an order edit without a refund were never sold.
            quantity = min(int(item.get("currentQuantity") or 0) + refunded_units.get(gid, 0), ordered)
            line_state = status
            if status == STATUS_CANCELLED or quantity <= 0:
                line_state, quantity = STATUS_CANCELLED, ordered
            unit_price = _amount(item.get("discountedUnitPriceAfterAllDiscountsSet"))
            taxes = item.get("taxLines") or []
            if not tax_included and ordered > 0:
                tax_total = sum((_amount(tax.get("priceSet")) for tax in taxes), Decimal("0"))
                unit_price = money(unit_price + tax_total / ordered)
            vat_rate = None
            if taxes:
                vat_rate = sum((decimal_value(tax.get("ratePercentage")) for tax in taxes), Decimal("0"))
                vat_rate = vat_rate.quantize(CENT) if 0 <= vat_rate <= 100 else None
            line_id = scoped_id(_PREFIX, self.account_id, _gid_number(gid))
            variant = item.get("variant") or {}
            line = ChannelOrderLine(
                line_item_id=line_id,
                order_id=order_id,
                offer_id=str(variant.get("legacyResourceId") or f"li-{_gid_number(gid)}"),
                sku=item.get("sku") or None,
                buyer_login=None,
                quantity=quantity,
                unit_price=unit_price,
                vat_rate=vat_rate,
                delivery_amount=delivery,
                currency=currency,
                status=line_state,
                bought_at=created,
            )
            lines.append(line)
            by_gid[gid] = line
        batch.orders.extend(lines)
        self._add_fees(batch, order, lines, order_id, created, status)
        if status != STATUS_CANCELLED:
            self._add_refunds(batch, refunds, lines, by_gid, order_id, currency, tax_included, created)

    def _add_fees(self, batch, order, lines, order_id, created, status) -> None:
        # Removed lines carry no share of the fee unless the whole order was cancelled.
        weights = [
            line.unit_price * line.quantity
            if line.status != STATUS_CANCELLED or status == STATUS_CANCELLED else Decimal("0")
            for line in lines
        ]
        for transaction in order.get("transactions") or []:
            if transaction.get("status") != "SUCCESS" or transaction.get("test"):
                continue
            for fee in transaction.get("fees") or []:
                amount = money((fee.get("amount") or {}).get("amount"))
                tax = money((fee.get("taxAmount") or {}).get("amount"))
                gross = amount + tax
                percentage = money(tax / amount * 100) if amount else Decimal("0.00")
                if not 0 <= percentage <= 100:
                    percentage = None
                fee_currency = (fee.get("amount") or {}).get("currencyCode") or order.get("currencyCode") or "PLN"
                targets = [(line.line_item_id, line.offer_id) for line in lines] or [("order", None)]
                shares = split_by_weight(gross, weights) if lines else [gross]
                for (line_id, offer_id), share in zip(targets, shares):
                    batch.billing.append(ChannelBillingEntry(
                        entry_id=scoped_id(
                            _PREFIX, self.account_id, "f", _gid_number(transaction["id"]),
                            _gid_number(fee["id"]), line_id.split(":", 1)[-1],
                        ),
                        order_id=order_id,
                        offer_id=offer_id,
                        type=SHOPIFY_PAYMENTS_FEE,
                        amount=-share,
                        currency=fee_currency,
                        tax_percentage=percentage,
                        occurred_at=created,
                    ))

    def _add_refunds(self, batch, refunds, lines, by_gid, order_id, currency, tax_included, created) -> None:
        """Quantity lines for returned goods, corrected by the money actually refunded.

        Money beyond goods and shipping is goodwill. Money withheld from them (a
        restocking or return fee) becomes negative AMOUNT lines: the units are still
        returned, but revenue drops only by what was paid back. A total of zero
        (unpaid items removed) keeps the quantity lines alone.
        """
        remaining = {
            line.line_item_id: line.unit_price * line.quantity if line.status != STATUS_CANCELLED else Decimal("0")
            for line in lines
        }
        for refund, refund_lines, refund_shipping in sorted(refunds, key=lambda r: r[0].get("createdAt") or ""):
            total = _amount(refund.get("totalRefundedSet"))
            delivery = sum(
                (_amount(line.get("subtotalAmountSet"))
                 + (Decimal("0") if tax_included else _amount(line.get("taxAmountSet")))
                 for line in refund_shipping),
                Decimal("0"),
            )
            goods = Decimal("0")
            entries: list[ChannelRefundLine] = []
            returned: list[tuple[str, Decimal]] = []  # line id and value of each quantity entry
            for item in refund_lines:
                line = by_gid.get(item["lineItem"]["id"])
                quantity = int(item.get("quantity") or 0)
                value = _amount(item.get("subtotalSet"))
                if not tax_included:
                    value += _amount(item.get("totalTaxSet"))
                goods += value
                if line is None or quantity <= 0:
                    continue
                entries.append(ChannelRefundLine(line.line_item_id, "QUANTITY", quantity, None, currency))
                returned.append((line.line_item_id, line.unit_price * quantity))
                remaining[line.line_item_id] = max(
                    remaining[line.line_item_id] - line.unit_price * quantity, Decimal("0"),
                )
            extra = total - goods - delivery
            if extra > CENT:
                extra = min(extra, sum(remaining.values(), Decimal("0")))
                ids = list(remaining)
                for line_id, share in zip(ids, split_by_weight(extra, [remaining[i] for i in ids])):
                    if share > 0:
                        entries.append(ChannelRefundLine(line_id, "AMOUNT", None, share, currency))
                        remaining[line_id] = max(remaining[line_id] - share, Decimal("0"))
            shortfall = goods + delivery - total
            if total > 0 and shortfall > CENT and returned:
                shares = split_by_weight(min(shortfall, goods), [value for _, value in returned])
                for (line_id, _), share in zip(returned, shares):
                    if share > 0:
                        entries.append(ChannelRefundLine(line_id, "AMOUNT", None, -share, currency))
                        remaining[line_id] += share  # withheld money can still be refunded later
            if not total and not entries:
                continue
            batch.refunds.append(ChannelRefund(
                refund_id=scoped_id(_PREFIX, self.account_id, "r", refund["legacyResourceId"]),
                order_id=order_id,
                status="SUCCESS",
                created_at=parse_datetime(refund.get("createdAt")) or created,
                total_amount=total,
                delivery_amount=delivery,
                currency=currency,
                reason=None,
                lines=tuple(entries),
            ))

    def fetch_offers(self) -> list[ChannelOffer]:
        offers: dict[str, ChannelOffer] = {}
        for data in self._pages(VARIANTS_QUERY, {}, OFFERS_PAGE_SIZE):
            currency = (data.get("shop") or {}).get("currencyCode") or "PLN"
            for variant in data["productVariants"]["nodes"]:
                offer_id = str(variant["legacyResourceId"])
                product = variant.get("product") or {}
                active = product.get("status") == "ACTIVE"
                name = product.get("title") or variant.get("displayName")
                title = variant.get("title")
                if title and title != "Default Title":
                    name = f"{name} – {title}"
                stock = variant.get("inventoryQuantity")
                price = variant.get("price")
                offers[offer_id] = ChannelOffer(
                    offer_id=offer_id,
                    sku=variant.get("sku") or None,
                    name=name,
                    price=money(price) if active and price is not None else None,
                    vat_rate=None,
                    stock_available=max(int(stock), 0) if active and stock is not None else None,
                    currency=currency,
                    ean=variant.get("barcode") or None,
                    active=active,
                )
        return list(offers.values())


class _CostExceeded(ChannelError):
    pass


def _next_cursor(info: dict, previous: str | None) -> str:
    cursor = info.get("endCursor")
    if not cursor or cursor == previous:
        raise ChannelError("Shopify zwrócił niepoprawne stronicowanie.")
    return cursor


def _throttle_delay(payload: dict) -> float:
    cost = (payload.get("extensions") or {}).get("cost") or {}
    status = cost.get("throttleStatus") or {}
    try:
        missing = float(cost["requestedQueryCost"]) - float(status["currentlyAvailable"])
        return min(max(math.ceil(missing / float(status["restoreRate"])), 1), 60)
    except (KeyError, ValueError, ZeroDivisionError, TypeError):
        return 2.0
