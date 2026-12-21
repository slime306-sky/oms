from enum import Enum

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import relationship
from sqlalchemy.types import Uuid

from os_oms.model.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ExpenseStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Expense(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "expenses"

    # Optional link to a DAR entry
    dar_entry_id = Column(
        Uuid,
        ForeignKey("dar_entries.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    call_id = Column(String(100), nullable=True, index=True)
    expense_date = Column(Date, nullable=False, index=True)
    reporty_id = Column(
        Uuid,
        ForeignKey("employees.user_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    department_id = Column(
        Integer,
        ForeignKey("departments.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    # CALL section
    location = Column(String(255), nullable=True)
    activity = Column(Text, nullable=True)
    call_name = Column(String(255), nullable=True)
    area = Column(String(255), nullable=True)
    city = Column(String(255), nullable=True)

    # BILL section
    bill_number = Column(String(100), nullable=True)
    bill_notes = Column(Text, nullable=True)

    # MODE OF TRAVEL section
    self_drive_kms = Column(Numeric(10, 2), nullable=False, default=0, server_default="0")
    self_drive_fare = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    train_fare = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    bus_fare = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    auto_fare = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    taxi_fare = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")

    # Other & Totals
    outside_stay = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    misc_expense = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    total = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    da_amount = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    grand_total = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    advance_amount = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    net_payable = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")

    # Authorship. created_by is empty only on expenses that predate these columns.
    created_by = Column(Uuid, nullable=True)
    updated_by = Column(Uuid, nullable=True)
    # Goes up with every change, so that a review applies to exactly what was reviewed.
    version = Column(Integer, nullable=False, default=1, server_default="1")

    # Approval workflow
    status = Column(
        SQLEnum(ExpenseStatus, name="expense_status"),
        nullable=False,
        default=ExpenseStatus.PENDING,
        server_default="PENDING",
        index=True,
    )
    reviewed_by = Column(
        Uuid,
        nullable=True,
        index=True,
    )
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    review_comment = Column(Text, nullable=True)

    dar_entry = relationship("DarEntry")
    reporty = relationship("Employee", foreign_keys=[reporty_id])
    department = relationship("Department")
    attachments = relationship(
        "ExpenseAttachment",
        back_populates="expense",
        cascade="all, delete-orphan",
        order_by="ExpenseAttachment.created_at",
    )


class ExpenseAttachment(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "expense_attachments"

    expense_id = Column(
        Uuid,
        ForeignKey("expenses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_name = Column(String(255), nullable=False)
    content_type = Column(String(120), nullable=False)
    file_size = Column(Integer, nullable=False)
    storage_path = Column(String(500), nullable=False)
    uploaded_by = Column(
        Uuid,
        nullable=True,
    )

    expense = relationship("Expense", back_populates="attachments")
