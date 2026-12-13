"""Store the observed Allegro fulfillment status.

Revision ID: 20261212_0025
Revises: 20261203_0024
"""
from alembic import op
import sqlalchemy as sa

revision = "20261212_0025"
down_revision = "20261203_0024"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("orders_raw", sa.Column("fulfillment_status", sa.String(64), nullable=True))
    op.add_column("orders_raw", sa.Column("fulfillment_status_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("orders_raw", "fulfillment_status_at")
    op.drop_column("orders_raw", "fulfillment_status")
