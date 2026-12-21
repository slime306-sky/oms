"""Add tms_task_id to work_records and drop is_tms_user from employees."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015_oms_work_record_tms_task"
down_revision: str | None = "0014_oms_integrity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("work_records", sa.Column("tms_task_id", sa.Integer(), nullable=True))
    op.create_index("ix_work_records_tms_task_id", "work_records", ["tms_task_id"])
    op.drop_column("employees", "is_tms_user")


def downgrade() -> None:
    op.add_column(
        "employees",
        sa.Column("is_tms_user", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.drop_index("ix_work_records_tms_task_id", table_name="work_records")
    op.drop_column("work_records", "tms_task_id")
