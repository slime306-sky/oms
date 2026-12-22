"""CRM owns customers: drop OMS customers; sales DARs keep CRM ids and lookup codes.

Dev-only data reset (agreed): existing sales DAR rows are deleted because their customers no
longer exist. Expenses linked to those DARs keep their text call_id; dar_entry_id becomes NULL.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0016_oms_crm_customers"
down_revision: str | None = "0015_oms_work_record_tms_task"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LEAD_TYPE = sa.Enum("NEW", "OLD", name="sales_lead_type", create_type=False)


def _timestamps() -> list[sa.Column]:
    return [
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
    ]


def upgrade() -> None:
    op.execute(
        "UPDATE expenses SET dar_entry_id = NULL WHERE dar_entry_id IN "
        "(SELECT id FROM dar_entries WHERE dar_type = 'SALES')"
    )
    op.drop_index(op.f("ix_dar_sales_entries_customer_id"), table_name="dar_sales_entries")
    op.drop_index(op.f("ix_dar_sales_entries_dar_entry_id"), table_name="dar_sales_entries")
    op.drop_index(op.f("ix_dar_sales_entries_lead_type"), table_name="dar_sales_entries")
    op.drop_table("dar_sales_entries")
    op.execute("DELETE FROM dar_entries WHERE dar_type = 'SALES'")
    op.drop_index(op.f("ix_customers_name"), table_name="customers")
    op.drop_table("customers")

    op.create_table(
        "dar_sales_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dar_entry_id", sa.Uuid(), nullable=False),
        sa.Column("lead_type", _LEAD_TYPE, nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("crm_inquiry_id", sa.Uuid(), nullable=True),
        sa.Column("crm_inquiry_no", sa.String(length=20), nullable=True),
        sa.Column("crm_activity_id", sa.Uuid(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("channel", sa.String(length=80), nullable=False),
        sa.Column("execution_status", sa.String(length=20), nullable=False),
        sa.Column("type_code", sa.String(length=80), nullable=True),
        sa.Column("location_code", sa.String(length=80), nullable=True),
        sa.Column("category_code", sa.String(length=80), nullable=True),
        sa.Column("activity_code", sa.String(length=80), nullable=False),
        sa.Column("followup_action_code", sa.String(length=80), nullable=True),
        sa.Column("response_code", sa.String(length=80), nullable=False),
        sa.Column("source_code", sa.String(length=80), nullable=True),
        sa.Column("application_type_code", sa.String(length=80), nullable=True),
        sa.Column("followup_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("requirement", sa.Text(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["dar_entry_id"], ["dar_entries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        op.f("ix_dar_sales_entries_dar_entry_id"), "dar_sales_entries", ["dar_entry_id"],
        unique=True,
    )
    op.create_index(op.f("ix_dar_sales_entries_lead_type"), "dar_sales_entries", ["lead_type"])
    op.create_index(
        op.f("ix_dar_sales_entries_customer_id"), "dar_sales_entries", ["customer_id"]
    )
    op.create_index(
        op.f("ix_dar_sales_entries_crm_inquiry_id"), "dar_sales_entries", ["crm_inquiry_id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_dar_sales_entries_crm_inquiry_id"), table_name="dar_sales_entries")
    op.drop_index(op.f("ix_dar_sales_entries_customer_id"), table_name="dar_sales_entries")
    op.drop_index(op.f("ix_dar_sales_entries_lead_type"), table_name="dar_sales_entries")
    op.drop_index(op.f("ix_dar_sales_entries_dar_entry_id"), table_name="dar_sales_entries")
    op.drop_table("dar_sales_entries")
    op.execute("DELETE FROM dar_entries WHERE dar_type = 'SALES'")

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
        *_timestamps(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_customers_name"), "customers", ["name"], unique=False)
    op.create_table(
        "dar_sales_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dar_entry_id", sa.Uuid(), nullable=False),
        sa.Column("lead_type", _LEAD_TYPE, nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=True),
        sa.Column("sales_type", sa.String(length=100), nullable=True),
        sa.Column("activity", sa.Text(), nullable=False),
        sa.Column("followup_action", sa.Text(), nullable=True),
        sa.Column("response", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=100), nullable=True),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("requirement", sa.Text(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dar_entry_id"], ["dar_entries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_dar_sales_entries_dar_entry_id"), "dar_sales_entries", ["dar_entry_id"],
        unique=True,
    )
    op.create_index(op.f("ix_dar_sales_entries_lead_type"), "dar_sales_entries", ["lead_type"])
    op.create_index(
        op.f("ix_dar_sales_entries_customer_id"), "dar_sales_entries", ["customer_id"]
    )
