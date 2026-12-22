from datetime import date, datetime, time
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from os_oms.model.dar import DarType, SalesLeadType
from os_oms.utils.limits import BoundedForm, LongText

Code = Annotated[str, Field(min_length=1, max_length=80)]


class CrmCustomerIn(BaseModel):
    """New-lead customer details. CRM creates and owns the customer record."""

    name: str = Field(..., min_length=1, max_length=255)
    contact_person: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=50)
    email: EmailStr | None = None
    area: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=255)
    state: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=255)
    site_address: LongText | None = None
    customer_type: str | None = Field(default=None, max_length=100)
    remark: LongText | None = None


class SalesActivityFields(BaseModel):
    """CALL STATUS fields of a sales DAR, as CRM lookup codes."""

    channel: Code
    execution_status: Literal["PLANNED", "COMPLETED"]
    type_code: Code | None = None
    location_code: Code | None = None
    category_code: Code | None = None
    activity_code: Code
    followup_action_code: Code | None = None
    response_code: Code
    remark: LongText | None = None
    followup_due_at: datetime | None = None


class DarCommonCreate(BaseModel):
    activity_date: date
    reporty_id: UUID | None = None
    department_id: int
    title: str = Field(..., min_length=1, max_length=255)
    description: LongText | None = None
    location: str | None = Field(default=None, max_length=255)
    activity_time: time | None = None


class DarSalesCreate(DarCommonCreate, SalesActivityFields):
    """New lead: customer details → CRM creates customer + inquiry.
    Old lead: customer_id (CRM) → activity on that customer's latest open inquiry."""

    lead_type: SalesLeadType
    customer_id: UUID | None = None
    customer: CrmCustomerIn | None = None
    source_code: Code | None = None
    application_type_code: Code | None = None
    requirement: LongText | None = None

    @model_validator(mode="after")
    def validate_lead_type_fields(self) -> "DarSalesCreate":
        if self.lead_type == SalesLeadType.NEW:
            if self.customer is None:
                raise ValueError("customer details are required when lead_type is 'new'.")
            if self.customer_id is not None:
                raise ValueError("customer_id must not be provided when lead_type is 'new'.")
            missing = [
                name for name in ("source_code", "application_type_code") if not getattr(self, name)
            ]
            if missing:
                raise ValueError(
                    f"Fields {', '.join(missing)} are required when lead_type is 'new'."
                )
        elif self.lead_type == SalesLeadType.OLD:
            if self.customer_id is None:
                raise ValueError("customer_id is required when lead_type is 'old'.")
            if self.customer is not None:
                raise ValueError("customer details must not be provided when lead_type is 'old'.")
        return self


class DarTaskCreate(DarCommonCreate):
    """Skeleton schema for Task DAR entries (to be connected to ToDo later)."""

    task_id: str | None = Field(default=None, max_length=100)
    activity_form: BoundedForm | None = None
    lock_in_recorder: bool = False


class DarSalesUpdate(BaseModel):
    """Only activity fields can be corrected. Lead type and customer are fixed at creation;
    customer and requirement changes are made in CRM."""

    model_config = ConfigDict(extra="forbid")

    channel: Code | None = None
    execution_status: Literal["PLANNED", "COMPLETED"] | None = None
    type_code: Code | None = None
    location_code: Code | None = None
    category_code: Code | None = None
    activity_code: Code | None = None
    followup_action_code: Code | None = None
    response_code: Code | None = None
    remark: LongText | None = None
    followup_due_at: datetime | None = None


class DarTaskUpdate(BaseModel):
    task_id: str | None = Field(default=None, max_length=100)
    activity_form: BoundedForm | None = None
    lock_in_recorder: bool | None = None


class DarUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: LongText | None = None
    location: str | None = Field(default=None, max_length=255)
    activity_time: time | None = None
    sales_detail: DarSalesUpdate | None = None
    task_detail: DarTaskUpdate | None = None


class DarSalesDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    lead_type: SalesLeadType
    customer_id: UUID
    crm_inquiry_id: UUID | None = None
    crm_inquiry_no: str | None = None
    crm_activity_id: UUID | None = None
    channel: str
    execution_status: str
    type_code: str | None = None
    location_code: str | None = None
    category_code: str | None = None
    activity_code: str
    followup_action_code: str | None = None
    response_code: str
    source_code: str | None = None
    application_type_code: str | None = None
    followup_due_at: datetime | None = None
    remark: str | None = None
    requirement: str | None = None
    created_at: datetime
    updated_at: datetime


class DarTaskDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_id: str | None = None
    activity_form: dict[str, Any] | None = None
    lock_in_recorder: bool
    created_at: datetime
    updated_at: datetime


class DarEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    custom_id: str
    sr_no: int
    activity_date: date
    reporty_id: UUID
    department_id: int
    dar_type: DarType
    title: str
    description: str | None = None
    location: str | None = None
    activity_time: time | None = None
    sales_detail: DarSalesDetailResponse | None = None
    task_detail: DarTaskDetailResponse | None = None
    created_at: datetime
    updated_at: datetime
