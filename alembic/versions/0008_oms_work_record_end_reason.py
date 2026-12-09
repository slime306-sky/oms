"""Add end_reason column to work_records."""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008_oms_work_record_end_reason"
down_revision: Union[str, None] = "0007_oms_work_record_settings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("work_records", sa.Column("end_reason", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("work_records", "end_reason")
