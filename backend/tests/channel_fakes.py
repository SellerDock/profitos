"""In-memory Empik (Mirakl) and Shopify servers for tests; no network."""
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import text

from app.models.tenant import Tenant

EMPIK_KEY = "empik-secret-key-123"
SHOPIFY_TOKEN = "shpat_secret_token_456"
SHOPIFY_SECRET = "shpss_client_secret_789"


def stamp(days_ago: int = 2) -> str:
    moment = datetime.now(UTC) - timedelta(days=days_ago)
    return moment.replace(hour=10, minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Empik ──────────────────────────────────────────────────────────────────

def empik_line(line_id, *, sku, offer_id, quantity, price, commission, state="RECEIVED", **extra):
    return {
        "order_line_id": line_id, "offer_id": offer_id, "offer_sku": sku, "quantity": quantity,
        "price": price, "order_line_state": state, "total_commission": commission,
        "commission_rate_vat": 23, "taxes": [{"amount": 0, "rate": 23}], **extra,
    }


def empik_order(order_id, lines, *, state="RECEIVED", **extra):
    return {
        "order_id": order_id, "created_date": stamp(), "currency_iso_code": "PLN",
        "order_state": state, "order_tax_mode": "TAX_INCLUDED", "shipping_price": 0,
        "order_lines": lines, **extra,
    }


class FakeEmpik:
    def __init__(self, orders=None, offers=None, shop_id=2001, currency="PLN", page_size=None):
        self.orders = orders or []
        self.offers = offers or []
        self.shop_id = shop_id
        self.currency = currency
        self.page_size = page_size
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("authorization") != EMPIK_KEY:
            return httpx.Response(401, json={"message": "Unauthorized"})
        path = request.url.path
        if path == "/api/account":
            return httpx.Response(200, json={
                "shop_id": self.shop_id, "shop_name": "Sklep Empik", "currency_iso_code": self.currency,
            })
        key = path.rsplit("/", 1)[-1]
        rows = {"orders": self.orders, "offers": self.offers}[key]
        offset = int(request.url.params["offset"])
        size = self.page_size or int(request.url.params["max"])
        return httpx.Response(200, json={key: rows[offset:offset + size], "total_count": len(rows)})


# ── Shopify ────────────────────────────────────────────────────────────────

def bag(amount):
    return {"shopMoney": {"amount": str(amount), "currencyCode": "PLN"}}


def connection(nodes, cursor=None):
    return {"pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}, "nodes": nodes}


def shopify_line(number, *, sku, variant, quantity, price, current=None, taxes=()):
    return {
        "id": f"gid://shopify/LineItem/{number}", "name": sku, "sku": sku, "quantity": quantity,
        "currentQuantity": quantity if current is None else current,
        "discountedUnitPriceAfterAllDiscountsSet": bag(price),
        "taxLines": [{"ratePercentage": rate, "priceSet": bag(amount)} for rate, amount in taxes],
        "variant": {"legacyResourceId": str(variant)} if variant else None,
    }


def shopify_refund(number, *, total, lines=(), shipping=(), created=None):
    return {
        "id": f"gid://shopify/Refund/{number}", "legacyResourceId": str(number),
        "createdAt": created or stamp(1), "totalRefundedSet": bag(total),
        "refundLineItems": connection([
            {"quantity": quantity, "lineItem": {"id": f"gid://shopify/LineItem/{line}"},
             "subtotalSet": bag(subtotal), "totalTaxSet": bag(tax)}
            for line, quantity, subtotal, tax in lines
        ]),
        "refundShippingLines": connection([
            {"subtotalAmountSet": bag(subtotal), "taxAmountSet": bag(tax)} for subtotal, tax in shipping
        ]),
    }


def shopify_fee(number, amount, tax="0.00", status="SUCCESS", test=False):
    return {
        "id": f"gid://shopify/OrderTransaction/{number}", "kind": "SALE", "status": status, "test": test,
        "fees": [{
            "id": f"gid://shopify/TransactionFee/{number}", "type": "processing_fee",
            "amount": {"amount": amount, "currencyCode": "PLN"},
            "taxAmount": {"amount": tax, "currencyCode": "PLN"},
        }],
    }


def shopify_order(number, lines, *, financial="PAID", fulfillment="UNFULFILLED", taxes_included=True,
                  shipping=(), transactions=(), refunds=(), cancelled=None, test=False):
    return {
        "id": f"gid://shopify/Order/{number}", "legacyResourceId": str(number), "name": f"#{number}",
        "createdAt": stamp(), "processedAt": stamp(), "cancelledAt": cancelled, "test": test,
        "edited": False, "taxesIncluded": taxes_included, "currencyCode": "PLN",
        "displayFinancialStatus": financial, "displayFulfillmentStatus": fulfillment,
        "shippingLines": connection([
            {"discountedPriceSet": bag(price), "taxLines": [{"priceSet": bag(tax)}]} for price, tax in shipping
        ]),
        "lineItems": connection(lines), "transactions": list(transactions), "refunds": list(refunds),
    }


def shopify_variant(number, *, sku, title="Produkt", variant="Default Title", price="10.00",
                    stock=5, status="ACTIVE", barcode=None):
    return {
        "legacyResourceId": str(number), "sku": sku, "barcode": barcode, "displayName": title,
        "title": variant, "price": price, "inventoryQuantity": stock,
        "product": {"title": title, "status": status},
    }


class FakeShopify:
    def __init__(self, orders=None, variants=None, domain="test-shop.myshopify.com",
                 scopes=("read_orders", "read_all_orders", "read_products"), currency="PLN"):
        self.orders = orders or []
        self.variants = variants or []
        self.domain = domain
        self.scopes = scopes
        self.currency = currency
        self.tokens_issued = 0
        self.valid_tokens = {SHOPIFY_TOKEN}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.url.host == self.domain
        if request.url.path == "/admin/oauth/access_token":
            if SHOPIFY_SECRET not in request.content.decode():
                return httpx.Response(400, json={"error": "invalid_client"})
            self.tokens_issued += 1
            token = f"shpca_issued_{self.tokens_issued}"
            self.valid_tokens.add(token)
            return httpx.Response(200, json={"access_token": token, "expires_in": 86399, "scope": ""})
        if request.headers.get("x-shopify-access-token") not in self.valid_tokens:
            return httpx.Response(401, json={"errors": "Invalid API key or access token"})
        body = json.loads(request.content)
        return httpx.Response(200, json={"data": self.data(body["query"], body["variables"])})

    def data(self, query, variables):
        if query.startswith("query Verify"):
            return {
                "shop": {"name": "Sklep Shopify", "myshopifyDomain": self.domain, "currencyCode": self.currency},
                "currentAppInstallation": {"accessScopes": [{"handle": scope} for scope in self.scopes]},
            }
        if query.startswith("query Orders"):
            return {"orders": connection(self.orders)}
        if query.startswith("query Variants"):
            return {"shop": {"currencyCode": self.currency}, "productVariants": connection(self.variants)}
        raise AssertionError(query[:40])


# ── Database ───────────────────────────────────────────────────────────────

def make_tenant(db) -> int:
    suffix = uuid4().hex[:10]
    tenant = Tenant(name=f"Channel {suffix}", slug=f"channel-{suffix}", is_active=True)
    db.add(tenant)
    db.commit()
    return tenant.id


def drop_tenant(db, tenant_id: int) -> None:
    db.rollback()
    for table in ("sync_stage_status", "sync_log", "stock_levels", "sku_aliases", "accounts", "sku_masters",
                  "users", "tenants"):
        column = "id" if table == "tenants" else "tenant_id"
        db.execute(text(f"DELETE FROM {table} WHERE {column} = :t"), {"t": tenant_id})
    db.commit()
