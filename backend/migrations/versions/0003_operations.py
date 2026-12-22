"""P2 operation ledger: proposals, operations, timeline_events, messages; conversation owner/opt-out.

Revision ID: 0003_operations
Revises: 0002_ingestion
Create Date: P2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_operations"
down_revision: Union[str, None] = "0002_ingestion"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TZ = sa.DateTime(timezone=True)


def _fk(table: str, col: str, ref: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([col], [f"{ref}.id"], ondelete="CASCADE", name=f"fk_{table}_{col}_{ref}")


def upgrade() -> None:
    with op.batch_alter_table("conversations") as batch:
        batch.add_column(sa.Column("owner", sa.String(64), nullable=False, server_default="bot"))
        batch.add_column(sa.Column("opted_out", sa.Boolean, nullable=False, server_default=sa.false()))

    op.create_table(
        "proposals",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("conversation_id", sa.String(32), nullable=False),
        sa.Column("ndr_event_id", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("confirmed_at", TZ, nullable=True),
        sa.Column("confirmed_by", sa.String(64), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_proposals"),
        _fk("proposals", "tenant_id", "tenants"),
        _fk("proposals", "conversation_id", "conversations"),
        _fk("proposals", "ndr_event_id", "ndr_events"),
        sa.UniqueConstraint("conversation_id", "version", name="uq_proposals_conversation_version"),
    )
    op.create_table(
        "operations",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("ndr_event_id", sa.String(32), nullable=False),
        sa.Column("conversation_id", sa.String(32), nullable=False),
        sa.Column("proposal_id", sa.String(32), nullable=False),
        sa.Column("proposal_version", sa.Integer, nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("awb", sa.String(64), nullable=False),
        sa.Column("payload_bytes", sa.LargeBinary, nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("lease_owner", sa.String(80), nullable=True),
        sa.Column("lease_expires_at", TZ, nullable=True),
        sa.Column("dispatched_at", TZ, nullable=True),
        sa.Column("next_check_at", TZ, nullable=True),
        sa.Column("reconcile_checks", sa.Integer, nullable=False),
        sa.Column("pre_snapshot", sa.JSON, nullable=True),
        sa.Column("remote_evidence", sa.JSON, nullable=True),
        sa.Column("last_error", sa.String(64), nullable=True),
        sa.Column("review_reason", sa.String(64), nullable=True),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("updated_at", TZ, nullable=False),
        sa.Column("resolved_at", TZ, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_operations"),
        _fk("operations", "tenant_id", "tenants"),
        _fk("operations", "ndr_event_id", "ndr_events"),
        _fk("operations", "conversation_id", "conversations"),
        _fk("operations", "proposal_id", "proposals"),
        sa.UniqueConstraint("tenant_id", "ndr_event_id", "proposal_version", name="uq_operations_tenant_ndr_version"),
        sa.UniqueConstraint("proposal_id", name="uq_operations_proposal"),
    )
    op.create_index("ix_operations_status", "operations", ["status"])
    op.create_table(
        "timeline_events",
        sa.Column("id", sa.Integer, autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("conversation_id", sa.String(32), nullable=True),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("correlation_id", sa.String(80), nullable=True),
        sa.Column("data", sa.JSON, nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_timeline_events"),
        _fk("timeline_events", "tenant_id", "tenants"),
        _fk("timeline_events", "conversation_id", "conversations"),
        sa.UniqueConstraint("correlation_id", "event_type", name="uq_timeline_correlation_type"),
    )
    op.create_index("ix_timeline_events_tenant_id", "timeline_events", ["tenant_id"])
    op.create_index("ix_timeline_events_conversation", "timeline_events", ["conversation_id", "id"])
    op.create_table(
        "messages",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("conversation_id", sa.String(32), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("sender", sa.String(64), nullable=False),
        sa.Column("send_id", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(48), nullable=False),
        sa.Column("language", sa.String(16), nullable=True),
        sa.Column("protected_text", sa.Text, nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_messages"),
        _fk("messages", "tenant_id", "tenants"),
        _fk("messages", "conversation_id", "conversations"),
        sa.UniqueConstraint("conversation_id", "send_id", name="uq_messages_conversation_send"),
    )
    op.create_index("ix_messages_conversation_created", "messages", ["conversation_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_messages_conversation_created", table_name="messages")
    op.drop_table("messages")
    op.drop_index("ix_timeline_events_conversation", table_name="timeline_events")
    op.drop_index("ix_timeline_events_tenant_id", table_name="timeline_events")
    op.drop_table("timeline_events")
    op.drop_index("ix_operations_status", table_name="operations")
    op.drop_table("operations")
    op.drop_table("proposals")
    with op.batch_alter_table("conversations") as batch:
        batch.drop_column("opted_out")
        batch.drop_column("owner")
