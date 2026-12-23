"""P5 durable jobs (reminder, handoff, TMS opt-out sync) and recipient opt-outs.

Revision ID: 0006_jobs_optouts
Revises: 0005_brand_policies
Create Date: P5
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_jobs_optouts"
down_revision: Union[str, None] = "0005_brand_policies"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("conversation_id", sa.String(32), nullable=False),
        sa.Column("job_type", sa.String(32), nullable=False),
        sa.Column("due_at", TZ, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("lease_owner", sa.String(80), nullable=True),
        sa.Column("lease_expires_at", TZ, nullable=True),
        sa.Column("result", sa.String(64), nullable=True),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("finished_at", TZ, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_jobs"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE", name="fk_jobs_tenant_id_tenants"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE",
                                name="fk_jobs_conversation_id_conversations"),
        sa.UniqueConstraint("conversation_id", "job_type", name="uq_jobs_conversation_type"),
    )
    op.create_index("ix_jobs_status_due", "jobs", ["status", "due_at"])
    op.create_table(
        "opt_outs",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("recipient_token", sa.String(64), nullable=False),
        sa.Column("source_conversation_id", sa.String(32), nullable=True),
        sa.Column("created_at", TZ, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_opt_outs"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE",
                                name="fk_opt_outs_tenant_id_tenants"),
        sa.UniqueConstraint("tenant_id", "recipient_token", name="uq_opt_outs_tenant_recipient"),
    )


def downgrade() -> None:
    op.drop_table("opt_outs")
    op.drop_index("ix_jobs_status_due", table_name="jobs")
    op.drop_table("jobs")
