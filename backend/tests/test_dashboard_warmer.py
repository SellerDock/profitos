"""Cache lifetimes, invalidation and background preparation of dashboard results."""
import threading
from datetime import datetime, timedelta

import pytest

from app.api import dashboard as api
from app.models.raw_data import SyncLog
from app.services import dashboard_cache as cache
from app.services import dashboard_warmer as warmer
from app.services.dashboard_engine import DashboardEngine, get_custom_period, get_period
from tests.finance_fixtures import finance_scope  # noqa: F401


class FakeScope:
    def __init__(self, tenant_id):
        self.tenant_id = tenant_id
        self.db = None


@pytest.fixture
def engine_calls(monkeypatch):
    """Replace the SQL engine by a counter: every computation returns a new number."""
    calls = []

    class Result:
        def __init__(self, n):
            self.n = n

        def to_dict(self):
            return {"revenue_gross": str(self.n), "revenue_net": str(self.n)}

    class Engine:
        fail = False

        def __init__(self, scope):
            self.tenant_id = scope.tenant_id

        def _run(self, method, period):
            if Engine.fail:
                raise RuntimeError("boom")
            calls.append((self.tenant_id, method, period.date_from, period.date_to))
            return Result(len(calls))

        def summary(self, period, *a, **k):
            return self._run("summary", period)

        def products(self, period, *a, **k):
            return [self._run("products", period)]

    monkeypatch.setattr(api, "DashboardEngine", Engine)
    calls_engine = type("Calls", (), {"calls": calls, "engine": Engine})
    return calls_engine


def _day(days_ago):
    return (datetime.now(api.WARSAW).date() - timedelta(days=days_ago)).isoformat()


def test_only_finished_days_are_kept_for_a_day(engine_calls):
    scope = FakeScope(1)
    for period, ttl in [
        (get_period("today"), cache.LIVE_TTL_SECONDS),
        (get_period("last_7d"), cache.LIVE_TTL_SECONDS),
        (get_period("current_month"), cache.LIVE_TTL_SECONDS),
        (get_period("yesterday"), cache.PAST_TTL_SECONDS),
        (get_period("previous_month"), cache.PAST_TTL_SECONDS),
        (get_custom_period(_day(3), _day(1)), cache.PAST_TTL_SECONDS),
        (get_custom_period(_day(3), _day(0)), cache.LIVE_TTL_SECONDS),
    ]:
        cache.clear_tenant(1)
        before = cache.time.monotonic()
        api.cached_summary(scope, period)
        (entry,) = cache._cache.values()
        assert ttl <= entry.expires_at - before < ttl + 5, period
        assert entry.live is (ttl == cache.LIVE_TTL_SECONDS)
    cache.clear_tenant(1)
    api.cached_summary(scope, get_period("yesterday"), search="abc")
    (entry,) = cache._cache.values()
    assert entry.expires_at - cache.time.monotonic() <= cache.DEFAULT_TTL_SECONDS


def test_shared_entry_keeps_the_label_that_was_asked_for(engine_calls):
    scope = FakeScope(1)
    yesterday, by_date = get_period("yesterday"), get_custom_period(_day(1), _day(1))
    first, second = api.cached_summary(scope, yesterday), api.cached_summary(scope, by_date)
    assert len(engine_calls.calls) == 1
    assert (first["period_label"], second["period_label"]) == (yesterday.label, by_date.label)
    assert first["revenue_gross"] == second["revenue_gross"]


def test_result_from_an_open_day_is_not_served_as_final():
    assert cache.cached_call((1, "d"), lambda: "partial", 3600, live=True) == "partial"
    assert cache.cached_call((1, "d"), lambda: "final", 3600, live=False) == "final"
    assert cache.cached_call((1, "d"), lambda: "x", 3600, live=False) == "final"


def test_comparison_label_matches_the_cached_amount(engine_calls, monkeypatch):
    scope = FakeScope(1)
    first = api.cached_comparison(scope, "today")
    original = api._comparison_period_for
    monkeypatch.setattr(api, "_comparison_period_for", lambda k, now: (original(k, now)[0], "later label"))
    assert api.cached_comparison(scope, "today") == first
    assert api.cached_comparison(scope, "today", force=True)["comparison_label"] == "later label"


def test_clear_discards_a_result_computed_from_old_data():
    started, finish = threading.Event(), threading.Event()
    got = []

    def slow():
        started.set()
        finish.wait(5)
        return "old"

    thread = threading.Thread(target=lambda: got.append(cache.cached_call((1, "x"), slow)))
    thread.start()
    started.wait(5)
    cache.clear_tenant(1)
    assert cache.cached_call((1, "x"), lambda: "new") == "new"  # does not join the old computation
    finish.set()
    thread.join()
    assert got == ["old"]
    assert cache.cached_call((1, "x"), lambda: "wrong") == "new"
    assert cache._key_locks == {} and cache._key_users == {}


def test_invalidation_is_limited_to_one_tenant_and_scope():
    for tenant in (1, 2):
        cache.cached_call((tenant, "live"), lambda: "a", live=True)
        cache.cached_call((tenant, "past"), lambda: "a", live=False)
    cache.invalidate_tenant(1, live_only=True)
    assert set(cache._cache) == {(1, "past"), (2, "live"), (2, "past")}
    cache.invalidate_tenant(1, keep={(1, "past")})
    assert (1, "past") in cache._cache
    cache.clear_tenant(1)
    assert set(cache._cache) == {(2, "live"), (2, "past")}


def test_size_limit_drops_least_recently_used(monkeypatch):
    monkeypatch.setattr(cache, "MAX_ENTRIES", 3)
    for i in range(3):
        cache.cached_call((1, i), lambda: i)
    cache.cached_call((1, 0), lambda: "miss")
    cache.cached_call((1, 3), lambda: 3)
    assert list(cache._cache) == [(1, 2), (1, 0), (1, 3)]


def test_forced_failure_keeps_old_result():
    cache.cached_call((1, "x"), lambda: "old")

    def boom():
        raise RuntimeError

    with pytest.raises(RuntimeError):
        cache.cached_call((1, "x"), boom, force=True)
    assert cache.cached_call((1, "x"), lambda: "new") == "old"


def _request_everything(scope):
    for key in warmer.TILE_PERIODS:
        api.cached_summary(scope, get_period(key))
        api.cached_products(scope, get_period(key))
        api.cached_comparison(scope, key)
    for n in range(warmer.CHART_DAYS):
        api.cached_summary(scope, get_custom_period(_day(n), _day(n)))
        api.cached_products(scope, get_custom_period(_day(n), _day(n)))


def test_warmed_views_are_exactly_what_the_dashboard_requests(engine_calls):
    warmer.warm_tenant(1, full=True)
    count = len(engine_calls.calls)
    assert count
    _request_everything(FakeScope(1))
    assert len(engine_calls.calls) == count
    _request_everything(FakeScope(2))
    assert len(engine_calls.calls) > count


def test_hourly_refresh_leaves_finished_days(engine_calls):
    scope = FakeScope(1)
    warmer.warm_tenant(1, full=True)
    api.cached_summary(scope, get_period("today"), account_id=7)
    api.cached_summary(scope, get_period("yesterday"), account_id=7)
    today, yesterday = api.cached_summary(scope, get_period("today")), api.cached_summary(scope, get_period("yesterday"))

    warmer.warm_tenant(1, full=False)
    assert api.cached_summary(scope, get_period("today")) != today
    assert api.cached_summary(scope, get_period("yesterday")) == yesterday
    accounts = [k for k in cache._cache if k[2] == 7]
    assert len(accounts) == 1 and cache._cache[accounts[0]].live is False

    warmer.warm_tenant(1, full=True)
    assert api.cached_summary(scope, get_period("yesterday")) != yesterday
    assert not [k for k in cache._cache if k[2] == 7]


def test_failed_warming_keeps_old_results(engine_calls):
    warmer.warm_tenant(1, full=True)
    before = api.cached_summary(FakeScope(1), get_period("today"))
    engine_calls.engine.fail = True
    warmer.warm_tenant(1, full=True)
    assert api.cached_summary(FakeScope(1), get_period("today")) == before


def test_tick_reacts_to_syncs(finance_scope, monkeypatch):  # noqa: F811
    scope, account = finance_scope
    warmed = []
    monkeypatch.setattr(warmer, "warm_tenant", lambda t, *, full, stop: warmed.append(full) if t == scope.tenant_id else None)

    def sync(days, error=None):
        scope.db.add(SyncLog(tenant_id=scope.tenant_id, account_id=account.id, days_fetched=days, error=error))
        scope.db.commit()

    account.access_token = "x"
    sync(2)
    try:
        w = warmer.Warmer()
        w.tick()
        assert warmed == [True]  # process start
        w.tick()
        assert warmed == [True]
        sync(2)
        w.tick()
        assert warmed == [True]  # waits until the sync settles
        w.tick()
        assert warmed == [True, False]
        sync(90, error="failed")
        w.tick(), w.tick()
        assert warmed == [True, False, False]
        sync(90)
        w.tick(), w.tick()
        assert warmed == [True, False, False, True]
        w._day -= timedelta(days=1)
        w.tick(), w.tick()
        assert warmed == [True, False, False, True, False]
    finally:
        scope.db.query(SyncLog).filter(SyncLog.tenant_id == scope.tenant_id).delete()
        scope.db.commit()


def test_warming_runs_on_the_real_engine(finance_scope):  # noqa: F811
    scope, _ = finance_scope
    scope.db.commit()
    warmer.warm_tenant(scope.tenant_id, full=True)
    period = get_period("last_30d")
    assert api.cached_summary(scope, period) == DashboardEngine(scope).summary(period).to_dict()
    assert len([k for k in cache._cache if k[0] == scope.tenant_id]) >= 70


def test_refresh_endpoint_clears_only_own_company(authed_client):
    cache.cached_call((1, "x"), lambda: "a")
    cache.cached_call((2, "x"), lambda: "a")
    assert authed_client.post("/api/v1/dashboard/refresh").status_code == 204
    assert set(cache._cache) == {(2, "x")}


def test_settings_change_clears_results(authed_client):
    current = authed_client.get("/api/v1/app-settings/").json()["is_vat_payer"]
    cache.cached_call((1, "x"), lambda: "a")
    assert authed_client.put("/api/v1/app-settings/", json={"is_vat_payer": current}).status_code == 200
    assert (1, "x") not in cache._cache
