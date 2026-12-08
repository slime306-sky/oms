from enum import Enum

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import relationship
from sqlalchemy.types import Uuid

from os_oms.model.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class DarType(str, Enum):
    SALES = "sales"
    TASK = "task"


class SalesLeadType(str, Enum):
    NEW = "new"
    OLD = "old"


class DarEntry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "dar_entries"
    __table_args__ = (
        UniqueConstraint(
            "reporty_id",
            "activity_date",
            "sr_no",
            name="uq_dar_entries_reporty_date_sr_no",
        ),
    )

    custom_id = Column(String(100), unique=True, nullable=False, index=True)
    sr_no = Column(Integer, nullable=False)
    activity_date = Column(Date, nullable=False, index=True)
    reporty_id = Column(
        Uuid,
        ForeignKey("employees.user_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    department_id = Column(
        Integer,
        ForeignKey("departments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    dar_type = Column(SQLEnum(DarType, name="dar_type"), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    location = Column(String(255), nullable=True)
    activity_time = Column(Time, nullable=True)

    reporty = relationship("Employee")
    department = relationship("Department")
    sales_detail = relationship(
        "DarSalesEntry",
        back_populates="dar_entry",
        uselist=False,
        cascade="all, delete-orphan",
    )
    task_detail = relationship(
        "DarTaskEntry",
        back_populates="dar_entry",
        uselist=False,
        cascade="all, delete-orphan",
    )


class DarSalesEntry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "dar_sales_entries"

    dar_entry_id = Column(
        Uuid,
        ForeignKey("dar_entries.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    lead_type = Column(
        SQLEnum(SalesLeadType, name="sales_lead_type"),
        nullable=False,
        index=True,
    )
    customer_id = Column(
        Uuid,
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    category = Column(String(100), nullable=True)
    sales_type = Column(String(100), nullable=True)
    activity = Column(Text, nullable=False)
    followup_action = Column(Text, nullable=True)
    response = Column(Text, nullable=True)
    source = Column(String(100), nullable=True)
    remark = Column(Text, nullable=True)
    requirement = Column(Text, nullable=True)

    dar_entry = relationship("DarEntry", back_populates="sales_detail")
    customer = relationship("Customer", back_populates="sales_entries")


class DarTaskEntry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Skeleton model for Task DAR entries (to be connected to ToDo later)."""

    __tablename__ = "dar_task_entries"

    dar_entry_id = Column(
        Uuid,
        ForeignKey("dar_entries.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    task_id = Column(String(100), nullable=True, index=True)
    activity_form = Column(JSON, nullable=True)
    lock_in_recorder = Column(Boolean, default=False, nullable=False)

    dar_entry = relationship("DarEntry", back_populates="task_detail")
