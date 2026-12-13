import threading
import time

import pytest

from app.services import dashboard_cache
from app.services.dashboard_cache import cached_call


def _fail():
    raise RuntimeError("boom")


def test_failed_computations_do_not_leak_key_locks():
    for i in range(10):
        with pytest.raises(RuntimeError):
            cached_call(("fail", i), _fail)
    assert dashboard_cache._key_locks == {}
    assert dashboard_cache._key_users == {}


def test_successful_call_is_cached_and_releases_lock():
    calls = []
    assert cached_call(("ok",), lambda: calls.append(1) or 42) == 42
    assert cached_call(("ok",), lambda: calls.append(1) or 43) == 42
    assert calls == [1]
    assert dashboard_cache._key_locks == {}


def test_single_flight_after_exception():
    key = ("concurrent",)
    active = 0
    max_active = 0
    calls = 0
    guard = threading.Lock()
    start = threading.Barrier(8)

    def compute():
        nonlocal active, max_active, calls
        with guard:
            active += 1
            calls += 1
            max_active = max(max_active, active)
            first = calls == 1
        time.sleep(0.05)
        with guard:
            active -= 1
        if first:
            raise RuntimeError("first call fails")
        return "value"

    results = []

    def worker():
        start.wait()
        try:
            results.append(cached_call(key, compute))
        except RuntimeError:
            results.append("error")

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert max_active == 1
    assert calls == 2
    assert results.count("error") == 1
    assert results.count("value") == 7
    assert dashboard_cache._key_locks == {}
    assert dashboard_cache._key_users == {}
