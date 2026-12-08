"""Add customers and DAR (daily activity recorder) tables."""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_oms_dar_and_customers"
down_revision: Union[str, None] = "0004_oms_categories"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("contact_person", sa.String(length=255), nullable=True),
        sa.Column("area", sa.String(length=255), nullable=True),
        sa.Column("village_city", sa.String(length=255), nullable=True),
        sa.Column("contact_details", sa.String(length=255), nullable=True),
        sa.Column("site_address", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=100), nullable=True),
        sa.Column("category", sa.String(length=100), nullable=True),
        sa.Column("customer_type", sa.String(length=100), nullable=True),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("requirement", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_customers_name"), "customers", ["name"], unique=False)

    op.create_table(
        "dar_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("custom_id", sa.String(length=100), nullable=False),
        sa.Column("sr_no", sa.Integer(), nullable=False),
        sa.Column("activity_date", sa.Date(), nullable=False),
        sa.Column("reporty_id", sa.Uuid(), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=False),
        sa.Column("dar_type", sa.Enum("SALES", "TASK", name="dar_type"), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column("activity_time", sa.Time(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["department_id"], ["departments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reporty_id"], ["employees.user_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reporty_id", "activity_date", "sr_no", name="uq_dar_entries_reporty_date_sr_no"),
    )
    op.create_index(op.f("ix_dar_entries_activity_date"), "dar_entries", ["activity_date"], unique=False)
    op.create_index(op.f("ix_dar_entries_custom_id"), "dar_entries", ["custom_id"], unique=True)
    op.create_index(op.f("ix_dar_entries_dar_type"), "dar_entries", ["dar_type"], unique=False)
    op.create_index(op.f("ix_dar_entries_department_id"), "dar_entries", ["department_id"], unique=False)
    op.create_index(op.f("ix_dar_entries_reporty_id"), "dar_entries", ["reporty_id"], unique=False)

    op.create_table(
        "dar_sales_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dar_entry_id", sa.Uuid(), nullable=False),
        sa.Column("lead_type", sa.Enum("NEW", "OLD", name="sales_lead_type"), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=True),
        sa.Column("sales_type", sa.String(length=100), nullable=True),
        sa.Column("activity", sa.Text(), nullable=False),
        sa.Column("followup_action", sa.Text(), nullable=True),
        sa.Column("response", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=100), nullable=True),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("requirement", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dar_entry_id"], ["dar_entries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_dar_sales_entries_customer_id"), "dar_sales_entries", ["customer_id"], unique=False)
    op.create_index(op.f("ix_dar_sales_entries_dar_entry_id"), "dar_sales_entries", ["dar_entry_id"], unique=True)
    op.create_index(op.f("ix_dar_sales_entries_lead_type"), "dar_sales_entries", ["lead_type"], unique=False)

    op.create_table(
        "dar_task_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dar_entry_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.String(length=100), nullable=True),
        sa.Column("activity_form", sa.JSON(), nullable=True),
        sa.Column("lock_in_recorder", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["dar_entry_id"], ["dar_entries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_dar_task_entries_dar_entry_id"), "dar_task_entries", ["dar_entry_id"], unique=True)
    op.create_index(op.f("ix_dar_task_entries_task_id"), "dar_task_entries", ["task_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_dar_task_entries_task_id"), table_name="dar_task_entries")
    op.drop_index(op.f("ix_dar_task_entries_dar_entry_id"), table_name="dar_task_entries")
    op.drop_table("dar_task_entries")

    op.drop_index(op.f("ix_dar_sales_entries_lead_type"), table_name="dar_sales_entries")
    op.drop_index(op.f("ix_dar_sales_entries_dar_entry_id"), table_name="dar_sales_entries")
    op.drop_index(op.f("ix_dar_sales_entries_customer_id"), table_name="dar_sales_entries")
    op.drop_table("dar_sales_entries")

    op.drop_index(op.f("ix_dar_entries_reporty_id"), table_name="dar_entries")
    op.drop_index(op.f("ix_dar_entries_department_id"), table_name="dar_entries")
    op.drop_index(op.f("ix_dar_entries_dar_type"), table_name="dar_entries")
    op.drop_index(op.f("ix_dar_entries_custom_id"), table_name="dar_entries")
    op.drop_index(op.f("ix_dar_entries_activity_date"), table_name="dar_entries")
    op.drop_table("dar_entries")

    op.drop_index(op.f("ix_customers_name"), table_name="customers")
    op.drop_table("customers")
