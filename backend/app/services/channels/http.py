"""HTTP transport shared by the channel clients: timeouts, retries, error mapping."""
from __future__ import annotations

import json
import logging
import time
from decimal import Decimal
from typing import Callable

import httpx

from app.services.channels.base import ChannelAuthError, ChannelError

logger = logging.getLogger("apos.channels")

TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 4
MAX_RETRY_AFTER = 60.0
_RETRY_STATUSES = (429, 502, 503, 504)

# Tests replace these to run without network or delays.
default_transport: httpx.BaseTransport | None = None
default_sleep: Callable[[float], None] = time.sleep


def check_credential(value: str) -> str:
    """Reject values that cannot be sent in a header (httpx errors would echo them)."""
    value = (value or "").strip()
    if not value or not value.isascii() or not value.isprintable() or " " in value:
        raise ChannelAuthError("Klucz API ma niepoprawny format. Skopiuj go ponownie w całości.")
    return value


class ChannelHttp:
    def __init__(
        self,
        service_name: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
    ):
        self.service_name = service_name
        self.sleep = sleep or default_sleep
        self.client = httpx.Client(
            transport=transport or default_transport,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
        )

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        """Send with retries. Returns the response for any status that is not retried."""
        for attempt in range(MAX_RETRIES + 1):
            try:
                response = self.client.request(method, url, **kwargs)
            except httpx.RequestError as exc:
                if attempt == MAX_RETRIES:
                    logger.warning("%s transport error: %s", self.service_name, type(exc).__name__)
                    raise ChannelError(f"Brak połączenia z {self.service_name}. Spróbuj ponownie za chwilę.") from None
                self.sleep(float(2 ** attempt))
                continue
            if response.status_code not in _RETRY_STATUSES:
                return response
            if attempt == MAX_RETRIES:
                break
            self.sleep(_retry_delay(response, attempt))
        raise ChannelError(
            f"{self.service_name} nie odpowiada lub ogranicza liczbę zapytań (HTTP {response.status_code}). "
            "Spróbuj ponownie później."
        )

    def check_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status in (401, 403):
            raise ChannelAuthError(
                f"{self.service_name} odrzucił klucz dostępu (HTTP {status}). Sprawdź klucz i uprawnienia."
            )
        if not 200 <= status < 300:
            raise ChannelError(f"Błąd {self.service_name} (HTTP {status}).")

    def json(self, response: httpx.Response) -> dict:
        self.check_status(response)
        try:
            data = json.loads(response.content, parse_float=Decimal)
        except ValueError:
            raise ChannelError(f"{self.service_name} zwrócił niepoprawną odpowiedź.") from None
        if not isinstance(data, dict):
            raise ChannelError(f"{self.service_name} zwrócił niepoprawną odpowiedź.")
        return data


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    try:
        return min(max(float(response.headers["retry-after"]), 0.0), MAX_RETRY_AFTER)
    except (KeyError, ValueError):
        return float(2 ** attempt)
