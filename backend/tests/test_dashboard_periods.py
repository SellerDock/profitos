import pytest
from fastapi import HTTPException

from app.api.dashboard import _COMPARISON_PERIODS, _VALID_PERIODS, _requested_periods
from tests.finance_fixtures import finance_scope


def test_requested_dashboard_periods_returns_ordered_deduplicated_subset():
    assert _requested_periods("current_month,today,current_month", _VALID_PERIODS, "dashboard") == (
        "current_month",
        "today",
    )


def test_requested_comparison_periods_rejects_unknown_key():
    with pytest.raises(HTTPException) as exc_info:
        _requested_periods("today,not-a-period", _COMPARISON_PERIODS, "comparison")

    assert exc_info.value.status_code == 422


def _sales(engine, account_id, start, end=None):
    from decimal import Decimal

    from app.services.dashboard_engine import get_custom_period

    period = get_custom_period(start, end or start)
    summary = engine.summary(period, account_id=account_id)
    products = engine.products(period, account_id=account_id)
    return (
        (Decimal(summary.revenue_gross), summary.units_sold),
        (sum((Decimal(row.revenue_gross) for row in products), Decimal(0)),
         sum(row.units_sold for row in products)),
    )


def test_order_at_midnight_belongs_only_to_next_day(finance_scope):
    from datetime import datetime
    from decimal import Decimal

    from app.services.dashboard_engine import DashboardEngine
    from tests.finance_fixtures import add_order

    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal('12'), quantity=2,
                      bought_at=datetime(2026, 4, 12, 22))
    order.sku = 'PERIOD-BOUNDARY'
    scope.db.flush()
    engine = DashboardEngine(scope)
    assert _sales(engine, account.id, '2026-04-12') == ((Decimal(0), 0), (Decimal(0), 0))
    assert _sales(engine, account.id, '2026-04-13') == ((Decimal(24), 2), (Decimal(24), 2))


def test_daily_sales_add_up_to_combined_period(finance_scope):
    from datetime import datetime
    from decimal import Decimal

    from app.services.dashboard_engine import DashboardEngine
    from tests.finance_fixtures import add_order

    scope, account = finance_scope
    for day, quantity in ((11, 1), (12, 2), (13, 3)):
        order = add_order(scope, account, price=Decimal('10'), quantity=quantity,
                          bought_at=datetime(2026, 4, day, 22))
        order.sku = 'PERIOD-SUM'
    scope.db.flush()
    engine = DashboardEngine(scope)
    daily = [_sales(engine, account.id, f'2026-04-{day:02}') for day in (12, 13, 14)]
    combined = _sales(engine, account.id, '2026-04-12', '2026-04-14')
    for index in (0, 1):
        assert [daily[day][index] for day in range(3)] == [
            (Decimal(10), 1), (Decimal(20), 2), (Decimal(30), 3),
        ]
        assert combined[index] == (sum(row[index][0] for row in daily),
                                   sum(row[index][1] for row in daily))


@pytest.mark.parametrize(('day', 'utc_time', 'hours'), [
    ('2026-03-29', '2026-03-29T21:30:00', 23),
    ('2026-10-25', '2026-10-25T22:30:00', 25),
])
def test_dst_day_includes_late_warsaw_order(finance_scope, day, utc_time, hours):
    from datetime import datetime, timedelta
    from decimal import Decimal

    from app.services.dashboard_engine import DashboardEngine, get_custom_period
    from tests.finance_fixtures import add_order

    scope, account = finance_scope
    order = add_order(scope, account, price=Decimal('15'), bought_at=datetime.fromisoformat(utc_time))
    order.sku = 'PERIOD-DST'
    scope.db.flush()
    period = get_custom_period(day, day)
    assert period.date_to - period.date_from == timedelta(hours=hours)
    engine = DashboardEngine(scope)
    assert _sales(engine, account.id, day) == ((Decimal(15), 1), (Decimal(15), 1))
    next_day = (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()
    assert _sales(engine, account.id, next_day) == ((Decimal(0), 0), (Decimal(0), 0))
