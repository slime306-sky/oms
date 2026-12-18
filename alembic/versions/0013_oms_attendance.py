"""Add attendance_records, attendance_holidays, and attendance_settings tables."""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0013_oms_attendance"
down_revision: Union[str, None] = "0012_oms_field_queries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    attendance_status_enum = sa.Enum(
        "P",
        "L",
        "A",
        "SUN",
        "HLD",
        "EWS",
        "EWH",
        "HDL",
        "HAD",
        name="attendance_status",
    )
    verification_method_enum = sa.Enum(
        "FACE",
        "ADMIN_OVERRIDE",
        name="attendance_verification_method",
    )
    if bind.dialect.name == "postgresql":
        attendance_status_enum.create(bind, checkfirst=True)
        verification_method_enum.create(bind, checkfirst=True)

    status_col_enum = sa.Enum(
        "P",
        "L",
        "A",
        "SUN",
        "HLD",
        "EWS",
        "EWH",
        "HDL",
        "HAD",
        name="attendance_status",
        create_type=False,
    )
    method_col_enum = sa.Enum(
        "FACE",
        "ADMIN_OVERRIDE",
        name="attendance_verification_method",
        create_type=False,
    )

    op.create_table(
        "attendance_records",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "employee_id",
            sa.Uuid(),
            sa.ForeignKey("employees.user_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("attendance_date", sa.Date(), nullable=False),
        sa.Column("status", status_col_enum, nullable=False),
        sa.Column("punch_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("punch_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worked_minutes", sa.Integer(), nullable=True),
        sa.Column("in_latitude", sa.Float(), nullable=True),
        sa.Column("in_longitude", sa.Float(), nullable=True),
        sa.Column("out_latitude", sa.Float(), nullable=True),
        sa.Column("out_longitude", sa.Float(), nullable=True),
        sa.Column("in_verified_by", method_col_enum, nullable=True),
        sa.Column("out_verified_by", method_col_enum, nullable=True),
        sa.Column("in_verification_jti", sa.String(length=128), nullable=True),
        sa.Column("out_verification_jti", sa.String(length=128), nullable=True),
        sa.Column(
            "is_auto_derived",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("override_by", sa.Uuid(), nullable=True),
        sa.Column("override_reason", sa.Text(), nullable=True),
        sa.Column("overridden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "employee_id",
            "attendance_date",
            name="uq_attendance_records_employee_date",
        ),
        sa.UniqueConstraint("in_verification_jti", name="uq_attendance_in_jti"),
        sa.UniqueConstraint("out_verification_jti", name="uq_attendance_out_jti"),
    )
    op.create_index("ix_attendance_records_employee_id", "attendance_records", ["employee_id"])
    op.create_index("ix_attendance_records_attendance_date", "attendance_records", ["attendance_date"])
    op.create_index("ix_attendance_records_status", "attendance_records", ["status"])

    op.create_table(
        "attendance_holidays",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("holiday_date", sa.Date(), nullable=False, unique=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
    )
    op.create_index("ix_attendance_holidays_holiday_date", "attendance_holidays", ["holiday_date"])

    op.create_table(
        "attendance_settings",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("full_day_hours", sa.Float(), nullable=False, server_default=sa.text("8.0")),
        sa.Column("half_day_hours", sa.Float(), nullable=False, server_default=sa.text("4.0")),
        sa.Column(
            "timezone",
            sa.String(length=64),
            nullable=False,
            server_default=sa.text("'Asia/Kolkata'"),
        ),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("attendance_settings")
    op.drop_index("ix_attendance_holidays_holiday_date", table_name="attendance_holidays")
    op.drop_table("attendance_holidays")
    op.drop_index("ix_attendance_records_status", table_name="attendance_records")
    op.drop_index("ix_attendance_records_attendance_date", table_name="attendance_records")
    op.drop_index("ix_attendance_records_employee_id", table_name="attendance_records")
    op.drop_table("attendance_records")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        sa.Enum(name="attendance_verification_method").drop(bind, checkfirst=True)
        sa.Enum(name="attendance_status").drop(bind, checkfirst=True)
