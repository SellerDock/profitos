"""Store VAT information from Allegro billing entries.

Revision ID: 20261203_0024
Revises: 20261107_0023
"""
from alembic import op
import sqlalchemy as sa

revision = "20261203_0024"
down_revision = "20261107_0023"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("billing_raw", sa.Column("tax_percentage", sa.Numeric(5, 2), nullable=True))
    op.add_column("billing_raw", sa.Column("tax_annotation", sa.String(32), nullable=True))


def downgrade():
    op.drop_column("billing_raw", "tax_annotation")
    op.drop_column("billing_raw", "tax_percentage")
