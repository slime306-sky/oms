from enum import Enum

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import relationship
from sqlalchemy.types import Uuid

from os_oms.model.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class WorkRecordStatus(str, Enum):
    ACTIVE = "active"
    COMPLETED = "completed"


class WorkVerificationStatus(str, Enum):
    NOT_REQUESTED = "not_requested"
    PENDING = "pending"
    VERIFIED = "verified"
    MISSED = "missed"


class WorkMode(str, Enum):
    ON_SITE = "on_site"
    WFH = "wfh"


class WorkRecord(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Single-table work recorder storing sessions, durations, activity checks, and proof metadata."""

    __tablename__ = "work_records"
    __table_args__ = (
        UniqueConstraint(
            "employee_id",
            "work_date",
            "session_no",
            name="uq_work_records_employee_date_session_no",
        ),
        Index(
            "uq_work_records_one_active_per_employee",
            "employee_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
            sqlite_where=text("status = 'ACTIVE'"),
        ),
    )

    employee_id = Column(
        Uuid,
        ForeignKey("employees.user_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    work_date = Column(Date, nullable=False, index=True)
    session_no = Column(Integer, nullable=False)
    status = Column(
        SQLEnum(WorkRecordStatus, name="work_record_status"),
        nullable=False,
        default=WorkRecordStatus.ACTIVE,
        index=True,
    )
    work_mode = Column(
        SQLEnum(WorkMode, name="work_mode"),
        nullable=False,
        default=WorkMode.ON_SITE,
        server_default="ON_SITE",
    )

    # Optional context, DAR link, & TMS task link (logical reference, no cross-DB FK)
    title = Column(String(255), nullable=True)
    notes = Column(Text, nullable=True)
    dar_entry_id = Column(
        Uuid,
        ForeignKey("dar_entries.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    tms_task_id = Column(Integer, nullable=True, index=True)

    # Clock-in / clock-out & persisted hours/minutes
    clock_in_at = Column(DateTime(timezone=True), nullable=False, index=True)
    clock_out_at = Column(DateTime(timezone=True), nullable=True)
    duration_hours = Column(Integer, nullable=True)
    duration_minutes = Column(Integer, nullable=True)
    total_minutes = Column(Integer, nullable=True)
    end_reason = Column(String(64), nullable=True)
    time_correction_reason = Column(Text, nullable=True)
    time_corrected_by = Column(Uuid, nullable=True)

    # Active-working link verification state & full ping history (all in this single table)
    verification_status = Column(
        SQLEnum(WorkVerificationStatus, name="work_verification_status"),
        nullable=False,
        default=WorkVerificationStatus.NOT_REQUESTED,
        index=True,
    )
    active_verification_token_hash = Column(String(128), nullable=True, index=True)
    active_verification_expires_at = Column(DateTime(timezone=True), nullable=True)
    last_verified_at = Column(DateTime(timezone=True), nullable=True)
    activity_checks = Column(JSON, nullable=False, default=list)

    # Server-stored proof files/photos metadata (all in this single table)
    proof_attachments = Column(JSON, nullable=False, default=list)

    # Audit columns
    created_by = Column(Uuid, nullable=False)
    updated_by = Column(Uuid, nullable=True)

    employee = relationship("Employee")
    dar_entry = relationship("DarEntry")


class WorkRecordSettings(Base, TimestampMixin):
    """Global work recorder reminder settings (singleton row id=1)."""

    __tablename__ = "work_record_settings"

    id = Column(Integer, primary_key=True, default=1)
    enabled = Column(Boolean, nullable=False, default=True)
    reminder_interval_minutes = Column(Integer, nullable=False, default=60)
    verification_ttl_minutes = Column(Integer, nullable=False, default=15)
    updated_by = Column(Uuid, nullable=True)
