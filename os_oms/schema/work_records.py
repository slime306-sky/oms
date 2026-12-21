from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from os_oms.model.work_record import WorkMode, WorkRecordStatus, WorkVerificationStatus
from os_oms.utils.limits import LongText


class WorkClockInRequest(BaseModel):
    employee_id: UUID | None = None
    title: str | None = Field(default=None, max_length=255)
    notes: LongText | None = None
    dar_entry_id: UUID | None = None
    tms_task_id: int | None = Field(default=None, ge=1)
    work_mode: WorkMode = WorkMode.ON_SITE
    # Server time is used, except when a manager corrects another employee's record.
    clock_in_at: datetime | None = None
    correction_reason: str | None = Field(default=None, min_length=3, max_length=1000)


class WorkClockOutRequest(BaseModel):
    # Server time is used, except when a manager corrects another employee's record.
    clock_out_at: datetime | None = None
    correction_reason: str | None = Field(default=None, min_length=3, max_length=1000)
    title: str | None = Field(default=None, max_length=255)
    notes: LongText | None = None
    dar_entry_id: UUID | None = None
    tms_task_id: int | None = Field(default=None, ge=1)


class WorkRecordUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    notes: LongText | None = None
    dar_entry_id: UUID | None = None
    tms_task_id: int | None = Field(default=None, ge=1)
    work_mode: WorkMode | None = None

    @model_validator(mode="after")
    def reject_cleared_work_mode(self) -> "WorkRecordUpdateRequest":
        if "work_mode" in self.model_fields_set and self.work_mode is None:
            raise ValueError("work_mode cannot be empty.")
        return self


class WorkVerificationLinkRequest(BaseModel):
    expires_in_minutes: int | None = Field(default=None, ge=1, le=240)
    recipient_email: str | None = Field(default=None, max_length=320)
    send_email: bool | None = None
    note: str | None = Field(default=None, max_length=500)


class WorkVerificationConfirmRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class ActivityCheckResponse(BaseModel):
    check_id: str
    sent_at: datetime
    expires_at: datetime
    verified_at: datetime | None = None
    status: str
    sent_by: str
    recipient_email: str | None = None
    email_sent: bool = False
    email_error: str | None = None
    note: str | None = None
    verification_note: str | None = None
    verified_ip: str | None = None
    verified_user_agent: str | None = None


class ProofAttachmentResponse(BaseModel):
    id: str
    original_filename: str
    stored_filename: str
    content_type: str
    file_size: int
    sha256: str
    file_category: str
    caption: str | None = None
    uploaded_by: str
    uploaded_at: datetime
    download_url: str


class WorkVerificationLinkResponse(BaseModel):
    record_id: UUID
    check_id: str
    token: str
    verification_url: str
    sent_at: datetime
    expires_at: datetime
    email_sent: bool
    recipient_email: str | None = None
    email_error: str | None = None


class WorkVerificationPreviewResponse(BaseModel):
    """What opening a verification link shows. Nothing is recorded until it is confirmed."""

    verified: bool = False
    confirmation_required: bool = True
    work_date: date
    clock_in_at: datetime
    expires_at: datetime


class WorkVerificationConfirmResponse(BaseModel):
    record_id: UUID
    check_id: str
    verified: bool
    verified_at: datetime
    verification_status: WorkVerificationStatus
    verified_checks_count: int
    missed_checks_count: int


class WorkRecordResponse(BaseModel):
    id: UUID
    employee_id: UUID
    work_date: date
    session_no: int
    status: WorkRecordStatus
    work_mode: WorkMode
    title: str | None = None
    notes: str | None = None
    dar_entry_id: UUID | None = None
    tms_task_id: int | None = None

    clock_in_at: datetime
    clock_out_at: datetime | None = None
    duration_hours: int | None = None
    duration_minutes: int | None = None
    total_minutes: int | None = None
    end_reason: str | None = None
    time_correction_reason: str | None = None
    time_corrected_by: UUID | None = None
    elapsed_hours: int
    elapsed_minutes: int
    elapsed_total_minutes: int

    verification_status: WorkVerificationStatus
    active_verification_expires_at: datetime | None = None
    last_verified_at: datetime | None = None
    total_checks_count: int
    verified_checks_count: int
    missed_checks_count: int
    pending_checks_count: int
    activity_checks: list[ActivityCheckResponse]

    proof_attachments: list[ProofAttachmentResponse]

    created_by: UUID
    updated_by: UUID | None = None
    created_at: datetime
    updated_at: datetime


class WorkRecordSettingsResponse(BaseModel):
    enabled: bool
    reminder_interval_minutes: int
    verification_ttl_minutes: int
    updated_by: UUID | None = None
    updated_at: datetime | None = None


class WorkRecordSettingsUpdateRequest(BaseModel):
    enabled: bool | None = None
    reminder_interval_minutes: int | None = Field(default=None, ge=0, le=1440)
    verification_ttl_minutes: int | None = Field(default=None, ge=1, le=240)
