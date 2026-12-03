import pytest
from pydantic import ValidationError
from starlette.requests import Request

from app.core.client_ip import client_ip
from app.core.config import Settings


def request(peer, headers=None):
    return Request({"type": "http", "client": (peer, 1234), "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]})


@pytest.mark.parametrize(("peer", "headers", "expected"), [
    ("8.8.8.8", {"x-forwarded-for": "6.6.6.6"}, "8.8.8.8"),
    ("172.18.0.2", {"x-forwarded-for": "1.2.3.4, 172.18.0.5"}, "1.2.3.4"),
    ("172.18.0.2", {"x-forwarded-for": "6.6.6.6, 1.2.3.4"}, "1.2.3.4"),
    ("172.18.0.2", {"x-forwarded-for": "1.2.3.4, garbage, 172.18.0.5"}, "172.18.0.5"),
    ("172.18.0.2", {"x-forwarded-for": "garbage"}, "172.18.0.2"),
    ("172.18.0.2", {"x-forwarded-for": "10.0.0.1, 172.18.0.5"}, "10.0.0.1"),
    ("::1", {"x-forwarded-for": "2001:db8::1, ::1"}, "2001:db8::1"),
    ("::1", {"x-real-ip": "2001:db8::2"}, "2001:db8::2"),
    ("::1", {"x-real-ip": "invalid"}, "::1"),
])
def test_client_ip(peer, headers, expected):
    assert client_ip(request(peer, headers)) == expected


def test_invalid_trusted_proxy_cidr():
    with pytest.raises(ValidationError, match="TRUSTED_PROXIES: invalid CIDR"):
        Settings(TRUSTED_PROXIES="not-a-cidr")
