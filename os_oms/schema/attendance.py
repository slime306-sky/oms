from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from os_oms.model.attendance import AttendanceStatus, AttendanceVerificationMethod


class AttendancePunchInRequest(BaseModel):
    face_verification_token: str = Field(min_length=1)
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    notes: str | None = Field(default=None, max_length=1000)


class AttendancePunchOutRequest(BaseModel):
    face_verification_token: str = Field(min_length=1)
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    notes: str | None = Field(default=None, max_length=1000)


class AttendanceAdminOverrideRequest(BaseModel):
    employee_id: UUID
    attendance_date: date
    status: AttendanceStatus | None = None
    punch_in_at: datetime | None = None
    punch_out_at: datetime | None = None
    in_latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    in_longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    out_latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    out_longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    override_reason: str = Field(min_length=3, max_length=1000)
    notes: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_times_and_coords(self) -> "AttendanceAdminOverrideRequest":
        if self.punch_in_at and self.punch_out_at and self.punch_out_at < self.punch_in_at:
            raise ValueError("punch_out_at cannot be earlier than punch_in_at.")
        if (self.in_latitude is None) != (self.in_longitude is None):
            raise ValueError("in_latitude and in_longitude must both be provided together.")
        if (self.out_latitude is None) != (self.out_longitude is None):
            raise ValueError("out_latitude and out_longitude must both be provided together.")
        return self


class AttendanceRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    employee_id: UUID
    employee_code: str | None = None
    employee_name: str | None = None
    attendance_date: date
    status: AttendanceStatus
    punch_in_at: datetime | None
    punch_out_at: datetime | None
    worked_minutes: int | None
    in_latitude: float | None
    in_longitude: float | None
    out_latitude: float | None
    out_longitude: float | None
    in_verified_by: AttendanceVerificationMethod | None
    out_verified_by: AttendanceVerificationMethod | None
    is_auto_derived: bool
    override_by: UUID | None
    override_reason: str | None
    overridden_at: datetime | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class AttendanceHolidayCreateRequest(BaseModel):
    holiday_date: date
    name: str = Field(min_length=1, max_length=255)
    is_active: bool = True


class AttendanceHolidayResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    holiday_date: date
    name: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class AttendanceSettingsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    full_day_hours: float
    half_day_hours: float
    timezone: str
    updated_by: UUID | None = None


class AttendanceSettingsUpdateRequest(BaseModel):
    full_day_hours: float = Field(gt=0.0, le=24.0)
    half_day_hours: float = Field(gt=0.0, le=24.0)
    timezone: str = Field(default="Asia/Kolkata", min_length=1, max_length=64)

    @model_validator(mode="after")
    def validate_thresholds(self) -> "AttendanceSettingsUpdateRequest":
        if self.half_day_hours >= self.full_day_hours:
            raise ValueError("half_day_hours must be strictly less than full_day_hours.")
        return self


class FaceEnrollmentLinkResponse(BaseModel):
    employee_id: UUID
    enrollment_url: str
    expires_at: datetime
    email_sent: bool
