from datetime import datetime
from decimal import Decimal

import httpx
import pytest

from app.core.config import Settings
from app.services.channels.base import ChannelAuthError, ChannelError, scoped_id
from app.services.channels.empik import EmpikClient, line_status
from tests.channel_fakes import EMPIK_KEY, FakeEmpik, empik_line, empik_order

D = Decimal


def make_client(fake, account_id=7, sleeps=None):
    return EmpikClient(
        EMPIK_KEY, account_id, transport=httpx.MockTransport(fake),
        sleep=(sleeps if sleeps is not None else []).append,
    )


def batch_for(*orders, **kwargs):
    return make_client(FakeEmpik(list(orders)), **kwargs).fetch_orders(datetime(2026, 1, 1))


def test_auth_header_has_no_bearer_and_orders_are_paged():
    orders = [
        empik_order(f"O{i}", [empik_line(f"O{i}-1", sku="A", offer_id=1, quantity=1, price=10, commission=1)])
        for i in range(5)
    ]
    fake = FakeEmpik(orders, page_size=2)
    batch = make_client(fake).fetch_orders(datetime(2026, 1, 2, 3, 4, 5))
    assert [line.order_id for line in batch.orders] == ["O0", "O1", "O2", "O3", "O4"]
    assert [request.url.params["offset"] for request in fake.requests] == ["0", "2", "4"]
    first = fake.requests[0]
    assert first.headers["authorization"] == EMPIK_KEY
    assert first.url.params["start_update_date"] == "2026-01-02T03:04:05Z"
    assert first.url.host == "marketplace.empik.com"


def test_line_normalisation_and_account_prefixed_ids():
    batch = batch_for(empik_order("O1", [empik_line(
        "O1-1", sku="SKU-A", offer_id=55, quantity=3, price=100.00, commission=12.30,
    )], shipping_price=9.99))
    line = batch.orders[0]
    assert (line.line_item_id, line.order_id, line.offer_id, line.sku) == ("em7:O1-1", "O1", "55", "SKU-A")
    assert (line.quantity, line.unit_price, line.vat_rate) == (3, D("33.33"), D("23.00"))
    assert (line.delivery_amount, line.status, line.buyer_login) == (D("9.99"), "READY_FOR_PROCESSING", None)
    assert line.bought_at.tzinfo is None
    fee = batch.billing[0]
    assert (fee.entry_id, fee.type, fee.amount, fee.tax_percentage) == (
        "em7:c:O1-1", "EMPIK_COMMISSION", D("-12.30"), D("23.00"),
    )


def test_tax_excluded_amounts_include_tax():
    line = empik_line("O1-1", sku="A", offer_id=1, quantity=2, price=200, commission=None,
                      taxes=[{"amount": 46, "rate": 23}], shipping_price=10,
                      shipping_taxes=[{"amount": 2.30, "rate": 23}],
                      commission_fee=20, commission_vat=4.6,
                      refunds=[{"id": "R1", "state": "REFUNDED", "amount": 100, "quantity": 1,
                                "shipping_amount": 10, "taxes": [{"amount": 23}],
                                "shipping_taxes": [{"amount": 2.30}]}])
    batch = batch_for(empik_order("O1", [line], order_tax_mode="TAX_EXCLUDED", shipping_price=10))
    assert batch.orders[0].unit_price == D("123.00")
    assert batch.orders[0].delivery_amount == D("12.30")
    assert batch.billing[0].amount == D("-24.60")
    refund = batch.refunds[0]
    assert (refund.total_amount, refund.delivery_amount) == (D("135.30"), D("12.30"))
    assert (refund.lines[0].refund_type, refund.lines[0].quantity) == ("QUANTITY", 1)


@pytest.mark.parametrize("line_state,order_state,expected", [
    ("SHIPPING", "SHIPPING", "READY_FOR_PROCESSING"),
    ("REFUNDED", "CLOSED", "READY_FOR_PROCESSING"),
    ("WAITING_REFUND_PAYMENT", None, "READY_FOR_PROCESSING"),
    (None, "TO_COLLECT", "READY_FOR_PROCESSING"),
    ("CANCELED", "SHIPPING", "CANCELLED"),
    ("REFUSED", "SHIPPING", "CANCELLED"),
    ("SHIPPING", "CANCELED", "CANCELLED"),
    ("WAITING_ACCEPTANCE", "WAITING_ACCEPTANCE", "FILLED_IN"),
    ("SOMETHING_NEW", None, "FILLED_IN"),
])
def test_line_status(line_state, order_state, expected):
    assert line_status(line_state, order_state) == expected


def test_cancelled_line_has_zero_commission_and_no_refunds():
    line = empik_line("O1-1", sku="A", offer_id=1, quantity=1, price=50, commission=5, state="CANCELED",
                      cancelations=[{"id": "C1", "amount": 50, "quantity": 1, "commission_total_amount": 5}])
    batch = batch_for(empik_order("O1", [line]))
    assert [entry.amount for entry in batch.billing] == [D("0.00")]
    assert batch.refunds == []


def test_partial_cancelation_and_refund_never_exceed_line_quantity():
    line = empik_line(
        "O1-1", sku="A", offer_id=1, quantity=2, price=100, commission=10,
        cancelations=[{"id": "1", "amount": 50, "quantity": 1, "commission_total_amount": 5}],
        refunds=[
            {"id": "1", "state": "REFUNDED", "amount": 100, "quantity": 2, "commission_amount": 8,
             "commission_tax_amount": 2},
            {"id": "2", "state": "WAITING_REFUND", "amount": 7.5, "quantity": 0},
        ],
    )
    batch = batch_for(empik_order("O1", [line]))
    assert [refund.refund_id for refund in batch.refunds] == ["em7:x:1", "em7:r:1", "em7:r:2"]
    assert [refund.status for refund in batch.refunds] == ["SUCCESS", "SUCCESS", "IN_PROGRESS"]
    assert [refund.lines[0].quantity for refund in batch.refunds[:2]] == [1, 1]
    assert (batch.refunds[2].lines[0].refund_type, batch.refunds[2].lines[0].value_amount) == ("AMOUNT", D("7.50"))
    assert [entry.amount for entry in batch.billing] == [D("-10.00"), D("5.00"), D("10.00")]
    assert len({entry.entry_id for entry in batch.billing}) == 3


def test_offers():
    offers = make_client(FakeEmpik(offers=[
        {"offer_id": 1, "shop_sku": "A", "product_title": "Kubek", "price": 19.9, "quantity": 4,
         "active": True, "currency_iso_code": "PLN",
         "product_references": [{"reference_type": "EAN", "reference": "590"}]},
        {"offer_id": 2, "shop_sku": "B", "product_title": "Stary", "price": 5, "quantity": 9, "active": False},
    ])).fetch_offers()
    assert (offers[0].offer_id, offers[0].price, offers[0].stock_available, offers[0].ean) == ("1", D("19.90"), 4, "590")
    assert (offers[1].active, offers[1].price, offers[1].stock_available) == (False, None, None)


def test_retry_honours_retry_after_with_cap_then_gives_up():
    responses = [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(503, headers={"Retry-After": "900"}),
                 httpx.Response(200, json={"shop_id": 5})]
    sleeps = []
    assert make_client(lambda request: responses.pop(0), sleeps=sleeps).verify().external_id == "5"
    assert sleeps == [7.0, 60.0]

    sleeps = []
    with pytest.raises(ChannelError):
        make_client(lambda request: httpx.Response(502), sleeps=sleeps).verify()
    assert sleeps == [1.0, 2.0, 4.0, 8.0]


def test_transport_errors_are_retried_and_reported_without_the_key():
    def broken(request):
        raise httpx.ConnectError(f"failed {EMPIK_KEY}")

    sleeps = []
    with pytest.raises(ChannelError) as error:
        make_client(broken, sleeps=sleeps).verify()
    assert len(sleeps) == 4 and EMPIK_KEY not in str(error.value)


@pytest.mark.parametrize("status,kind", [(401, ChannelAuthError), (403, ChannelAuthError), (302, ChannelError),
                                         (500, ChannelError)])
def test_error_statuses(status, kind):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, headers={"Location": "https://evil.example/"})

    with pytest.raises(kind):
        make_client(handler).verify()
    assert len(calls) == 1  # no redirect following, no retry


@pytest.mark.parametrize("key", ["", "with space", "new\nline", "zażółć"])
def test_malformed_key_is_rejected_without_echo(key):
    with pytest.raises(ChannelAuthError) as error:
        EmpikClient(key)
    assert not key or key not in str(error.value)


def test_long_ids_are_hashed_and_stay_distinct():
    first, second = scoped_id("em", 1, "x" * 80 + "a"), scoped_id("em", 1, "x" * 80 + "b")
    assert len(first) == 64 and first != second and first.startswith("em1:xxx")
    assert scoped_id("em", 1, "a") != scoped_id("em", 2, "a")


@pytest.mark.parametrize("url", ["http://marketplace.empik.com", "ftp://x", "https://user@host", "marketplace"])
def test_base_url_must_be_https(url):
    with pytest.raises(ValueError):
        Settings(EMPIK_API_BASE_URL=url)


def test_local_base_url_is_allowed():
    assert Settings(EMPIK_API_BASE_URL="http://localhost:9999/").EMPIK_API_BASE_URL == "http://localhost:9999"
