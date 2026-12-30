"""
In-process cache + single-flight dedup for dashboard aggregation queries.

The dashboard frontend fires several parallel requests (today/yesterday/
current_month/custom, summary/all, summary/comparisons, summary/daily) that
each run heavy CTE queries against orders_raw/billing_raw. With several users
or browser tabs open at once this multiplies into a dozen-plus identical
queries running concurrently against Postgres.

Raw data only changes on the hourly Allegro sync. Results for periods that
include the current Warsaw day ("live") are kept for about an hour, results for
finished days for about a day. dashboard_warmer replaces them after each sync,
and every endpoint that changes data used by the dashboard calls clear_tenant().
Single-flight collapses concurrent identical requests (same tenant, account,
method, period, currency, search) into one DB call instead of N.

Backend runs a single uvicorn worker (see CLAUDE.md — do not add workers,
would also break the in-memory login rate limiter), so a process-local cache
guarded by threading.Lock is sufficient; no Redis/cross-process cache needed.
Dashboard endpoints are sync `def` routes, so FastAPI runs each one in a
threadpool thread — hence plain `threading.Lock`, not asyncio primitives.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Callable, Collection, NamedTuple, TypeVar

T = TypeVar("T")

DEFAULT_TTL_SECONDS = 90.0
# Slightly longer than the hourly and nightly syncs, so a warmed entry does not
# expire a moment before the warmer replaces it.
LIVE_TTL_SECONDS = 70 * 60.0
PAST_TTL_SECONDS = 25 * 3600.0
MAX_ENTRIES = 1000


class _Entry(NamedTuple):
    expires_at: float
    value: object
    live: bool


_cache_lock = threading.Lock()
_cache: OrderedDict[tuple, _Entry] = OrderedDict()
# Bumped on every invalidation; a computation started under an older number may
# have read old data, so its result is returned to its caller but never stored.
_generations: dict[object, int] = {}
_key_locks: dict[tuple, threading.Lock] = {}
# Number of threads currently holding or waiting for each per-key lock.
# The lock is dropped from _key_locks when the last user releases it, also
# after compute() raised, so failed keys do not leak lock objects (#14).
_key_users: dict[tuple, int] = {}


def _evict_expired(now: float) -> None:
    expired = [k for k, entry in _cache.items() if entry.expires_at <= now]
    for k in expired:
        del _cache[k]


def _acquire_key_lock(key: tuple) -> threading.Lock:
    """Return the shared lock for `key` and register the caller. Needs _cache_lock."""
    lock = _key_locks.setdefault(key, threading.Lock())
    _key_users[key] = _key_users.get(key, 0) + 1
    return lock


def _release_key_lock(key: tuple) -> None:
    with _cache_lock:
        users = _key_users.get(key, 0) - 1
        if users > 0:
            _key_users[key] = users
        else:
            _key_users.pop(key, None)
            _key_locks.pop(key, None)


def invalidate_tenant(tenant_id: object, *, keep: Collection[tuple] = (), live_only: bool = False) -> None:
    """Drop a tenant's entries, also results still being computed.

    `keep` entries stay until the caller replaces them; `live_only` leaves
    results of finished days alone.
    """
    with _cache_lock:
        _generations[tenant_id] = _generations.get(tenant_id, 0) + 1
        for key in [k for k, e in _cache.items() if k[0] == tenant_id and k not in keep and (e.live or not live_only)]:
            del _cache[key]


def clear_tenant(tenant_id: object) -> None:
    """Call after committing any change to data the dashboard is computed from."""
    invalidate_tenant(tenant_id)


def _lookup(key: tuple, live: bool) -> _Entry | None:
    """Return a usable entry. Needs _cache_lock.

    A finished day has the same key as "today" had the day before; a result
    computed while that day was still open must not be served as final.
    """
    entry = _cache.get(key)
    if entry is None or entry.expires_at <= time.monotonic() or (entry.live and not live):
        return None
    _cache.move_to_end(key)
    return entry


def cached_call(
    key: tuple,
    compute: Callable[[], T],
    ttl: float = DEFAULT_TTL_SECONDS,
    *,
    live: bool = True,
    force: bool = False,
) -> T:
    """Return compute()'s result, cached under `key` for `ttl` seconds.

    Concurrent calls with the same key block on a per-key lock so only one
    of them actually executes compute(); the rest reuse its result.
    `key` must fully identify the tenant/account/method/period/currency/
    search combination and start with the tenant – never share a key across
    tenants. `force` recomputes and replaces the entry; other callers keep
    getting the old one until then.
    """
    with _cache_lock:
        _evict_expired(time.monotonic())
        entry = None if force else _lookup(key, live)
        if entry is not None:
            return entry.value
        generation = _generations.get(key[0], 0)
        flight_key = (key, generation)
        key_lock = _acquire_key_lock(flight_key)

    try:
        with key_lock:
            with _cache_lock:
                entry = None if force else _lookup(key, live)
                if entry is not None:
                    return entry.value
            value = compute()
            with _cache_lock:
                if _generations.get(key[0], 0) == generation:
                    _cache[key] = _Entry(time.monotonic() + ttl, value, live)
                    _cache.move_to_end(key)
                    while len(_cache) > MAX_ENTRIES:
                        _cache.popitem(last=False)
            return value
    finally:
        _release_key_lock(flight_key)
