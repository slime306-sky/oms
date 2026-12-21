from datetime import date, datetime, time
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from os_oms.model.dar import DarType, SalesLeadType
from os_oms.utils.limits import BoundedForm, LongText


class CustomerBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    contact_person: str | None = Field(default=None, max_length=255)
    area: str | None = Field(default=None, max_length=255)
    village_city: str | None = Field(default=None, max_length=255)
    contact_details: str | None = Field(default=None, max_length=255)
    site_address: str | None = None
    source: str | None = Field(default=None, max_length=100)
    category: str | None = Field(default=None, max_length=100)
    customer_type: str | None = Field(default=None, max_length=100)
    remark: str | None = None
    requirement: str | None = None


class CustomerCreate(CustomerBase):
    site_address: LongText | None = None
    remark: LongText | None = None
    requirement: LongText | None = None


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    contact_person: str | None = Field(default=None, max_length=255)
    area: str | None = Field(default=None, max_length=255)
    village_city: str | None = Field(default=None, max_length=255)
    contact_details: str | None = Field(default=None, max_length=255)
    site_address: LongText | None = None
    source: str | None = Field(default=None, max_length=100)
    category: str | None = Field(default=None, max_length=100)
    customer_type: str | None = Field(default=None, max_length=100)
    remark: LongText | None = None
    requirement: LongText | None = None


class CustomerResponse(CustomerBase):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
    updated_at: datetime


class DarCommonCreate(BaseModel):
    activity_date: date
    reporty_id: UUID | None = None
    department_id: int
    title: str = Field(..., min_length=1, max_length=255)
    description: LongText | None = None
    location: str | None = Field(default=None, max_length=255)
    activity_time: time | None = None


class DarSalesCreate(DarCommonCreate):
    lead_type: SalesLeadType
    customer_id: UUID | None = None
    customer: CustomerCreate | None = None

    category: str | None = Field(default=None, max_length=100)
    sales_type: str | None = Field(default=None, max_length=100)
    activity: LongText = Field(..., min_length=1)
    followup_action: LongText | None = None
    response: LongText | None = None
    source: str | None = Field(default=None, max_length=100)
    remark: LongText | None = None
    requirement: LongText | None = None

    @model_validator(mode="after")
    def validate_lead_type_fields(self) -> "DarSalesCreate":
        if self.lead_type == SalesLeadType.NEW:
            if self.customer is None:
                raise ValueError("customer details are required when lead_type is 'new'.")
            if self.customer_id is not None:
                raise ValueError("customer_id must not be provided when lead_type is 'new'.")
            missing = [
                field_name
                for field_name in ("category", "sales_type", "source")
                if not getattr(self, field_name)
            ]
            if missing:
                raise ValueError(
                    f"Fields {', '.join(missing)} are required when lead_type is 'new'."
                )
        elif self.lead_type == SalesLeadType.OLD:
            if self.customer_id is None:
                raise ValueError("customer_id is required when lead_type is 'old'.")
        return self


class DarTaskCreate(DarCommonCreate):
    """Skeleton schema for Task DAR entries (to be connected to ToDo later)."""

    task_id: str | None = Field(default=None, max_length=100)
    activity_form: BoundedForm | None = None
    lock_in_recorder: bool = False


class DarSalesUpdate(BaseModel):
    category: str | None = Field(default=None, max_length=100)
    sales_type: str | None = Field(default=None, max_length=100)
    activity: LongText | None = Field(default=None, min_length=1)
    followup_action: LongText | None = None
    response: LongText | None = None
    source: str | None = Field(default=None, max_length=100)
    remark: LongText | None = None
    requirement: LongText | None = None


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
    customer: CustomerResponse | None = None
    category: str | None = None
    sales_type: str | None = None
    activity: str
    followup_action: str | None = None
    response: str | None = None
    source: str | None = None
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
