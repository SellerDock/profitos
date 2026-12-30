"""Synchronisation of Empik and Shopify accounts into the shared raw tables."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from dataclasses import asdict
from datetime import timedelta

from sqlalchemy import delete, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.secret_box import SecretBoxError
from app.models.account import Account
from app.models.raw_data import (
    BillingRaw,
    OfferCache,
    OrderRaw,
    PaymentRefundLineItemRaw,
    PaymentRefundRaw,
    SyncLog,
)
from app.services.channels import build_client
from app.services.channels.base import (
    CHANNEL_BILLING_TYPES,
    ChannelBusyError,
    ChannelError,
    ChannelOrdersBatch,
)
from app.services.import_service import (
    ImportService,
    OfferSyncResult,
    SyncResult,
    _normalize_sku,
    _now,
)
from app.services.sku_import import auto_import_from_orders
from app.services.sku_linking import link_skus

logger = logging.getLogger("apos.channel_import")

_CHUNK = 1000
# First key of pg_try_advisory_lock(int, int); the second is the account id.
_LOCK_NAMESPACE = 0x43484E4C


def _chunks(rows: list):
    for offset in range(0, len(rows), _CHUNK):
        yield rows[offset:offset + _CHUNK]


def _unique(rows: list, key: str) -> list:
    """One row per key: ON CONFLICT DO UPDATE cannot touch a row twice."""
    return list({getattr(row, key): row for row in rows}.values())


def _cut(value: str | None, length: int) -> str | None:
    return value[:length] if value else value


def _error_message(exc: Exception) -> str:
    if isinstance(exc, (ChannelError, SecretBoxError)):
        return str(exc)
    # Unexpected errors may quote request or database values; keep only the type.
    return f"Nieoczekiwany błąd synchronizacji ({type(exc).__name__})."


class ChannelImportService:
    def __init__(self, base: ImportService):
        self.base = base
        self.db = base.db

    @contextmanager
    def _account_lock(self, account_id: int):
        # A separate connection: the session commits, and may change connections, during a sync.
        params = {"ns": _LOCK_NAMESPACE, "id": account_id}
        with self.db.get_bind().connect() as connection:
            locked = connection.execute(text("SELECT pg_try_advisory_lock(:ns, :id)"), params).scalar()
            connection.commit()
            if not locked:
                raise ChannelBusyError("Synchronizacja tego konta już trwa.")
            try:
                yield
            finally:
                connection.execute(text("SELECT pg_advisory_unlock(:ns, :id)"), params)
                connection.commit()

    def sync_account(self, account: Account, days: int) -> SyncResult:
        account_id, tenant_id, name, channel = account.id, account.tenant_id, account.name, account.channel
        with self._account_lock(account_id):
            self.db.refresh(account)
            now = _now()
            orders_count = billing_count = offers_count = refunds_count = 0
            error: str | None = None
            stage = "orders"
            try:
                client = build_client(account, self.db)
                batch = client.fetch_orders(now - timedelta(days=days))
                # One transaction, so sales are never visible without their fees and refunds.
                order_ids = sorted({line.order_id for line in batch.orders})
                self._store_orders(account_id, tenant_id, batch)
                stage = "billing"
                billing = self._store_billing(account_id, tenant_id, channel, order_ids, batch)
                stage = "payment_refunds"
                refunds = self._store_refunds(account_id, tenant_id, order_ids, batch)
                self.db.commit()
                # Orders, not lines: a batch holds one row per order line.
                orders_count, billing_count, refunds_count = len(order_ids), billing, refunds
                for done in ("orders", "billing", "payment_refunds"):
                    self.base._record_stage_status(tenant_id, account_id, done)
                stage = "offers"
                offers_count = self._sync_offers(client, account_id, tenant_id).offers
                self.base._record_stage_status(tenant_id, account_id, stage)
                logger.info(
                    "Sync OK account=%d channel=%s orders=%d billing=%d offers=%d payment_refunds=%d days=%d",
                    account_id, channel, orders_count, billing_count, offers_count, refunds_count, days,
                )
            except Exception as exc:
                error = _error_message(exc)
                logger.error(
                    "Sync FAILED account=%d stage=%s: %s", account_id, stage, error,
                    exc_info=not isinstance(exc, (ChannelError, SecretBoxError)),
                )
                self.db.rollback()
                self.base._record_stage_status(tenant_id, account_id, stage, error=error)

            self.db.add(SyncLog(
                tenant_id=tenant_id, account_id=account_id, synced_at=now, days_fetched=days,
                orders_count=orders_count, billing_count=billing_count, offers_count=offers_count,
                error=error,
            ))
            self.db.commit()

        return SyncResult(
            account_id=account_id, account_name=name, orders_count=orders_count,
            billing_count=billing_count, offers_count=offers_count, days_fetched=days,
            synced_at=now, error=error, channel=channel,
        )

    def sync_offers_only(self, account: Account) -> OfferSyncResult:
        account_id, tenant_id = account.id, account.tenant_id
        with self._account_lock(account_id):
            self.db.refresh(account)
            try:
                client = build_client(account, self.db)
                return self._sync_offers(client, account_id, tenant_id)
            except SecretBoxError as exc:
                raise ChannelError(str(exc)) from None

    def _sync_offers(self, client, account_id: int, tenant_id: int) -> OfferSyncResult:
        rows = []
        for offer in _unique(client.fetch_offers(), "offer_id"):
            row = asdict(offer)
            row.update(
                offer_id=_cut(offer.offer_id, 64), name=_cut(offer.name, 500),
                sku=_cut(_normalize_sku(offer.sku), 255), ean=_cut(offer.ean, 64),
            )
            rows.append(row)
        linked = link_skus(self.db, tenant_id, ((row["sku"], row["ean"]) for row in rows))
        for row in rows:
            row["sku"] = linked.get((row["sku"], row["ean"]), row["sku"])
        result = self.base._store_offers(account_id, tenant_id, rows)
        self._link_orders(account_id, tenant_id)
        # After the offers, so that new product cards get product names, not bare SKUs.
        auto_import_from_orders(account_id, self.db)
        return result

    def _offer_eans(self, account_id: int, tenant_id: int) -> dict[str, str]:
        return dict(self.db.query(OfferCache.offer_id, OfferCache.ean).filter(
            OfferCache.tenant_id == tenant_id, OfferCache.account_id == account_id, OfferCache.ean.isnot(None),
        ).all())

    def _link_orders(self, account_id: int, tenant_id: int) -> None:
        """Link sold SKUs again: on a first sync their EANs arrive only with the offers."""
        eans = self._offer_eans(account_id, tenant_id)
        sold = {
            (offer_id, sku): (sku, eans.get(offer_id))
            for offer_id, sku in self.db.query(OrderRaw.offer_id, OrderRaw.sku).filter(
                OrderRaw.tenant_id == tenant_id, OrderRaw.account_id == account_id, OrderRaw.sku.isnot(None),
            ).distinct()
        }
        linked = link_skus(self.db, tenant_id, sold.values())
        for (offer_id, sku), product in sold.items():
            if product in linked:
                self.db.execute(update(OrderRaw).where(
                    OrderRaw.tenant_id == tenant_id, OrderRaw.account_id == account_id,
                    OrderRaw.offer_id.is_not_distinct_from(offer_id), OrderRaw.sku == sku,
                ).values(sku=linked[product]).execution_options(synchronize_session=False))

    def _store_orders(self, account_id: int, tenant_id: int, batch: ChannelOrdersBatch) -> None:
        rows = [
            {**asdict(line), "tenant_id": tenant_id, "account_id": account_id,
             "sku": _cut(_normalize_sku(line.sku), 255)}
            for line in _unique(batch.orders, "line_item_id")
        ]
        eans = self._offer_eans(account_id, tenant_id)
        linked = link_skus(self.db, tenant_id, ((row["sku"], eans.get(row["offer_id"])) for row in rows))
        for row in rows:
            row["sku"] = linked.get((row["sku"], eans.get(row["offer_id"])), row["sku"])
        for chunk in _chunks(rows):
            stmt = pg_insert(OrderRaw).values(chunk)
            updated = {
                name: getattr(stmt.excluded, name)
                for name in ("offer_id", "sku", "quantity", "unit_price", "vat_rate",
                             "delivery_amount", "currency", "status", "bought_at")
            }
            self.db.execute(stmt.on_conflict_do_update(
                index_elements=["line_item_id"],
                set_=updated,
                where=(OrderRaw.account_id == stmt.excluded.account_id)
                & (OrderRaw.tenant_id == stmt.excluded.tenant_id),
            ))

    def _store_billing(
        self, account_id: int, tenant_id: int, channel: str, order_ids: list[str],
        batch: ChannelOrdersBatch,
    ) -> int:
        # The fees of a fetched order are derived entirely from its current state.
        for chunk in _chunks(order_ids):
            self.db.execute(delete(BillingRaw).where(
                BillingRaw.tenant_id == tenant_id,
                BillingRaw.account_id == account_id,
                BillingRaw.order_id.in_(chunk),
                BillingRaw.type.in_(CHANNEL_BILLING_TYPES[channel]),
            ))
        rows = [
            {**asdict(entry), "tenant_id": tenant_id, "account_id": account_id}
            for entry in _unique(batch.billing, "entry_id")
        ]
        for chunk in _chunks(rows):
            stmt = pg_insert(BillingRaw).values(chunk)
            self.db.execute(stmt.on_conflict_do_update(
                index_elements=["entry_id"],
                set_={name: getattr(stmt.excluded, name)
                      for name in ("offer_id", "amount", "tax_percentage", "currency", "occurred_at")},
                where=(BillingRaw.account_id == stmt.excluded.account_id)
                & (BillingRaw.tenant_id == stmt.excluded.tenant_id),
            ))
        return len(rows)

    def _store_refunds(
        self, account_id: int, tenant_id: int, order_ids: list[str], batch: ChannelOrdersBatch,
    ) -> int:
        # Replaced per fetched order; their line items are removed by ON DELETE CASCADE.
        for chunk in _chunks(order_ids):
            self.db.execute(delete(PaymentRefundRaw).where(
                PaymentRefundRaw.tenant_id == tenant_id,
                PaymentRefundRaw.account_id == account_id,
                PaymentRefundRaw.order_id.in_(chunk),
            ))
        refunds = _unique(batch.refunds, "refund_id")
        if not refunds:
            return 0
        rows = []
        items = []
        for refund in refunds:
            row = asdict(refund)
            lines = row.pop("lines")
            row.update(tenant_id=tenant_id, account_id=account_id, reason=_cut(refund.reason, 64),
                       overpaid_amount=0, additional_services_amount=0)
            rows.append(row)
            items.extend(
                {
                    "tenant_id": tenant_id, "refund_id": refund.refund_id, "item_index": index,
                    "line_item_id": line["line_item_id"], "refund_type": line["refund_type"],
                    "quantity": line["quantity"], "value_amount": line["value_amount"],
                    "value_currency": line["currency"],
                }
                for index, line in enumerate(lines)
            )
        for chunk in _chunks(rows):
            self.db.execute(pg_insert(PaymentRefundRaw).values(chunk))
        for chunk in _chunks(items):
            self.db.execute(pg_insert(PaymentRefundLineItemRaw).values(chunk))
        return len(rows)
