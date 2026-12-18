from enum import Enum

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import relationship
from sqlalchemy.types import Uuid

from os_oms.model.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class AttendanceStatus(str, Enum):
    P = "P"       # PRESENT
    L = "L"       # LEAVE
    A = "A"       # ABSENT
    SUN = "SUN"   # SUNDAY
    HLD = "HLD"   # HOLIDAY
    EWS = "EWS"   # EXTRA WORKING SUNDAY
    EWH = "EWH"   # EXTRA WORKING HOLIDAY
    HDL = "HDL"   # HALF DAY LEAVE
    HAD = "HAD"   # HALF DAY ABSENT


class AttendanceVerificationMethod(str, Enum):
    FACE = "face"
    ADMIN_OVERRIDE = "admin_override"


class AttendanceRecord(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Daily attendance record for an employee (one punch-in and one punch-out per date)."""

    __tablename__ = "attendance_records"
    __table_args__ = (
        UniqueConstraint(
            "employee_id",
            "attendance_date",
            name="uq_attendance_records_employee_date",
        ),
    )

    employee_id = Column(
        Uuid,
        ForeignKey("employees.user_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    attendance_date = Column(Date, nullable=False, index=True)
    status = Column(
        SQLEnum(AttendanceStatus, name="attendance_status"),
        nullable=False,
        index=True,
    )

    punch_in_at = Column(DateTime(timezone=True), nullable=True)
    punch_out_at = Column(DateTime(timezone=True), nullable=True)
    worked_minutes = Column(Integer, nullable=True)

    # GPS coordinates captured at punch-in and punch-out
    in_latitude = Column(Float, nullable=True)
    in_longitude = Column(Float, nullable=True)
    out_latitude = Column(Float, nullable=True)
    out_longitude = Column(Float, nullable=True)

    # Verification & anti-replay audit
    in_verified_by = Column(
        SQLEnum(AttendanceVerificationMethod, name="attendance_verification_method"),
        nullable=True,
    )
    out_verified_by = Column(
        SQLEnum(AttendanceVerificationMethod, name="attendance_verification_method"),
        nullable=True,
    )
    in_verification_jti = Column(String(128), nullable=True, unique=True)
    out_verification_jti = Column(String(128), nullable=True, unique=True)

    # Status derivation & admin override audit
    is_auto_derived = Column(Boolean, nullable=False, default=True, server_default="true")
    override_by = Column(Uuid, nullable=True)
    override_reason = Column(Text, nullable=True)
    overridden_at = Column(DateTime(timezone=True), nullable=True)
    notes = Column(Text, nullable=True)

    employee = relationship("Employee")


class AttendanceHoliday(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Company holiday calendar used to auto-derive HLD and EWH attendance statuses."""

    __tablename__ = "attendance_holidays"

    holiday_date = Column(Date, nullable=False, unique=True, index=True)
    name = Column(String(255), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default="true")


class AttendanceSettings(Base, TimestampMixin):
    """Singleton global settings for attendance derivation thresholds."""

    __tablename__ = "attendance_settings"

    id = Column(Integer, primary_key=True, default=1)
    full_day_hours = Column(Float, nullable=False, default=8.0, server_default="8.0")
    half_day_hours = Column(Float, nullable=False, default=4.0, server_default="4.0")
    timezone = Column(String(64), nullable=False, default="Asia/Kolkata", server_default="Asia/Kolkata")
    updated_by = Column(Uuid, nullable=True)
