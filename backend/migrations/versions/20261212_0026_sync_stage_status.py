"""Track synchronization stage successes and errors.

Revision ID: 20261212_0026
Revises: 20261212_0025
"""
from alembic import op
import sqlalchemy as sa

revision = "20261212_0026"
down_revision = "20261212_0025"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sync_stage_status",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("last_success_at", sa.DateTime(), nullable=True),
        sa.Column("last_error_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.UniqueConstraint("tenant_id", "account_id", "stage", name="uq_sync_stage_status"),
    )
    op.create_index("ix_sync_stage_status_tenant_id", "sync_stage_status", ["tenant_id"])
    op.create_index("ix_sync_stage_status_account_id", "sync_stage_status", ["account_id"])


def downgrade():
    op.drop_table("sync_stage_status")
