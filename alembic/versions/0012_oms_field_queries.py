"""Add field_query, field_query_history, and lookup_option tables."""
import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012_oms_field_queries"
down_revision: Union[str, None] = "0011_oms_expense_reviewer_no_fk"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    category_enum = sa.Enum(
        "TRANSPORTATION",
        "GENERAL",
        "EXPENSE",
        "EQUIPMENT",
        name="field_query_category",
    )
    status_enum = sa.Enum(
        "IN_REVIEW",
        "IN_PROGRESS",
        "RESOLVED",
        "REJECTED",
        name="field_query_status",
    )
    lookup_group_enum = sa.Enum(
        "MODE",
        "EXPENSE_TYPE",
        name="lookup_option_group",
    )
    if bind.dialect.name == "postgresql":
        category_enum.create(bind, checkfirst=True)
        status_enum.create(bind, checkfirst=True)
        lookup_group_enum.create(bind, checkfirst=True)

    category_col_enum = sa.Enum(
        "TRANSPORTATION",
        "GENERAL",
        "EXPENSE",
        "EQUIPMENT",
        name="field_query_category",
        create_type=False,
    )
    status_col_enum = sa.Enum(
        "IN_REVIEW",
        "IN_PROGRESS",
        "RESOLVED",
        "REJECTED",
        name="field_query_status",
        create_type=False,
    )
    lookup_group_col_enum = sa.Enum(
        "MODE",
        "EXPENSE_TYPE",
        name="lookup_option_group",
        create_type=False,
    )

    op.create_table(
        "field_query",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("query_number", sa.String(length=50), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("category", category_col_enum, nullable=False),
        sa.Column("status", status_col_enum, nullable=False, server_default="IN_REVIEW"),
        sa.Column("assigned_to", sa.Uuid(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(["user_id"], ["employees.user_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assigned_to"], ["employees.user_id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_by"], ["employees.user_id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("query_number"),
    )
    op.create_index(op.f("ix_field_query_query_number"), "field_query", ["query_number"], unique=True)
    op.create_index(op.f("ix_field_query_user_id"), "field_query", ["user_id"], unique=False)
    op.create_index(op.f("ix_field_query_category"), "field_query", ["category"], unique=False)
    op.create_index(op.f("ix_field_query_status"), "field_query", ["status"], unique=False)
    op.create_index(op.f("ix_field_query_assigned_to"), "field_query", ["assigned_to"], unique=False)

    op.create_table(
        "field_query_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("query_id", sa.Uuid(), nullable=False),
        sa.Column("old_status", status_col_enum, nullable=True),
        sa.Column("new_status", status_col_enum, nullable=False),
        sa.Column("changed_by", sa.Uuid(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["query_id"], ["field_query.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["changed_by"], ["employees.user_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_field_query_history_query_id"),
        "field_query_history",
        ["query_id"],
        unique=False,
    )

    op.create_table(
        "lookup_option",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group", lookup_group_col_enum, nullable=False),
        sa.Column("label", sa.String(length=255), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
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
        sa.UniqueConstraint("group", "label", name="uq_lookup_option_group_label"),
    )
    op.create_index(op.f("ix_lookup_option_group"), "lookup_option", ["group"], unique=False)

    lookup_table = sa.table(
        "lookup_option",
        sa.column("id", sa.Uuid()),
        sa.column("group", sa.Enum("MODE", "EXPENSE_TYPE", name="lookup_option_group")),
        sa.column("label", sa.String()),
        sa.column("active", sa.Boolean()),
    )
    op.bulk_insert(
        lookup_table,
        [
            {"id": uuid.uuid4(), "group": "MODE", "label": "Public transport", "active": True},
            {"id": uuid.uuid4(), "group": "MODE", "label": "Company transport", "active": True},
            {"id": uuid.uuid4(), "group": "EXPENSE_TYPE", "label": "Pending reimbursement", "active": True},
            {"id": uuid.uuid4(), "group": "EXPENSE_TYPE", "label": "Daily allowance increase", "active": True},
            {"id": uuid.uuid4(), "group": "EXPENSE_TYPE", "label": "Advance for field work", "active": True},
        ],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_lookup_option_group"), table_name="lookup_option")
    op.drop_table("lookup_option")

    op.drop_index(op.f("ix_field_query_history_query_id"), table_name="field_query_history")
    op.drop_table("field_query_history")

    op.drop_index(op.f("ix_field_query_assigned_to"), table_name="field_query")
    op.drop_index(op.f("ix_field_query_status"), table_name="field_query")
    op.drop_index(op.f("ix_field_query_category"), table_name="field_query")
    op.drop_index(op.f("ix_field_query_user_id"), table_name="field_query")
    op.drop_index(op.f("ix_field_query_query_number"), table_name="field_query")
    op.drop_table("field_query")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        sa.Enum("MODE", "EXPENSE_TYPE", name="lookup_option_group").drop(bind, checkfirst=True)
        sa.Enum("IN_REVIEW", "IN_PROGRESS", "RESOLVED", "REJECTED", name="field_query_status").drop(
            bind, checkfirst=True
        )
        sa.Enum("TRANSPORTATION", "GENERAL", "EXPENSE", "EQUIPMENT", name="field_query_category").drop(
            bind, checkfirst=True
        )
