import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.secret_box import decrypt_secret
from app.main import app
from app.models.account import Account
from app.services.channels import http
from tests.channel_fakes import (
    EMPIK_KEY,
    SHOPIFY_SECRET,
    SHOPIFY_TOKEN,
    FakeEmpik,
    FakeShopify,
)

SECRETS = (EMPIK_KEY, SHOPIFY_TOKEN, SHOPIFY_SECRET, "shpca_issued", "enc:v1:")


@pytest.fixture
def api(db_session, monkeypatch):
    """Bearer callers are tenant 1; remove the channel accounts created there."""
    fakes = {"empik": FakeEmpik(), "shopify": FakeShopify()}

    def route(request):
        return fakes["shopify" if request.url.host.endswith("myshopify.com") else "empik"](request)

    monkeypatch.setattr(http, "default_transport", httpx.MockTransport(route))
    monkeypatch.setattr(http, "default_sleep", lambda seconds: None)

    def cleanup():
        db_session.query(Account).filter(Account.channel != "allegro").delete()
        db_session.commit()

    cleanup()
    with TestClient(app) as client:
        client.headers.update({"Authorization": f"Bearer {settings.API_BEARER_TOKEN}"})
        yield client, fakes, db_session
    cleanup()


def connect_empik(client, **extra):
    return client.post("/api/v1/channels/empik/connect", json={"api_key": EMPIK_KEY, **extra})


def connect_shopify(client, **body):
    body.setdefault("shop", "test-shop")
    return client.post("/api/v1/channels/shopify/connect", json=body)


def assert_no_secret(response):
    for secret in SECRETS:
        assert secret not in response.text, secret


def test_connect_empik_stores_encrypted_key_and_reconnects_the_same_row(api, caplog):
    client, fakes, db = api
    caplog.set_level(logging.DEBUG)
    response = connect_empik(client)
    assert response.status_code == 201, response.text
    assert_no_secret(response)
    body = response.json()
    account = body["account"]
    assert (account["channel"], account["external_account_id"], account["name"], account["is_connected"]) == (
        "empik", "2001", "Sklep Empik", True,
    )
    assert (body["currency"], body["warnings"]) == ("PLN", [])
    stored = db.get(Account, account["id"])
    assert stored.access_token != EMPIK_KEY and decrypt_secret(stored.access_token) == EMPIK_KEY
    assert (stored.allegro_client_id, stored.allegro_client_secret) == ("", "")

    assert client.post(f"/api/v1/accounts/{account['id']}/disconnect").status_code == 204
    again = connect_empik(client, name="Mój Empik", color="#000000")
    assert again.json()["account"]["id"] == account["id"]
    assert (again.json()["account"]["name"], again.json()["account"]["is_connected"]) == ("Mój Empik", True)
    assert_no_secret(client.get("/api/v1/accounts/"))
    assert_no_secret(client.get(f"/api/v1/accounts/{account['id']}"))
    assert all(secret not in caplog.text for secret in SECRETS)


def test_another_shop_cannot_replace_the_account(api):
    client, fakes, db = api
    account_id = connect_empik(client).json()["account"]["id"]
    fakes["empik"].shop_id = 9999
    assert connect_empik(client, account_id=account_id).status_code == 409
    assert connect_shopify(client, access_token=SHOPIFY_TOKEN, account_id=account_id).status_code == 409
    db.expire_all()
    assert db.get(Account, account_id).external_account_id == "2001"


def test_connect_shopify_with_client_credentials(api):
    client, fakes, db = api
    fakes["shopify"].scopes = ("read_orders", "read_products")
    fakes["shopify"].currency = "EUR"
    response = connect_shopify(client, client_id="cid", client_secret=SHOPIFY_SECRET)
    assert response.status_code == 201, response.text
    assert_no_secret(response)
    warnings = " ".join(response.json()["warnings"])
    assert "pomijane w wynikach" in warnings and "60 dni" in warnings
    stored = db.get(Account, response.json()["account"]["id"])
    assert stored.external_account_id == "test-shop.myshopify.com" and stored.token_expires_at
    assert decrypt_secret(stored.access_token) == "shpca_issued_1"
    assert SHOPIFY_SECRET in decrypt_secret(stored.api_credentials)

    assert client.post(f"/api/v1/accounts/{stored.id}/disconnect").status_code == 204
    db.expire_all()
    assert stored.access_token is None and stored.api_credentials is None


@pytest.mark.parametrize("body", [
    {},
    {"access_token": SHOPIFY_TOKEN, "client_id": "cid", "client_secret": SHOPIFY_SECRET},
    {"client_id": "cid"},
    {"client_secret": SHOPIFY_SECRET},
    {"access_token": SHOPIFY_TOKEN, "client_secret": SHOPIFY_SECRET},
    {"access_token": SHOPIFY_TOKEN, "unexpected": 1},
    {"access_token": SHOPIFY_TOKEN, "color": "red"},
])
def test_invalid_shopify_body_is_422_without_echo(api, body):
    client, fakes, _ = api
    response = connect_shopify(client, **body)
    assert response.status_code == 422
    assert_no_secret(response)
    assert fakes["shopify"].requests == []


def test_channel_errors(api):
    client, fakes, db = api
    assert client.post("/api/v1/channels/empik/connect", json={"api_key": "wrong"}).status_code == 400
    for shop in ("evil.example.com", "evil.com", "shop.myshopify.com@evil.com"):
        response = connect_shopify(client, shop=shop, access_token=SHOPIFY_TOKEN)
        assert response.status_code == 400, shop
        assert response.json()["detail"] == "Podaj adres sklepu w postaci nazwa-sklepu.myshopify.com."
    assert fakes["shopify"].requests == [] and fakes["empik"].requests[1:] == []
    # A real upstream failure is not the user's input error.
    fakes["shopify"].data = lambda query, variables: {
        "shop": {"name": "x", "myshopifyDomain": "evil.com", "currencyCode": "PLN"},
        "currentAppInstallation": {"accessScopes": [{"handle": "read_orders"}, {"handle": "read_products"}]},
    }
    assert connect_shopify(client, access_token=SHOPIFY_TOKEN).status_code == 502
    del fakes["shopify"].data
    fakes["shopify"].requests.clear()
    fakes["shopify"].scopes = ()
    response = connect_shopify(client, access_token=SHOPIFY_TOKEN)
    assert response.status_code == 400 and "read_orders" in response.json()["detail"]
    assert db.query(Account).filter(Account.channel != "allegro").count() == 0


def test_allegro_only_operations_reject_channel_accounts(api):
    client, fakes, db = api
    account_id = connect_empik(client).json()["account"]["id"]
    calls = len(fakes["empik"].requests)
    for path in (f"/api/v1/allegro/auth/{account_id}",
                 f"/api/v1/allegro/orders/{account_id}?date_from=2026-01-01T00:00:00Z&date_to=2026-01-02T00:00:00Z",
                 f"/api/v1/allegro/billing/{account_id}?date_from=2026-01-01T00:00:00Z&date_to=2026-01-02T00:00:00Z",
                 f"/api/v1/allegro/offers/{account_id}",
                 f"/api/v1/ads-import/{account_id}/list"):
        assert client.get(path, follow_redirects=False).status_code == 400, path
    upload = client.post(f"/api/v1/ads-import/{account_id}", files={"file": ("a.csv", b"x", "text/csv")})
    assert upload.status_code == 400
    assert client.delete(f"/api/v1/ads-import/{account_id}?date_from=2026-01-01&date_to=2026-01-02").status_code == 400
    assert client.patch(f"/api/v1/accounts/{account_id}", json={"allegro_client_id": "x"}).status_code == 400
    assert client.patch(f"/api/v1/accounts/{account_id}", json={"name": "Nowa"}).status_code == 200
    assert len(fakes["empik"].requests) == calls


def test_allegro_service_refuses_channel_tokens(api):
    from app.services.allegro import AllegroService

    client, _, db = api
    account_id = connect_empik(client).json()["account"]["id"]
    with pytest.raises(ValueError):
        AllegroService(db).refresh_token_if_needed(account_id)


def test_sync_status_and_stock_import(api):
    client, fakes, db = api
    account_id = connect_empik(client).json()["account"]["id"]
    response = client.post(f"/api/v1/import/sync/{account_id}?days=90")
    assert response.status_code == 200, response.text
    assert response.json()["channel"] == "empik"
    status = {row["account_id"]: row for row in client.get("/api/v1/import/status").json()}
    assert (status[account_id]["channel"], status[account_id]["health"]) == ("empik", "ok")
    assert client.post("/api/v1/stock/auto-import").status_code == 200

    fakes["empik"].shop_id = 2001
    db.query(Account).filter_by(id=account_id).update({"access_token": "enc:v1:broken"})
    db.commit()
    response = client.post("/api/v1/stock/auto-import")
    assert response.status_code == 502 and "Połącz konto ponownie" in response.json()["detail"]
