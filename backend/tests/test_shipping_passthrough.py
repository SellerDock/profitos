"""Buyer-paid and Smart shipping fees use isolated synthetic finance data."""
from datetime import datetime
from decimal import Decimal

import pytest

from app.services.dashboard_engine import DashboardEngine, PnLSummary, get_custom_period
from tests.finance_fixtures import add_billing, add_order, add_payment_refund, finance_scope


PERIOD = get_custom_period("2026-04-12", "2026-04-12")


def summary(scope, account):
    return DashboardEngine(scope).summary(PERIOD, account_id=account.id)


@pytest.mark.parametrize("code", ["HB4", "HLB", "ORB"])
@pytest.mark.parametrize(
    "flags",
    [{}, {"shipping_is_smart": False}, {"shipping_order_is_smart": False}],
    ids=["delivery-fallback", "fee-flag", "order-flag"],
)
def test_smart_shipping_excludes_buyer_paid(finance_scope, code, flags):
    """A 7.25 fee on a buyer-paid order belongs entirely to passthrough, not Smart."""
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("100.00"), delivery_amount=Decimal("10.49"))
    add_billing(scope, account, order, type=code, amount=Decimal("-7.25"), **flags)

    result = summary(scope, account)
    assert Decimal(result.shipping_passthrough_cost) == Decimal("7.25")
    assert Decimal(result.smart_shipping_cost) == Decimal("0")


@pytest.mark.parametrize("code", ["HB4", "HLB", "ORB"])
@pytest.mark.parametrize(
    "delivery,flags",
    [
        ("0", {}),
        ("10.49", {"shipping_is_smart": True}),
        ("10.49", {"shipping_order_is_smart": True}),
    ],
    ids=["delivery-fallback", "fee-flag", "order-flag"],
)
def test_smart_shipping_includes_smart_orders(finance_scope, code, delivery, flags):
    """A 6.40 fee on a Smart order belongs entirely to Smart, not passthrough."""
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("100.00"), delivery_amount=Decimal(delivery))
    add_billing(scope, account, order, type=code, amount=Decimal("-6.40"), **flags)

    result = summary(scope, account)
    assert Decimal(result.smart_shipping_cost) == Decimal("6.40")
    assert Decimal(result.shipping_passthrough_cost) == Decimal("0")


def test_shipping_total_for_pln_orders_on_day(finance_scope):
    """The day's PLN fees total 2.10 + 3.20 + 4.30; EUR and another day are excluded."""
    scope, account = finance_scope
    paid = add_order(scope, account, price=Decimal("100"), delivery_amount=Decimal("10"))
    smart = add_order(scope, account, price=Decimal("100"))
    add_billing(scope, account, paid, type="HB4", amount=Decimal("-2.10"))
    add_billing(scope, account, paid, type="HLB", amount=Decimal("-3.20"))
    add_billing(scope, account, smart, type="ORB", amount=Decimal("-4.30"))
    eur = add_order(scope, account, price=Decimal("100"), currency="EUR")
    add_billing(scope, account, eur, type="HB4", amount=Decimal("-50"), currency="EUR")
    other_day = add_order(scope, account, price=Decimal("100"), bought_at=datetime(2026, 4, 13, 10))
    add_billing(scope, account, other_day, type="HLB", amount=Decimal("-60"))

    result = summary(scope, account)
    assert Decimal(result.shipping_passthrough_cost) == Decimal("2.10") + Decimal("3.20")
    assert Decimal(result.smart_shipping_cost) == Decimal("4.30")
    assert Decimal(result.smart_shipping_cost) + Decimal(result.shipping_passthrough_cost) == (
        Decimal("2.10") + Decimal("3.20") + Decimal("4.30")
    )


def test_passthrough_excluded_from_profit(finance_scope):
    """Adding a 7.25 passthrough fee leaves revenue and profit's Allegro costs unchanged."""
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("100.00"), delivery_amount=Decimal("10.49"))
    before = summary(scope, account)
    add_billing(scope, account, order, type="HB4", amount=Decimal("-7.25"))
    after = summary(scope, account)

    assert Decimal(before.shipping_passthrough_cost) == Decimal("0")
    assert Decimal(after.shipping_passthrough_cost) == Decimal("7.25")
    assert after.revenue_net == before.revenue_net
    assert after.total_allegro == before.total_allegro
    assert after.total_allegro_net == before.total_allegro_net
    # Profit is calculated client-side; the backend supplies no profit value.
    assert before.profit_net is None and after.profit_net is None


def test_pnl_summary_passthrough_field():
    """PnLSummary retains the informational passthrough field and an independent profit field."""
    result = PnLSummary(period_label="test", date_from="", date_to="",
                        shipping_passthrough_cost="100.00", profit_net="287.00")
    assert Decimal(result.shipping_passthrough_cost) == Decimal("100.00")
    assert Decimal(result.profit_net) == Decimal("287.00")

@pytest.mark.parametrize("paid,cost,expected", [("15.99", "12.50", "3.49"), ("9.99", "14.00", "-4.01")])
def test_delivery_result_changes_account_profit_components(finance_scope, paid, cost, expected):
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("100"), delivery_amount=Decimal(paid))
    before = summary(scope, account)
    add_billing(scope, account, order, type="HB4", amount=-Decimal(cost), shipping_is_smart=False)
    after = summary(scope, account)
    assert Decimal(after.delivery_result) == Decimal(expected)
    assert Decimal(after.delivery_buyer_paid) == Decimal(paid)
    assert Decimal(after.delivery_carrier_cost) == Decimal(cost)
    assert after.total_allegro == before.total_allegro
    assert Decimal(after.delivery_result_net) == (Decimal(paid) / Decimal("1.23") - Decimal(cost) / Decimal("1.23")).quantize(Decimal("0.01"))


def test_delivery_result_counts_order_once_and_uses_billing_tax(finance_scope):
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("100"), delivery_amount=Decimal("15.99"))
    row = add_billing(scope, account, order, type="HB1", amount=Decimal("-10.00"))
    row.tax_percentage = Decimal("0")
    add_billing(scope, account, order, type="HB8", amount=Decimal("-2.46"))
    add_order(scope, account, price=Decimal("50"), delivery_amount=Decimal("30"))
    scope.db.flush()
    result = summary(scope, account)
    assert result.delivery_buyer_paid == "15.99"
    assert result.delivery_carrier_cost == "12.46"
    assert result.delivery_carrier_cost_net == "12.00"
    assert result.delivery_result == "3.53"
    assert result.delivery_result_net == "1.00"
    assert result.total_allegro == "0.00"


def test_delivery_result_excludes_smart_and_unlinked_fees(finance_scope):
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("100"), delivery_amount=Decimal("10"))
    add_billing(scope, account, order, type="HB4", amount=Decimal("-5"), shipping_is_smart=True)
    add_billing(scope, account, None, type="HB4", amount=Decimal("-2"), shipping_is_smart=False)
    result = summary(scope, account)
    assert result.delivery_result == "0.00"
    assert result.delivery_buyer_paid == "0.00"
    assert result.shipping_passthrough_cost == "2.00"
    assert result.smart_shipping_cost == "5.00"


def test_delivery_result_subtracts_refunded_delivery(finance_scope):
    """Buyer paid 15.99, got 10.95 of delivery back; carrier fee 12.50 stays."""
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("100"), delivery_amount=Decimal("15.99"))
    add_billing(scope, account, order, type="HB4", amount=Decimal("-12.50"), shipping_is_smart=False)
    refund = add_payment_refund(scope, account, order, amount=Decimal("10.95"))
    refund.delivery_amount = Decimal("10.95")
    failed = add_payment_refund(scope, account, order, amount=Decimal("5.00"), status="CANCELED")
    failed.delivery_amount = Decimal("5.00")
    scope.db.flush()
    result = summary(scope, account)
    assert result.delivery_buyer_paid == "5.04"
    assert result.delivery_carrier_cost == "12.50"
    assert result.delivery_result == "-7.46"


def test_delivery_result_ignores_buyer_payment_of_cancelled_order(finance_scope):
    """A cancelled order is not a sale: like the other order-attributed fees, it is left out entirely."""
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("100"), delivery_amount=Decimal("15.99"), status="CANCELLED")
    add_billing(scope, account, order, type="HB4", amount=Decimal("-12.50"), shipping_is_smart=False)
    result = summary(scope, account)
    assert result.delivery_buyer_paid == "0.00"
    assert result.delivery_carrier_cost == "0.00"
    assert result.delivery_result == "0.00"


def test_delivery_result_keeps_sign_of_carrier_fee_credit(finance_scope):
    """A fee refunded in full plus an extra credit lowers the cost below zero instead of flipping it."""
    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal("100"), delivery_amount=Decimal("10"))
    add_billing(scope, account, order, type="HB4", amount=Decimal("-8.00"), shipping_is_smart=False)
    add_billing(scope, account, order, type="HB4", amount=Decimal("9.00"), shipping_is_smart=False)
    result = summary(scope, account)
    assert result.delivery_carrier_cost == "-1.00"
    assert result.delivery_result == "11.00"
