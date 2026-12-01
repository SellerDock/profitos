"""Tests for AllegroService._paginate_by_date_windows (no DB, no network)."""

from datetime import datetime, timedelta

import pytest

from app.services.allegro import AllegroService


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _entries(count, start, step_seconds):
    return [
        {"id": f"e{i}", "occurredAt": _fmt(start + timedelta(seconds=i * step_seconds))}
        for i in range(count)
    ]


def _make_svc(entries):
    """Build AllegroService without __init__, with a fake HTTP client."""
    svc = AllegroService.__new__(AllegroService)
    svc._headers = lambda account: {}
    counter = {"n": 0}

    def fake(url, params, headers, **kw):
        counter["n"] += 1
        gte = params["occurredAt.gte"]
        lte = params["occurredAt.lte"]
        limit = int(params["limit"])
        offset = int(params["offset"])
        window = [e for e in entries if gte <= e["occurredAt"] <= lte]
        return _Resp({"entries": window[offset : offset + limit]})

    svc._get_with_retry = fake
    return svc, counter


def _call(svc, date_from, date_to):
    return svc._paginate_by_date_windows(
        account=None,
        url="u",
        base_params={"limit": 10},
        data_key="entries",
        date_from=date_from,
        date_to=date_to,
        gte_param="occurredAt.gte",
        lte_param="occurredAt.lte",
    )


def test_under_ceiling_all_entries(monkeypatch):
    monkeypatch.setattr("app.services.allegro.ALLEGRO_MAX_OFFSET", 100)
    date_from = datetime(2026, 1, 1)
    date_to = datetime(2026, 1, 8)
    entries = _entries(95, date_from, step_seconds=600)
    svc, counter = _make_svc(entries)

    res = _call(svc, date_from, date_to)

    ids = [r["id"] for r in res]
    assert len(res) == 95
    assert ids == [f"e{i}" for i in range(95)]
    # Tyle samo zapytań co obecna implementacja (brak podziału okna).
    assert counter["n"] == 10


def test_over_ceiling_all_recovered(monkeypatch):
    monkeypatch.setattr("app.services.allegro.ALLEGRO_MAX_OFFSET", 100)
    date_from = datetime(2026, 1, 1)
    date_to = datetime(2026, 1, 8)
    entries = _entries(250, date_from, step_seconds=240)
    svc, _ = _make_svc(entries)

    res = _call(svc, date_from, date_to)

    ids = [r["id"] for r in res]
    assert len(res) == 250
    assert len(set(ids)) == 250
    assert {r["id"] for r in res} == {f"e{i}" for i in range(250)}


def test_boundary_entry_not_duplicated(monkeypatch):
    monkeypatch.setattr("app.services.allegro.ALLEGRO_MAX_OFFSET", 100)
    date_from = datetime(2026, 1, 1)
    date_to = datetime(2026, 1, 8)
    # Pierwszy środek podziału okna 7-dniowego to 2026-01-04T12:00:00Z.
    boundary_ts = _fmt(datetime(2026, 1, 4, 12, 0, 0))
    entries = _entries(120, date_from, step_seconds=3)
    entries.append({"id": "boundary", "occurredAt": boundary_ts})
    svc, _ = _make_svc(entries)

    res = _call(svc, date_from, date_to)

    ids = [r["id"] for r in res]
    assert len(res) == 121
    assert len(set(ids)) == 121
    assert ids.count("boundary") == 1


def test_identical_timestamp_runtime_error(monkeypatch):
    monkeypatch.setattr("app.services.allegro.ALLEGRO_MAX_OFFSET", 100)
    date_from = datetime(2026, 1, 1)
    date_to = datetime(2026, 1, 8)
    ts = "2026-01-03T12:00:00Z"
    entries = [{"id": f"e{i}", "occurredAt": ts} for i in range(150)]
    svc, _ = _make_svc(entries)

    with pytest.raises(RuntimeError) as exc:
        _call(svc, date_from, date_to)

    msg = str(exc.value)
    assert "entries" in msg
    # granice okna (znaczniki czasu) są w komunikacie
    assert "T" in msg and ":" in msg and "–" in msg
