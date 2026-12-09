"""Add work_mode column (on_site / wfh) to work_records."""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009_oms_work_record_work_mode"
down_revision: Union[str, None] = "0008_oms_work_record_end_reason"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    work_mode_enum = sa.Enum("ON_SITE", "WFH", name="work_mode")
    if bind.dialect.name == "postgresql":
        work_mode_enum.create(bind, checkfirst=True)
    op.add_column(
        "work_records",
        sa.Column(
            "work_mode",
            work_mode_enum,
            nullable=False,
            server_default="ON_SITE",
        ),
    )


def downgrade() -> None:
    op.drop_column("work_records", "work_mode")
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        sa.Enum("ON_SITE", "WFH", name="work_mode").drop(bind, checkfirst=True)
