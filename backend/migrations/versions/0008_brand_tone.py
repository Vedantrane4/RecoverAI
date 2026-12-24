"""P7 brand tone (friendly | formal).

Revision ID: 0008_brand_tone
Revises: 0007_operators
Create Date: P7
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008_brand_tone"
down_revision: Union[str, None] = "0007_operators"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("brand_policies") as batch:
        batch.add_column(sa.Column("tone", sa.String(16), nullable=False, server_default="friendly"))


def downgrade() -> None:
    with op.batch_alter_table("brand_policies") as batch:
        batch.drop_column("tone")
