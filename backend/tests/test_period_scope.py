"""Narrowing the attribution SQL to the period must never change a result."""
from datetime import datetime
from decimal import Decimal

import pytest

from app.api.dashboard import _cache_period_end
from app.services import dashboard_engine
from app.services.dashboard_engine import DashboardEngine, get_custom_period
from tests.finance_fixtures import add_billing, add_order, finance_scope  # noqa: F401


def _results(scope, account, start, end):
    period = get_custom_period(start, end)
    engine = DashboardEngine(scope)
    return [
        (engine.summary(period, account_id=aid).to_dict(),
         [row.to_dict() for row in engine.products(period, aid)])
        for aid in (None, account.id)
    ]


@pytest.mark.parametrize("start,end", [
    ("2026-04-12", "2026-04-12"),  # purchase day, fees booked later
    ("2026-04-15", "2026-04-15"),  # booking day only
    ("2026-04-11", "2026-04-16"),
    ("2026-03-29", "2026-03-29"),  # DST change
])
def test_narrow_scope_matches_full_history(finance_scope, monkeypatch, start, end):  # noqa: F811
    scope, account = finance_scope
    first = add_order(scope, account, price=Decimal("100"))
    # 22:30 UTC is already the next Warsaw day in summer time.
    second = add_order(scope, account, price=Decimal("60"), bought_at=datetime(2026, 4, 11, 22, 30),
                       delivery_amount=Decimal("10"))
    dst = add_order(scope, account, price=Decimal("40"), bought_at=datetime(2026, 3, 28, 23, 0))
    later = datetime(2026, 4, 15, 10)
    for order, code, amount in [(first, "SUC", "-6"), (first, "HB4", "-2"), (second, "HLB", "-3"),
                                (second, "FSF", "-7"), (dst, "SUC", "-4"), (first, "PS1", "1")]:
        add_billing(scope, account, order, type=code, amount=Decimal(amount), occurred_at=later)

    narrow = _results(scope, account, start, end)
    monkeypatch.setattr(dashboard_engine, "_PERIOD_SCOPE_MAX_DAYS", 0)
    assert narrow == _results(scope, account, start, end)
    if start == "2026-04-12":
        assert Decimal(narrow[0][0]["commission_cost"]) == Decimal("6")


def test_cache_key_is_stable_for_periods_ending_now():
    morning, evening = datetime(2026, 12, 29, 6, 1, 12, 5), datetime(2026, 12, 29, 22, 59)
    assert _cache_period_end(morning) == _cache_period_end(evening)
    # 23:00 UTC is midnight in Warsaw: the next day gets its own entry ...
    assert _cache_period_end(datetime(2026, 12, 29, 23, 0, 2)) != _cache_period_end(evening)
    # ... which a period that really ends at midnight must not share.
    assert _cache_period_end(datetime(2026, 12, 28, 23, 0)) != _cache_period_end(datetime(2026, 12, 28, 23, 0, 2))
