import json
from datetime import datetime
from decimal import Decimal

import httpx
import pytest

from app.services.channels import shopify
from app.services.channels.base import ChannelAuthError, ChannelError
from app.services.channels.shopify import ShopifyClient, normalize_shop_domain, split_by_weight
from tests.channel_fakes import (
    SHOPIFY_SECRET,
    SHOPIFY_TOKEN,
    FakeShopify,
    bag,
    connection,
    shopify_fee,
    shopify_line,
    shopify_order,
    shopify_refund,
    shopify_variant,
)

D = Decimal


def make_client(fake, sleeps=None, **kwargs):
    kwargs.setdefault("access_token", None if "client_id" in kwargs else SHOPIFY_TOKEN)
    return ShopifyClient(
        "test-shop", 9, transport=httpx.MockTransport(fake),
        sleep=(sleeps if sleeps is not None else []).append, **kwargs,
    )


def batch_for(*orders):
    return make_client(FakeShopify(list(orders))).fetch_orders(datetime(2026, 1, 1))


@pytest.mark.parametrize("value", [
    "test-shop", "Test-Shop.myshopify.com", "https://test-shop.myshopify.com/admin",
    " http://test-shop.myshopify.com/ ",
])
def test_shop_domain_is_normalised(value):
    assert normalize_shop_domain(value) == "test-shop.myshopify.com"


@pytest.mark.parametrize("value", [
    "", "evil.com", "shop.myshopify.com.evil.com", "evil.com/shop.myshopify.com", "a@evil.com",
    "shop.myshopify.com:8080", "127.0.0.1", "shop.myshopify.com@evil.com", "-x.myshopify.com",
    "evil.com#.myshopify.com", "shop.myshopify.com?x=1",
])
def test_other_hosts_are_refused(value):
    with pytest.raises(ChannelError):
        normalize_shop_domain(value)


def test_queries_request_no_buyer_data():
    text = " ".join(getattr(shopify, name) for name in dir(shopify) if "_QUERY" in name).lower()
    for forbidden in ("customer", "address", "email", "phone", "note"):
        assert forbidden not in text


@pytest.mark.parametrize("financial,fulfillment,cancelled,expected", [
    ("PAID", "UNFULFILLED", None, "READY_FOR_PROCESSING"),
    ("REFUNDED", "UNFULFILLED", None, "READY_FOR_PROCESSING"),
    ("PAID", "FULFILLED", "2026-01-01T00:00:00Z", "CANCELLED"),
    ("VOIDED", "UNFULFILLED", None, "CANCELLED"),
    ("PENDING", "UNFULFILLED", None, "FILLED_IN"),
    ("PENDING", "FULFILLED", None, "READY_FOR_PROCESSING"),
    (None, "IN_PROGRESS", None, "READY_FOR_PROCESSING"),
])
def test_order_status(financial, fulfillment, cancelled, expected):
    order = shopify_order(1, [shopify_line(1, sku="A", variant=1, quantity=1, price="10.00")],
                          financial=financial, fulfillment=fulfillment, cancelled=cancelled)
    assert batch_for(order).orders[0].status == expected


def test_lines_tax_excluded_edits_and_shipping():
    order = shopify_order(5, [
        shopify_line(1, sku="A", variant=11, quantity=2, price="100.00", taxes=[(23, "46.00")]),
        # one unit removed by an order edit, never refunded
        shopify_line(2, sku="B", variant=None, quantity=3, current=2, price="10.00"),
        shopify_line(3, sku="C", variant=13, quantity=1, current=0, price="10.00"),
    ], taxes_included=False, shipping=[("10.00", "2.30")])
    first, second, removed = batch_for(order).orders
    assert (first.line_item_id, first.order_id, first.offer_id) == ("sh9:1", "5", "11")
    assert (first.quantity, first.unit_price, first.vat_rate, first.delivery_amount) == (2, D("123.00"), D("23.00"), D("12.30"))
    assert (second.offer_id, second.quantity, second.vat_rate) == ("li-2", 2, None)
    assert (removed.status, removed.quantity) == ("CANCELLED", 1)


def test_test_orders_are_skipped():
    order = shopify_order(1, [shopify_line(1, sku="A", variant=1, quantity=1, price="10.00")], test=True)
    assert batch_for(order).orders == []


def test_fees_split_exactly_and_ignore_failed_or_test_transactions():
    order = shopify_order(5, [shopify_line(i, sku="A", variant=i, quantity=1, price="10.00") for i in (1, 2, 3)],
                          transactions=[shopify_fee(1, "0.81", "0.19"), shopify_fee(2, "9.00", status="FAILURE"),
                                        shopify_fee(3, "9.00", test=True)])
    billing = batch_for(order).billing
    assert [entry.amount for entry in billing] == [D("-0.33"), D("-0.33"), D("-0.34")]
    assert {entry.tax_percentage for entry in billing} == {D("23.46")}
    assert [entry.offer_id for entry in billing] == ["1", "2", "3"]
    assert len({entry.entry_id for entry in billing}) == 3
    assert split_by_weight(D("1.00"), [D("1"), D("1"), D("1"), D("0")]) == [D("0.33"), D("0.33"), D("0.34"), D("0.00")]


def test_refund_quantity_shipping_and_goodwill():
    order = shopify_order(5, [
        shopify_line(1, sku="A", variant=1, quantity=2, price="100.00", current=1),
        shopify_line(2, sku="B", variant=2, quantity=1, price="50.00"),
    ], financial="PARTIALLY_REFUNDED", shipping=[("12.00", "0")], refunds=[
        # 100 goods + 12 shipping + 15 goodwill
        shopify_refund(70, total="127.00", lines=[(1, 1, "100.00", "18.70")], shipping=[("12.00", "2.24")]),
    ])
    batch = batch_for(order)
    assert [line.quantity for line in batch.orders] == [2, 1]
    refund = batch.refunds[0]
    assert (refund.refund_id, refund.status, refund.total_amount, refund.delivery_amount) == (
        "sh9:r:70", "SUCCESS", D("127.00"), D("12.00"),
    )
    assert [(line.line_item_id, line.refund_type, line.quantity, line.value_amount) for line in refund.lines] == [
        ("sh9:1", "QUANTITY", 1, None),
        ("sh9:1", "AMOUNT", None, D("10.00")),
        ("sh9:2", "AMOUNT", None, D("5.00")),
    ]


def test_tax_excluded_refund_adds_tax_and_zero_money_keeps_lines():
    order = shopify_order(5, [shopify_line(1, sku="A", variant=1, quantity=2, current=0, price="100.00",
                                           taxes=[(23, "46.00")])], taxes_included=False, refunds=[
        shopify_refund(1, total="135.30", lines=[(1, 1, "100.00", "23.00")], shipping=[("10.00", "2.30")]),
        shopify_refund(2, total="0.00", lines=[(1, 1, "100.00", "23.00")]),
    ])
    first, second = batch_for(order).refunds
    assert (first.delivery_amount, [line.refund_type for line in first.lines]) == (D("12.30"), ["QUANTITY"])
    assert (second.total_amount, second.lines[0].quantity) == (D("0.00"), 1)


def refund_rows(refund):
    return [(line.line_item_id, line.refund_type, line.quantity, line.value_amount) for line in refund.lines]


def test_withheld_fee_on_a_returned_unit_reduces_the_refunded_value():
    order = shopify_order(5, [shopify_line(1, sku="A", variant=1, quantity=2, price="100.00", current=1)],
                          refunds=[shopify_refund(1, total="90.00", lines=[(1, 1, "100.00", "18.70")])])
    batch = batch_for(order)
    assert batch.orders[0].quantity == 2
    assert batch.refunds[0].total_amount == D("90.00")
    assert refund_rows(batch.refunds[0]) == [
        ("sh9:1", "QUANTITY", 1, None), ("sh9:1", "AMOUNT", None, D("-10.00")),
    ]


def test_withheld_fee_is_split_over_the_returned_lines_to_the_cent():
    order = shopify_order(5, [
        shopify_line(i, sku="A", variant=i, quantity=1, price="10.00", current=0) for i in (1, 2, 3)
    ] + [shopify_line(4, sku="B", variant=4, quantity=1, price="99.00")],
        refunds=[shopify_refund(1, total="29.00", lines=[(i, 1, "10.00", "0") for i in (1, 2, 3)])])
    amounts = [line.value_amount for line in batch_for(order).refunds[0].lines if line.refund_type == "AMOUNT"]
    assert amounts == [D("-0.33"), D("-0.33"), D("-0.34")]

    two = shopify_order(5, [
        shopify_line(1, sku="A", variant=1, quantity=1, price="100.00", current=0),
        shopify_line(2, sku="B", variant=2, quantity=1, price="50.00", current=0),
    ], refunds=[shopify_refund(1, total="135.00", lines=[(1, 1, "100.00", "0"), (2, 1, "50.00", "0")])])
    assert refund_rows(batch_for(two).refunds[0])[2:] == [
        ("sh9:1", "AMOUNT", None, D("-10.00")), ("sh9:2", "AMOUNT", None, D("-5.00")),
    ]


@pytest.mark.parametrize("total,withheld", [("97.00", "-15.00"), ("5.00", "-100.00")])
def test_withheld_money_with_a_shipping_refund_is_capped_at_the_goods(total, withheld):
    order = shopify_order(5, [shopify_line(1, sku="A", variant=1, quantity=1, price="100.00", current=0)],
                          shipping=[("12.00", "0")],
                          refunds=[shopify_refund(1, total=total, lines=[(1, 1, "100.00", "0")],
                                                  shipping=[("12.00", "0")])])
    refund = batch_for(order).refunds[0]
    assert refund.delivery_amount == D("12.00")
    assert refund_rows(refund)[1] == ("sh9:1", "AMOUNT", None, D(withheld))


def test_withheld_fee_can_be_refunded_later_as_goodwill():
    order = shopify_order(5, [shopify_line(1, sku="A", variant=1, quantity=1, price="100.00", current=0)],
                          refunds=[
                              shopify_refund(1, total="90.00", lines=[(1, 1, "100.00", "0")],
                                             created="2026-01-01T00:00:00Z"),
                              shopify_refund(2, total="25.00", created="2026-01-02T00:00:00Z"),
                          ])
    first, second = batch_for(order).refunds
    assert refund_rows(first)[1] == ("sh9:1", "AMOUNT", None, D("-10.00"))
    # only the withheld 10.00 of goods money is still refundable
    assert refund_rows(second) == [("sh9:1", "AMOUNT", None, D("10.00"))]


def test_refunds_of_cancelled_orders_are_skipped():
    order = shopify_order(5, [shopify_line(1, sku="A", variant=1, quantity=1, current=0, price="10.00")],
                          cancelled="2026-01-01T00:00:00Z", financial="REFUNDED",
                          refunds=[shopify_refund(1, total="10.00", lines=[(1, 1, "10.00", "0")])],
                          transactions=[shopify_fee(1, "0.50")])
    batch = batch_for(order)
    assert batch.refunds == []
    assert (batch.orders[0].status, batch.orders[0].quantity) == ("CANCELLED", 1)
    assert [entry.amount for entry in batch.billing] == [D("-0.50")]  # the fee stays a cost


def test_nested_pages_are_fetched_completely():
    order = shopify_order(5, [shopify_line(1, sku="A", variant=1, quantity=1, price="10.00")],
                          refunds=[shopify_refund(1, total="0.00")], financial="REFUNDED")
    order["lineItems"]["pageInfo"] = {"hasNextPage": True, "endCursor": "L1"}
    order["refunds"][0]["refundLineItems"]["pageInfo"] = {"hasNextPage": True, "endCursor": "R1"}

    class Paged(FakeShopify):
        def data(self, query, variables):
            if query.startswith("query OrderLines"):
                assert variables == {"id": "gid://shopify/Order/5", "after": "L1"}
                return {"order": {"lineItems": connection(
                    [shopify_line(2, sku="B", variant=2, quantity=1, price="20.00")])}}
            if query.startswith("query RefundLines"):
                return {"node": {"refundLineItems": connection([
                    {"quantity": 1, "lineItem": {"id": "gid://shopify/LineItem/2"},
                     "subtotalSet": bag("20.00"), "totalTaxSet": bag("0")}])}}
            return super().data(query, variables)

    batch = make_client(Paged([order])).fetch_orders(datetime(2026, 1, 1))
    assert [line.sku for line in batch.orders] == ["A", "B"]
    assert batch.refunds[0].lines[0].line_item_id == "sh9:2"


def graphql_error(code, **extensions):
    return httpx.Response(200, json={"errors": [{"message": code, "extensions": {"code": code}}],
                                     "extensions": extensions})


def test_cost_limit_halves_the_page_and_keeps_the_cursor():
    seen = []

    def handler(request):
        variables = json.loads(request.content)["variables"]
        seen.append((variables["first"], variables["after"]))
        if variables["first"] > 6:
            return graphql_error("MAX_COST_EXCEEDED")
        page = connection([], None if variables["after"] else "C1")
        return httpx.Response(200, json={"data": {"orders": page}})

    make_client(handler).fetch_orders(datetime(2026, 1, 1))
    assert seen == [(25, None), (12, None), (6, None), (6, "C1")]


def test_smaller_nested_pages_when_one_order_is_too_expensive():
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body["variables"]["first"])
        if "lineItems(first:50)" in body["query"]:
            return graphql_error("MAX_COST_EXCEEDED")
        return httpx.Response(200, json={"data": {"orders": connection([])}})

    make_client(handler).fetch_orders(datetime(2026, 1, 1))
    assert seen == [25, 12, 6, 3, 1, 25]


def test_throttled_waits_for_the_missing_points():
    responses = [
        graphql_error("THROTTLED", cost={"requestedQueryCost": 500,
                                         "throttleStatus": {"currentlyAvailable": 100, "restoreRate": 50}}),
        httpx.Response(200, json={"data": {"orders": connection([])}}),
    ]
    sleeps = []
    make_client(lambda request: responses.pop(0), sleeps=sleeps).fetch_orders(datetime(2026, 1, 1))
    assert sleeps == [8]


def test_partial_graphql_errors_fail_the_import():
    with pytest.raises(ChannelError):
        make_client(lambda request: httpx.Response(200, json={
            "data": {"orders": connection([])}, "errors": [{"message": "x"}],
        })).fetch_orders(datetime(2026, 1, 1))


def test_client_credentials_token_is_fetched_saved_and_refreshed_after_401():
    fake, saved = FakeShopify(), []
    client = make_client(fake, client_id="cid", client_secret=SHOPIFY_SECRET,
                         on_token=lambda token, expires: saved.append(token))
    assert client.verify().external_id == "test-shop.myshopify.com"
    assert saved == ["shpca_issued_1"]
    form = fake.requests[0]
    assert form.headers["content-type"] == "application/x-www-form-urlencoded"
    assert b"grant_type=client_credentials" in form.content
    fake.valid_tokens.clear()
    client.verify()
    assert saved == ["shpca_issued_1", "shpca_issued_2"]


def test_wrong_client_secret():
    with pytest.raises(ChannelAuthError) as error:
        make_client(FakeShopify(), client_id="cid", client_secret="bad-secret").verify()
    assert "bad-secret" not in str(error.value)


def test_missing_scopes_are_named_and_write_implies_read():
    with pytest.raises(ChannelAuthError, match="read_products"):
        make_client(FakeShopify(scopes=("read_orders",))).verify()
    identity = make_client(FakeShopify(scopes=("write_orders", "read_products"))).verify()
    assert identity.has_read_all_orders is False


def test_offers():
    offers = make_client(FakeShopify(variants=[
        shopify_variant(1, sku="A", title="Kubek", variant="Czerwony", price="19.99", stock=-3, barcode="590"),
        shopify_variant(2, sku="B", title="Talerz", stock=4, status="DRAFT"),
    ])).fetch_offers()
    assert (offers[0].name, offers[0].price, offers[0].stock_available, offers[0].ean) == ("Kubek – Czerwony", D("19.99"), 0, "590")
    assert (offers[1].name, offers[1].active, offers[1].stock_available, offers[1].price) == ("Talerz", False, None, None)
