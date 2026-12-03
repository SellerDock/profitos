from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.tenant import get_scope
from app.main import app
from app.models.account import Account
from app.models.raw_data import SyncLog
from app.models.tenant import Tenant


@pytest.fixture
def status_data(db_session, monkeypatch):
    monkeypatch.setattr(settings, 'DEPLOYMENT_MODE', 'hosted')
    suffix = uuid4().hex
    tenant = Tenant(name='Status test', slug=f'status-{suffix}', billing_scheme='pool_v2')
    other = Tenant(name='Other test', slug=f'other-{suffix}', billing_scheme='pool_v2')
    db_session.add_all([tenant, other])
    db_session.flush()
    account = Account(tenant_id=tenant.id, name='Test', allegro_client_id='test',
                      allegro_client_secret='test', access_token='test')
    foreign = Account(tenant_id=other.id, name='Other', allegro_client_id='test',
                      allegro_client_secret='test', access_token='test')
    db_session.add_all([account, foreign])
    db_session.flush()
    app.dependency_overrides[get_scope] = lambda: SimpleNamespace(db=db_session, tenant_id=tenant.id)
    try:
        with TestClient(app) as client:
            client.headers.update({'Authorization': f'Bearer {settings.API_BEARER_TOKEN}'})
            yield db_session, client, tenant, account, other, foreign
    finally:
        app.dependency_overrides.pop(get_scope, None)
        db_session.rollback()


def add_log(db, tenant_id, account_id, hours, error=None):
    log = SyncLog(tenant_id=tenant_id, account_id=account_id,
                  synced_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours),
                  days_fetched=2, orders_count=3, billing_count=4, offers_count=5, error=error)
    db.add(log)
    db.flush()
    return log


def status(client):
    response = client.get('/api/v1/import/status')
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result) == 1
    return result[0]


def test_status_success_stale_and_error_recovery(status_data):
    db, client, tenant, account, _, _ = status_data
    assert status(client)['health'] == 'never'
    old = add_log(db, tenant.id, account.id, 4)
    result = status(client)
    assert result['health'] == 'stale'
    assert result['last_success_at'] == old.synced_at.isoformat()
    assert result['last_sync']['orders_count'] == 3
    error = add_log(db, tenant.id, account.id, 2, 'problem')
    result = status(client)
    assert result['health'] == 'error'
    assert result['last_error'] == 'problem'
    assert result['last_error_at'] == error.synced_at.isoformat()
    success = add_log(db, tenant.id, account.id, 1)
    result = status(client)
    assert result['health'] == 'ok'
    assert result['last_success_at'] == success.synced_at.isoformat()
    assert result['last_error'] is None and result['last_error_at'] is None
    assert result['imports_paused'] is False


def test_status_paused_and_tenant_isolation(status_data):
    db, client, tenant, account, other, foreign = status_data
    add_log(db, other.id, foreign.id, 1, 'other account')
    add_log(db, other.id, account.id, 1, 'other tenant log')
    assert status(client)['health'] == 'never'
    add_log(db, tenant.id, account.id, 4)
    tenant.billing_scheme = 'legacy_trial'
    tenant.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=40)
    db.flush()
    result = status(client)
    assert result['health'] == 'paused'
    assert result['imports_paused'] is True
    assert result['last_error'] is None
