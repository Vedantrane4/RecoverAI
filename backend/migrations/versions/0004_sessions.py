"""P3 sessions: chat_sessions; tenant kind/data_source/encrypted evaluator key; conversation draft.

Revision ID: 0004_sessions
Revises: 0003_operations
Create Date: P3
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_sessions"
down_revision: Union[str, None] = "0003_operations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    with op.batch_alter_table("tenants") as batch:
        batch.add_column(sa.Column("kind", sa.String(16), nullable=False, server_default="configured"))
        batch.add_column(sa.Column("data_source", sa.String(16), nullable=False, server_default="fake"))
        batch.add_column(sa.Column("key_ciphertext", sa.Text, nullable=True))
        batch.add_column(sa.Column("credential_expires_at", TZ, nullable=True))
        batch.alter_column("key_ref", existing_type=sa.String(64), nullable=True)
    with op.batch_alter_table("conversations") as batch:
        batch.add_column(sa.Column("draft", sa.JSON, nullable=True))
    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("conversation_id", sa.String(32), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("expires_at", TZ, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_chat_sessions"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE",
                                name="fk_chat_sessions_tenant_id_tenants"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE",
                                name="fk_chat_sessions_conversation_id_conversations"),
    )
    op.create_index("ix_chat_sessions_tenant_id", "chat_sessions", ["tenant_id"])
    op.create_index("ix_chat_sessions_conversation_id", "chat_sessions", ["conversation_id"])


def downgrade() -> None:
    op.drop_index("ix_chat_sessions_conversation_id", table_name="chat_sessions")
    op.drop_index("ix_chat_sessions_tenant_id", table_name="chat_sessions")
    op.drop_table("chat_sessions")
    with op.batch_alter_table("conversations") as batch:
        batch.drop_column("draft")
    with op.batch_alter_table("tenants") as batch:
        batch.alter_column("key_ref", existing_type=sa.String(64), nullable=False)
        batch.drop_column("credential_expires_at")
        batch.drop_column("key_ciphertext")
        batch.drop_column("data_source")
        batch.drop_column("kind")
