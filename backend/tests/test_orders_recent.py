from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.raw_data import BillingRaw


@pytest.mark.contract
def test_recent_orders_smart_only_filters_before_limit(authed_client, seeded_db):
    db = seeded_db["db"]
    account_id = seeded_db["account_id"]
    now = datetime.now(timezone.utc).replace(tzinfo=None).replace(microsecond=0)

    db.add_all([
        BillingRaw(
            tenant_id=1,
            entry_id="contract-billing-smart-2",
            account_id=account_id,
            offer_id="contract-offer-a",
            order_id="contract-order-2",
            type="DPB",
            amount=Decimal("-8.00"),
            currency="PLN",
            occurred_at=now - timedelta(hours=2),
            shipping_is_smart=True,
        ),
        BillingRaw(
            tenant_id=1,
            entry_id="contract-billing-smart-4",
            account_id=account_id,
            offer_id="contract-offer-b",
            order_id="contract-order-4",
            type="HB4",
            amount=Decimal("-6.00"),
            currency="PLN",
            occurred_at=now - timedelta(hours=4),
            shipping_is_smart=True,
        ),
    ])
    db.commit()

    plain_response = authed_client.get("/api/v1/orders/recent?limit=2")
    assert plain_response.status_code == 200, plain_response.text
    assert [order["order_id"] for order in plain_response.json()] == [
        "contract-order-0",
        "contract-order-1",
    ]

    smart_response = authed_client.get("/api/v1/orders/recent?limit=2&smart_only=true")
    assert smart_response.status_code == 200, smart_response.text
    assert [order["order_id"] for order in smart_response.json()] == [
        "contract-order-2",
        "contract-order-4",
    ]
    assert [order["smart_cost"] for order in smart_response.json()] == ["8.00", "6.00"]


@pytest.mark.contract
def test_recent_orders_refunds(authed_client, seeded_db):
    from app.models.raw_data import CustomerReturnRaw, CustomerReturnItemRaw, PaymentRefundRaw, PaymentRefundLineItemRaw

    db = seeded_db["db"]
    account = seeded_db["account_id"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ids = ["v15-ref-return", "v15-ref-cancel", "v15-ref-partial", "v15-ref-failed"]
    try:
        db.add(CustomerReturnRaw(customer_return_id="v15-return", tenant_id=1, account_id=account,
                                 order_id="contract-order-0", status="FINISHED"))
        db.flush()
        db.add(CustomerReturnItemRaw(customer_return_id="v15-return", tenant_id=1, item_index=0,
                                     offer_id="contract-offer-a", quantity=1))
        for idx, status, amount in [(0, "SUCCESS", 100), (1, "SUCCESS", 101), (2, "PARTIAL", 50), (3, "FAILED", 103)]:
            db.add(PaymentRefundRaw(refund_id=ids[idx], tenant_id=1, account_id=account,
                                    order_id=None if idx == 2 else f"contract-order-{idx}", status=status,
                                    total_amount=amount, delivery_amount=0, currency="PLN", created_at=now))
        db.flush()
        for idx in (0, 2, 3):
            db.add(PaymentRefundLineItemRaw(refund_id=ids[idx], tenant_id=1, item_index=0,
                    line_item_id=f"contract-line-{idx}", refund_type="QUANTITY", quantity=1))
        db.commit()
        response = authed_client.get('/api/v1/orders/recent?limit=10')
        assert response.status_code == 200, response.text
        orders = {o['order_id']: o for o in response.json()}
        assert orders['contract-order-0']['refund']['kind'] == 'return'
        assert orders['contract-order-0']['return_status'] == 'approved'
        assert orders['contract-order-0']['items'][0]['returned_units'] == 1
        assert orders['contract-order-1']['refund']['kind'] == 'cancel'
        assert orders['contract-order-2']['refund']['kind'] == 'partial'
        assert orders['contract-order-2']['items'][0]['refunded_units'] == 1
        for idx in (3, 4):
            assert orders[f'contract-order-{idx}']['refund'] is None
            assert orders[f'contract-order-{idx}']['items'][0]['returned_units'] == 0
            assert orders[f'contract-order-{idx}']['items'][0]['refunded_units'] == 0
    finally:
        db.query(PaymentRefundRaw).filter(PaymentRefundRaw.refund_id.in_(ids)).delete(synchronize_session=False)
        db.query(CustomerReturnRaw).filter_by(customer_return_id='v15-return').delete(synchronize_session=False)
        db.commit()


@pytest.mark.contract
def test_recent_orders_refunds_are_tenant_isolated(authed_client, seeded_db):
    from app.models.account import Account
    from app.models.tenant import Tenant
    from app.models.raw_data import CustomerReturnRaw, PaymentRefundRaw

    db = seeded_db['db']
    tenant = Tenant(name='Refund isolation', slug='v15-refund-isolation')
    db.add(tenant)
    db.flush()
    account = Account(tenant_id=tenant.id, name='Isolation', allegro_client_id='test', allegro_client_secret='test')
    db.add(account)
    db.flush()
    db.add_all([
        CustomerReturnRaw(customer_return_id='v15-other-return', tenant_id=tenant.id, account_id=account.id,
                          order_id='contract-order-0', status='FINISHED'),
        PaymentRefundRaw(refund_id='v15-other-refund', tenant_id=tenant.id, account_id=account.id,
                         order_id='contract-order-0', status='SUCCESS', total_amount=100, currency='PLN'),
    ])
    db.commit()
    try:
        response = authed_client.get('/api/v1/orders/recent?limit=10')
        assert response.status_code == 200, response.text
        order = next(o for o in response.json() if o['order_id'] == 'contract-order-0')
        assert order['refund'] is None
        assert order['return_status'] is None
        assert order['items'][0]['returned_units'] == 0
        assert order['items'][0]['refunded_units'] == 0
    finally:
        db.query(PaymentRefundRaw).filter_by(refund_id='v15-other-refund').delete()
        db.query(CustomerReturnRaw).filter_by(customer_return_id='v15-other-return').delete()
        db.delete(account)
        db.flush()
        db.delete(tenant)
        db.commit()
