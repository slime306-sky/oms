from enum import Enum

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import relationship
from sqlalchemy.types import Uuid

from os_oms.model.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class FieldQueryCategory(str, Enum):
    TRANSPORTATION = "transportation"
    GENERAL = "general"
    EXPENSE = "expense"
    EQUIPMENT = "equipment"


class FieldQueryStatus(str, Enum):
    IN_REVIEW = "in_review"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    REJECTED = "rejected"


class LookupOptionGroup(str, Enum):
    MODE = "mode"
    EXPENSE_TYPE = "expense_type"


class FieldQuery(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "field_query"

    query_number = Column(String(50), unique=True, nullable=False, index=True)
    user_id = Column(
        Uuid,
        ForeignKey("employees.user_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    category = Column(
        SQLEnum(FieldQueryCategory, name="field_query_category"),
        nullable=False,
        index=True,
    )
    status = Column(
        SQLEnum(FieldQueryStatus, name="field_query_status"),
        nullable=False,
        default=FieldQueryStatus.IN_REVIEW,
        server_default="IN_REVIEW",
        index=True,
    )
    assigned_to = Column(
        Uuid,
        ForeignKey("employees.user_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    details = Column(JSON, nullable=False)
    approved_by = Column(
        Uuid,
        ForeignKey("employees.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at = Column(DateTime(timezone=True), nullable=True)
    rejection_reason = Column(Text, nullable=True)
    resolution_note = Column(Text, nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("Employee", foreign_keys=[user_id])
    assignee = relationship("Employee", foreign_keys=[assigned_to])
    approver = relationship("Employee", foreign_keys=[approved_by])
    history = relationship(
        "FieldQueryHistory",
        back_populates="query",
        cascade="all, delete-orphan",
        order_by="FieldQueryHistory.changed_at.asc()",
    )


class FieldQueryHistory(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "field_query_history"

    query_id = Column(
        Uuid,
        ForeignKey("field_query.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    old_status = Column(
        SQLEnum(FieldQueryStatus, name="field_query_status"),
        nullable=True,
    )
    new_status = Column(
        SQLEnum(FieldQueryStatus, name="field_query_status"),
        nullable=False,
    )
    changed_by = Column(
        Uuid,
        ForeignKey("employees.user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    comment = Column(Text, nullable=True)
    changed_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    query = relationship("FieldQuery", back_populates="history")
    changer = relationship("Employee", foreign_keys=[changed_by])


class LookupOption(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "lookup_option"
    __table_args__ = (
        UniqueConstraint("group", "label", name="uq_lookup_option_group_label"),
    )

    group = Column(
        SQLEnum(LookupOptionGroup, name="lookup_option_group"),
        nullable=False,
        index=True,
    )
    label = Column(String(255), nullable=False)
    active = Column(Boolean, default=True, nullable=False)
