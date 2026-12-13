from datetime import datetime

import pytest

from app.services.allegro import _parse_iso
from app.services.import_service import _parse_dt


@pytest.mark.parametrize(('value', 'expected'), [
    ('2026-10-09T22:30:00Z', datetime(2026, 10, 9, 22, 30)),
    ('2026-10-10T00:30:00+02:00', datetime(2026, 10, 9, 22, 30)),
    ('2026-10-09T23:30:00+01:00', datetime(2026, 10, 9, 22, 30)),
    ('2026-10-09T22:30:00.123Z', datetime(2026, 10, 9, 22, 30, 0, 123000)),
    ('2026-10-10T00:30:00.123+02:00', datetime(2026, 10, 9, 22, 30, 0, 123000)),
    ('2026-10-09T22:30:00', datetime(2026, 10, 9, 22, 30)),
])
def test_iso_datetimes_are_naive_utc(value, expected):
    assert _parse_dt(value) == expected
    assert _parse_iso(value) == expected


@pytest.mark.parametrize('value', [None, '', 'not a date'])
def test_import_parser_rejects_invalid_values(value):
    assert _parse_dt(value) is None


def test_allegro_parser_still_rejects_invalid_value():
    with pytest.raises(ValueError):
        _parse_iso('not a date')
