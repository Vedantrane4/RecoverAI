"""P4 brand policies (allowed actions, languages, support contact).

Revision ID: 0005_brand_policies
Revises: 0004_sessions
Create Date: P4
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_brand_policies"
down_revision: Union[str, None] = "0004_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "brand_policies",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("brand", sa.String(120), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("allowed_actions", sa.JSON, nullable=False),
        sa.Column("enabled_languages", sa.JSON, nullable=False),
        sa.Column("support_contact", sa.String(120), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_brand_policies"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE",
                                name="fk_brand_policies_tenant_id_tenants"),
        sa.UniqueConstraint("tenant_id", "brand", name="uq_brand_policies_tenant_brand"),
    )


def downgrade() -> None:
    op.drop_table("brand_policies")
