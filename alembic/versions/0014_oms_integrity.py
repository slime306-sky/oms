"""Track expense authorship and versions; allow one active work record per employee."""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0014_oms_integrity"
down_revision: str | None = "0013_oms_attendance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTIVE_INDEX = "uq_work_records_one_active_per_employee"


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _close_overlapping_sessions() -> None:
    """Keep each employee's latest active session; end earlier ones when the next one began."""
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("LOCK TABLE work_records IN SHARE ROW EXCLUSIVE MODE")
    status_type = sa.Enum("ACTIVE", "COMPLETED", name="work_record_status", create_type=False)
    records = sa.table(
        "work_records",
        sa.column("id", sa.Uuid()),
        sa.column("employee_id", sa.Uuid()),
        sa.column("status", status_type),
        sa.column("clock_in_at", sa.DateTime(timezone=True)),
        sa.column("clock_out_at", sa.DateTime(timezone=True)),
        sa.column("duration_hours", sa.Integer()),
        sa.column("duration_minutes", sa.Integer()),
        sa.column("total_minutes", sa.Integer()),
        sa.column("end_reason", sa.String()),
        sa.column("active_verification_token_hash", sa.String()),
        sa.column("active_verification_expires_at", sa.DateTime(timezone=True)),
    )
    active = bind.execute(
        sa.select(records.c.id, records.c.employee_id, records.c.clock_in_at)
        .where(records.c.status == "ACTIVE")
        .order_by(records.c.employee_id, records.c.clock_in_at, records.c.id)
    ).all()
    for current, following in zip(active, active[1:], strict=False):
        if current.employee_id != following.employee_id:
            continue
        ended_at = _as_utc(following.clock_in_at)
        minutes = int((ended_at - _as_utc(current.clock_in_at)).total_seconds()) // 60
        bind.execute(
            records.update()
            .where(records.c.id == current.id)
            .values(
                status="COMPLETED",
                clock_out_at=ended_at,
                total_minutes=minutes,
                duration_hours=minutes // 60,
                duration_minutes=minutes % 60,
                end_reason="duplicate_active_session",
                active_verification_token_hash=None,
                active_verification_expires_at=None,
            )
        )


def upgrade() -> None:
    op.add_column("expenses", sa.Column("created_by", sa.Uuid(), nullable=True))
    op.add_column("expenses", sa.Column("updated_by", sa.Uuid(), nullable=True))
    op.add_column(
        "expenses", sa.Column("version", sa.Integer(), nullable=False, server_default="1")
    )
    op.add_column("work_records", sa.Column("time_correction_reason", sa.Text(), nullable=True))
    op.add_column("work_records", sa.Column("time_corrected_by", sa.Uuid(), nullable=True))

    _close_overlapping_sessions()
    op.create_index(
        _ACTIVE_INDEX,
        "work_records",
        ["employee_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
        sqlite_where=sa.text("status = 'ACTIVE'"),
    )


def downgrade() -> None:
    op.drop_index(_ACTIVE_INDEX, table_name="work_records")
    op.drop_column("work_records", "time_corrected_by")
    op.drop_column("work_records", "time_correction_reason")
    op.drop_column("expenses", "version")
    op.drop_column("expenses", "updated_by")
    op.drop_column("expenses", "created_by")
