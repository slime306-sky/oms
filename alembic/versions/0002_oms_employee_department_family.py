"""Add employees, departments, employee_departments, and family_members tables."""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_oms_employee_dept_family"
down_revision: Union[str, None] = "0001_oms_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "departments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_departments_id"), "departments", ["id"], unique=False)
    op.create_index(op.f("ix_departments_name"), "departments", ["name"], unique=True)

    op.create_table(
        "employees",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.String(), nullable=True),
        sa.Column("interview_date", sa.DateTime(), nullable=True),
        sa.Column("first_name", sa.String(length=255), nullable=False),
        sa.Column("middle_name", sa.String(length=255), nullable=True),
        sa.Column("last_name", sa.String(length=255), nullable=False),
        sa.Column(
            "gender",
            sa.Enum("MALE", "FEMALE", "OTHER", name="gender"),
            nullable=True,
        ),
        sa.Column("contact_no", sa.String(length=15), nullable=True),
        sa.Column("alt_contact_no", sa.String(length=15), nullable=True),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column("pan", sa.String(), nullable=True),
        sa.Column("aadhar", sa.String(), nullable=True),
        sa.Column("current_address", sa.Text(), nullable=True),
        sa.Column("permanent_address", sa.Text(), nullable=True),
        sa.Column("bank_name", sa.String(), nullable=True),
        sa.Column("bank_account_no", sa.String(), nullable=True),
        sa.Column("bank_ifsc", sa.String(), nullable=True),
        sa.Column("qualifications", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column("passout_year", sa.Integer(), nullable=True),
        sa.Column("experience_years", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("last_salary", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("skills", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column("designation", sa.String(length=100), nullable=True),
        sa.Column("location", sa.String(length=100), nullable=True),
        sa.Column("date_of_joining", sa.Date(), nullable=True),
        sa.Column("date_of_leaving", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_tms_user", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_index(op.f("ix_employees_employee_id"), "employees", ["employee_id"], unique=True)

    op.create_table(
        "employee_departments",
        sa.Column("employee_user_id", sa.Uuid(), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["department_id"], ["departments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["employee_user_id"], ["employees.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("employee_user_id", "department_id"),
    )

    op.create_table(
        "family_members",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("employee_user_id", sa.Uuid(), nullable=False),
        sa.Column("member_name", sa.String(length=150), nullable=True),
        sa.Column("relation", sa.String(length=50), nullable=True),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column("age", sa.Integer(), nullable=True),
        sa.Column("occupation", sa.String(length=100), nullable=True),
        sa.ForeignKeyConstraint(["employee_user_id"], ["employees.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_family_members_employee_user_id"),
        "family_members",
        ["employee_user_id"],
        unique=False,
    )
    op.create_index(op.f("ix_family_members_id"), "family_members", ["id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_family_members_id"), table_name="family_members")
    op.drop_index(op.f("ix_family_members_employee_user_id"), table_name="family_members")
    op.drop_table("family_members")
    op.drop_table("employee_departments")
    op.drop_index(op.f("ix_employees_employee_id"), table_name="employees")
    op.drop_table("employees")
    op.drop_index(op.f("ix_departments_name"), table_name="departments")
    op.drop_index(op.f("ix_departments_id"), table_name="departments")
    op.drop_table("departments")
    sa.Enum("MALE", "FEMALE", "OTHER", name="gender").drop(op.get_bind(), checkfirst=True)
