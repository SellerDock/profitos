"""Add sales channels (Empik, Shopify) to accounts.

Revision ID: 20261230_0027
Revises: 20261212_0026
"""
from alembic import op
import sqlalchemy as sa

revision = "20261230_0027"
down_revision = "20261212_0026"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("accounts", sa.Column("channel", sa.String(16), nullable=False, server_default="allegro"))
    op.add_column("accounts", sa.Column("external_account_id", sa.String(128), nullable=True))
    op.add_column("accounts", sa.Column("api_credentials", sa.Text(), nullable=True))
    op.create_unique_constraint(
        "uq_accounts_tenant_channel_external", "accounts",
        ["tenant_id", "channel", "external_account_id"],
    )
    # An old fetched_at on purpose: the Allegro label refresh uses MAX(fetched_at),
    # so a current date would suppress it for a week.
    op.execute(
        "INSERT INTO billing_type_labels (type_id, name_pl, fetched_at) VALUES "
        "('EMPIK_COMMISSION', 'Prowizja Empik', '1970-01-01'), "
        "('SHOPIFY_PAYMENTS_FEE', 'Opłata Shopify Payments', '1970-01-01') "
        "ON CONFLICT (type_id) DO NOTHING"
    )


def downgrade():
    # Older code treats every account as Allegro: mark the other channels
    # disconnected. Their imported data stays.
    op.execute(
        "UPDATE accounts SET access_token = NULL, refresh_token = NULL, token_expires_at = NULL "
        "WHERE channel <> 'allegro'"
    )
    op.execute("DELETE FROM billing_type_labels WHERE type_id IN ('EMPIK_COMMISSION', 'SHOPIFY_PAYMENTS_FEE')")
    op.drop_constraint("uq_accounts_tenant_channel_external", "accounts", type_="unique")
    op.drop_column("accounts", "api_credentials")
    op.drop_column("accounts", "external_account_id")
    op.drop_column("accounts", "channel")
