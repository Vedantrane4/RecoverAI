"""P1 ingestion: tenants, ndr_events, conversations, rate_reservations, ops_alerts.

Revision ID: 0002_ingestion
Revises: 0001_baseline
Create Date: P1
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_ingestion"
down_revision: Union[str, None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("key_ref", sa.String(64), nullable=False),
        sa.Column("key_fingerprint", sa.String(64), nullable=False),
        sa.Column("webhook_token_hash", sa.String(64), nullable=True),
        sa.Column("created_at", TZ, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_tenants"),
        sa.UniqueConstraint("name", name="uq_tenants_name"),
        sa.UniqueConstraint("key_fingerprint", name="uq_tenants_key_fingerprint"),
        sa.UniqueConstraint("webhook_token_hash", name="uq_tenants_webhook_token_hash"),
    )
    op.create_table(
        "ndr_events",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("ndr_id", sa.String(64), nullable=False),
        sa.Column("awb", sa.String(64), nullable=False),
        sa.Column("brand", sa.String(120), nullable=True),
        sa.Column("reason_code", sa.String(64), nullable=False),
        sa.Column("attempt_no", sa.Integer, nullable=True),
        sa.Column("attempted_at", TZ, nullable=True),
        sa.Column("payment_mode", sa.String(32), nullable=True),
        sa.Column("preferred_language", sa.String(16), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("first_source", sa.String(16), nullable=False),
        sa.Column("first_seen_at", TZ, nullable=False),
        sa.Column("last_seen_at", TZ, nullable=False),
        sa.Column("protected_customer", sa.JSON, nullable=False),
        sa.Column("protected_address", sa.JSON, nullable=False),
        sa.Column("protected_courier_remark", sa.String(500), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_ndr_events"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE",
                                name="fk_ndr_events_tenant_id_tenants"),
        sa.UniqueConstraint("tenant_id", "ndr_id", name="uq_ndr_events_tenant_ndr"),
    )
    op.create_index("ix_ndr_events_tenant_awb", "ndr_events", ["tenant_id", "awb"])
    op.create_table(
        "conversations",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("ndr_event_id", sa.String(32), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("language", sa.String(16), nullable=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_conversations"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE",
                                name="fk_conversations_tenant_id_tenants"),
        sa.ForeignKeyConstraint(["ndr_event_id"], ["ndr_events.id"], ondelete="CASCADE",
                                name="fk_conversations_ndr_event_id_ndr_events"),
        sa.UniqueConstraint("ndr_event_id", name="uq_conversations_ndr_event"),
    )
    op.create_index("ix_conversations_tenant_id", "conversations", ["tenant_id"])
    op.create_table(
        "rate_reservations",
        sa.Column("id", sa.Integer, autoincrement=True, nullable=False),
        sa.Column("key_fingerprint", sa.String(64), nullable=False),
        sa.Column("reserved_at", TZ, nullable=False),
        sa.Column("priority", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_rate_reservations"),
    )
    op.create_index("ix_rate_reservations_key_at", "rate_reservations", ["key_fingerprint", "reserved_at"])
    op.create_table(
        "ops_alerts",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=True),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("detail", sa.JSON, nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_ops_alerts"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE",
                                name="fk_ops_alerts_tenant_id_tenants"),
    )


def downgrade() -> None:
    op.drop_table("ops_alerts")
    op.drop_index("ix_rate_reservations_key_at", table_name="rate_reservations")
    op.drop_table("rate_reservations")
    op.drop_index("ix_conversations_tenant_id", table_name="conversations")
    op.drop_table("conversations")
    op.drop_index("ix_ndr_events_tenant_awb", table_name="ndr_events")
    op.drop_table("ndr_events")
    op.drop_table("tenants")
