"""Create expenses and expense_attachments tables."""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_oms_expenses"
down_revision: Union[str, None] = "0009_oms_work_record_work_mode"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        postgresql.ENUM("PENDING", "APPROVED", "REJECTED", name="expense_status").create(
            bind, checkfirst=True
        )
        expense_status_enum = postgresql.ENUM(
            "PENDING",
            "APPROVED",
            "REJECTED",
            name="expense_status",
            create_type=False,
        )
    else:
        expense_status_enum = sa.Enum("PENDING", "APPROVED", "REJECTED", name="expense_status")

    op.create_table(
        "expenses",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "dar_entry_id",
            sa.Uuid(),
            sa.ForeignKey("dar_entries.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("call_id", sa.String(length=100), nullable=True),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column(
            "reporty_id",
            sa.Uuid(),
            sa.ForeignKey("employees.user_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "department_id",
            sa.Integer(),
            sa.ForeignKey("departments.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column("activity", sa.Text(), nullable=True),
        sa.Column("call_name", sa.String(length=255), nullable=True),
        sa.Column("area", sa.String(length=255), nullable=True),
        sa.Column("city", sa.String(length=255), nullable=True),
        sa.Column("bill_number", sa.String(length=100), nullable=True),
        sa.Column("bill_notes", sa.Text(), nullable=True),
        sa.Column("self_drive_kms", sa.Numeric(10, 2), nullable=False, server_default="0"),
        sa.Column("self_drive_fare", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("train_fare", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("bus_fare", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("auto_fare", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("taxi_fare", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("outside_stay", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("misc_expense", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("total", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("da_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("grand_total", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("advance_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("net_payable", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column(
            "status",
            expense_status_enum,
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column(
            "reviewed_by",
            sa.Uuid(),
            sa.ForeignKey("employees.user_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_expenses_dar_entry_id", "expenses", ["dar_entry_id"])
    op.create_index("ix_expenses_call_id", "expenses", ["call_id"])
    op.create_index("ix_expenses_expense_date", "expenses", ["expense_date"])
    op.create_index("ix_expenses_reporty_id", "expenses", ["reporty_id"])
    op.create_index("ix_expenses_department_id", "expenses", ["department_id"])
    op.create_index("ix_expenses_status", "expenses", ["status"])
    op.create_index("ix_expenses_reviewed_by", "expenses", ["reviewed_by"])

    op.create_table(
        "expense_attachments",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "expense_id",
            sa.Uuid(),
            sa.ForeignKey("expenses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=120), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("storage_path", sa.String(length=500), nullable=False),
        sa.Column(
            "uploaded_by",
            sa.Uuid(),
            sa.ForeignKey("employees.user_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_expense_attachments_expense_id",
        "expense_attachments",
        ["expense_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_expense_attachments_expense_id", table_name="expense_attachments")
    op.drop_table("expense_attachments")

    op.drop_index("ix_expenses_reviewed_by", table_name="expenses")
    op.drop_index("ix_expenses_status", table_name="expenses")
    op.drop_index("ix_expenses_department_id", table_name="expenses")
    op.drop_index("ix_expenses_reporty_id", table_name="expenses")
    op.drop_index("ix_expenses_expense_date", table_name="expenses")
    op.drop_index("ix_expenses_call_id", table_name="expenses")
    op.drop_index("ix_expenses_dar_entry_id", table_name="expenses")
    op.drop_table("expenses")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        sa.Enum("PENDING", "APPROVED", "REJECTED", name="expense_status").drop(
            bind, checkfirst=True
        )
