"""Keep dashboard results ready, so opening the dashboard does not wait for SQL.

One daemon thread in the backend process: the cache lives in this process, while
the hourly sync runs in the separate scheduler container. The thread therefore
polls cheap change markers in the database and recomputes the default views of
the companies whose data changed – one query at a time, to leave the database
free for users.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.tenant import TenantScope
from app.models.user import User
from app.services.dashboard_cache import invalidate_tenant

logger = logging.getLogger("apos.dashboard_warmer")

POLL_SECONDS = 60.0
CHART_DAYS = 30
# Keep in step with TILE_VIEW_PERIODS in frontend/src/pages/Dashboard.tsx.
TILE_PERIODS = (
    "today", "yesterday", "current_month", "previous_month",
    "last_7d", "last_14d", "last_30d", "last_90d",
)
# Nightly lookback length; an hourly sync only fetches the last two days.
_FULL_SYNC_DAYS = 90


@dataclass(frozen=True)
class _Marker:
    last_sync: int
    last_full_sync: int
    # Changed by operator scripts and imports outside this process.
    ads: tuple
    costs: tuple


def _read_markers(db) -> dict[int, _Marker]:
    """Change markers of active companies with a connected account."""
    tenants = [r[0] for r in db.execute(text(
        "SELECT DISTINCT t.id FROM tenants t JOIN accounts a ON a.tenant_id = t.id "
        "WHERE t.is_active AND a.access_token IS NOT NULL ORDER BY t.id"
    ))]
    syncs = {r[0]: (r[1], r[2] or 0) for r in db.execute(text(
        "SELECT tenant_id, MAX(id), MAX(id) FILTER (WHERE days_fetched >= :full AND error IS NULL) "
        "FROM sync_log GROUP BY tenant_id"
    ), {"full": _FULL_SYNC_DAYS})}
    ads = {r[0]: tuple(r[1:]) for r in db.execute(text(
        "SELECT tenant_id, COUNT(*), MAX(imported_at), SUM(cost) FROM allegro_ads_imports GROUP BY tenant_id"
    ))}
    costs = {r[0]: tuple(r[1:]) for r in db.execute(text(
        "SELECT tenant_id, COUNT(*), MAX(updated_at) FROM encrypted_sku_costs GROUP BY tenant_id"
    ))}
    return {t: _Marker(*syncs.get(t, (0, 0)), ads.get(t, ()), costs.get(t, ())) for t in tenants}


def _views():
    """(name, compute(scope, force), live, key(scope)) of every view worth preparing."""
    # Imported here: app.api modules import services, not the other way round.
    from app.api import dashboard as api

    today = datetime.now(api.WARSAW).date()
    periods = [api.get_period(k) for k in TILE_PERIODS]
    days = [(today - timedelta(days=n)).isoformat() for n in range(CHART_DAYS)]
    periods += [api.get_custom_period(d, d) for d in days]
    views = {}
    for period in periods:
        live = api._is_live(period)
        for method, fn in (("summary", api.cached_summary), ("products", api.cached_products)):
            views[(method, period.date_from, api._cache_period_end(period.date_to))] = (
                lambda scope, force, fn=fn, period=period: fn(scope, period, force=force), live,
                lambda scope, method=method, period=period: api._cache_key(scope, method, None, "PLN", period),
            )
    now = datetime.now(api.WARSAW)
    for name in TILE_PERIODS:
        period, _ = api._comparison_period_for(name, now)
        cut = name in api._CUT_AT_NOW
        views[("comparison", name)] = (
            lambda scope, force, name=name: api.cached_comparison(scope, name, force=force), cut or api._is_live(period),
            lambda scope, name=name, period=period, cut=cut: (
                (scope.tenant_id, f"comparison:{name}", None, "PLN", now.date().isoformat(), "open", None)
                if cut else api._cache_key(scope, "summary", None, "PLN", period)
            ),
        )
    return views


def warm_tenant(tenant_id: int, *, full: bool, stop: threading.Event | None = None) -> None:
    """Recompute the default views; without `full`, finished days are only filled in if missing.

    Old results are served until each new one is ready. A failed view keeps its
    old result and does not stop the others.
    """
    started = time.monotonic()
    failed = 0
    with SessionLocal() as db:
        scope = TenantScope(db, User(id=-1, email="", password_hash="", tenant_id=tenant_id, is_active=True))
        views = _views()
        invalidate_tenant(tenant_id, keep={key(scope) for _, _, key in views.values()}, live_only=not full)
        for name, (compute, live, _) in views.items():
            if stop is not None and stop.is_set():
                return
            try:
                compute(scope, full or live)
            except Exception:
                failed += 1
                logger.exception("Dashboard view failed tenant=%s view=%s", tenant_id, name)
            finally:
                db.rollback()  # do not hold a transaction between views
    logger.info("Dashboard warmed tenant=%s full=%s views=%d failed=%d in %.1fs",
                tenant_id, full, len(views), failed, time.monotonic() - started)


class Warmer:
    def __init__(self, stop: threading.Event | None = None):
        self.stop = stop or threading.Event()
        self._done: dict[int, _Marker] = {}
        self._seen: dict[int, _Marker] = {}
        self._day = None

    def tick(self) -> None:
        from app.api.dashboard import WARSAW

        with SessionLocal() as db:
            markers = _read_markers(db)
        day = datetime.now(WARSAW).date()
        new_day = self._day is not None and day != self._day
        self._day = day
        for tenant_id, marker in markers.items():
            if self.stop.is_set():
                return
            done, seen = self._done.get(tenant_id), self._seen.get(tenant_id)
            self._seen[tenant_id] = marker
            if done is None:
                full = True
            elif marker != done:
                # Wait until a multi-account sync or a series of edits settles.
                if marker != seen:
                    continue
                full = replace(marker, last_sync=done.last_sync) != done
            elif new_day:
                full = False
            else:
                continue
            warm_tenant(tenant_id, full=full, stop=self.stop)
            self._done[tenant_id] = marker

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception("Dashboard warmer tick failed")
            self.stop.wait(POLL_SECONDS)


_warmer: Warmer | None = None


def start() -> None:
    global _warmer
    if _warmer is None:
        _warmer = Warmer()
        threading.Thread(target=_warmer.run, name="dashboard-warmer", daemon=True).start()


def stop() -> None:
    global _warmer
    if _warmer is not None:
        _warmer.stop.set()
        _warmer = None
