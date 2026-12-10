"""Allow non-employee ACM reviewers (e.g. bootstrap admin) on expenses."""
from typing import Sequence, Union

from alembic import op

revision: str = "0011_oms_expense_reviewer_no_fk"
down_revision: Union[str, None] = "0010_oms_expenses"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE expenses DROP CONSTRAINT IF EXISTS expenses_reviewed_by_fkey")
        op.execute(
            "ALTER TABLE expense_attachments DROP CONSTRAINT IF EXISTS expense_attachments_uploaded_by_fkey"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.create_foreign_key(
            "expenses_reviewed_by_fkey",
            "expenses",
            "employees",
            ["reviewed_by"],
            ["user_id"],
            ondelete="SET NULL",
        )
        op.create_foreign_key(
            "expense_attachments_uploaded_by_fkey",
            "expense_attachments",
            "employees",
            ["uploaded_by"],
            ["user_id"],
            ondelete="SET NULL",
        )
