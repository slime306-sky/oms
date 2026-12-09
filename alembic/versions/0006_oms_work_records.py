"""Add single-table work_records table for work recorder."""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_oms_work_records"
down_revision: Union[str, None] = "0005_oms_dar_and_customers"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "work_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("session_no", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("ACTIVE", "COMPLETED", name="work_record_status"),
            nullable=False,
            server_default="ACTIVE",
        ),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("dar_entry_id", sa.Uuid(), nullable=True),
        sa.Column("clock_in_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("clock_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_hours", sa.Integer(), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=True),
        sa.Column("total_minutes", sa.Integer(), nullable=True),
        sa.Column(
            "verification_status",
            sa.Enum(
                "NOT_REQUESTED",
                "PENDING",
                "VERIFIED",
                "MISSED",
                name="work_verification_status",
            ),
            nullable=False,
            server_default="NOT_REQUESTED",
        ),
        sa.Column("active_verification_token_hash", sa.String(length=128), nullable=True),
        sa.Column("active_verification_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activity_checks", sa.JSON(), nullable=False),
        sa.Column("proof_attachments", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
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
        sa.ForeignKeyConstraint(["dar_entry_id"], ["dar_entries.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["employee_id"], ["employees.user_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "employee_id",
            "work_date",
            "session_no",
            name="uq_work_records_employee_date_session_no",
        ),
    )
    op.create_index(
        op.f("ix_work_records_active_verification_token_hash"),
        "work_records",
        ["active_verification_token_hash"],
        unique=False,
    )
    op.create_index(
        op.f("ix_work_records_clock_in_at"),
        "work_records",
        ["clock_in_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_work_records_dar_entry_id"),
        "work_records",
        ["dar_entry_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_work_records_employee_id"),
        "work_records",
        ["employee_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_work_records_status"),
        "work_records",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_work_records_verification_status"),
        "work_records",
        ["verification_status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_work_records_work_date"),
        "work_records",
        ["work_date"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_work_records_work_date"), table_name="work_records")
    op.drop_index(op.f("ix_work_records_verification_status"), table_name="work_records")
    op.drop_index(op.f("ix_work_records_status"), table_name="work_records")
    op.drop_index(op.f("ix_work_records_employee_id"), table_name="work_records")
    op.drop_index(op.f("ix_work_records_dar_entry_id"), table_name="work_records")
    op.drop_index(op.f("ix_work_records_clock_in_at"), table_name="work_records")
    op.drop_index(
        op.f("ix_work_records_active_verification_token_hash"), table_name="work_records"
    )
    op.drop_table("work_records")

    bind = op.get_bind()
    sa.Enum(name="work_verification_status").drop(bind, checkfirst=True)
    sa.Enum(name="work_record_status").drop(bind, checkfirst=True)
