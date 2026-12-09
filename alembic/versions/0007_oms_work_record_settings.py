"""Add global work_record_settings table for work verification reminders."""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_oms_work_record_settings"
down_revision: Union[str, None] = "0006_oms_work_records"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "work_record_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("reminder_interval_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("verification_ttl_minutes", sa.Integer(), nullable=False, server_default="15"),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("work_record_settings")
