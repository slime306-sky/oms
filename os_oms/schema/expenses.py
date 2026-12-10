from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from os_oms.model.expense import ExpenseStatus


class ExpenseCreate(BaseModel):
    dar_entry_id: UUID | None = None
    call_id: str | None = Field(default=None, max_length=100)
    expense_date: date | None = None
    reporty_id: UUID | None = None
    department_id: int | None = None

    # CALL section
    location: str | None = Field(default=None, max_length=255)
    activity: str | None = None
    call_name: str | None = Field(default=None, max_length=255)
    area: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=255)

    # BILL section
    bill_number: str | None = Field(default=None, max_length=100)
    bill_notes: str | None = None

    # MODE OF TRAVEL
    self_drive_kms: Decimal = Field(default=Decimal("0"), ge=0)
    self_drive_fare: Decimal = Field(default=Decimal("0"), ge=0)
    train_fare: Decimal = Field(default=Decimal("0"), ge=0)
    bus_fare: Decimal = Field(default=Decimal("0"), ge=0)
    auto_fare: Decimal = Field(default=Decimal("0"), ge=0)
    taxi_fare: Decimal = Field(default=Decimal("0"), ge=0)

    # Other & Allowances
    outside_stay: Decimal = Field(default=Decimal("0"), ge=0)
    misc_expense: Decimal = Field(default=Decimal("0"), ge=0)
    da_amount: Decimal = Field(default=Decimal("0"), ge=0)
    advance_amount: Decimal = Field(default=Decimal("0"), ge=0)


class ExpenseUpdate(BaseModel):
    dar_entry_id: UUID | None = None
    call_id: str | None = Field(default=None, max_length=100)
    expense_date: date | None = None
    department_id: int | None = None

    location: str | None = Field(default=None, max_length=255)
    activity: str | None = None
    call_name: str | None = Field(default=None, max_length=255)
    area: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=255)

    bill_number: str | None = Field(default=None, max_length=100)
    bill_notes: str | None = None

    self_drive_kms: Decimal | None = Field(default=None, ge=0)
    self_drive_fare: Decimal | None = Field(default=None, ge=0)
    train_fare: Decimal | None = Field(default=None, ge=0)
    bus_fare: Decimal | None = Field(default=None, ge=0)
    auto_fare: Decimal | None = Field(default=None, ge=0)
    taxi_fare: Decimal | None = Field(default=None, ge=0)

    outside_stay: Decimal | None = Field(default=None, ge=0)
    misc_expense: Decimal | None = Field(default=None, ge=0)
    da_amount: Decimal | None = Field(default=None, ge=0)
    advance_amount: Decimal | None = Field(default=None, ge=0)


class ExpenseReviewRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    comment: str | None = None


class ExpenseAttachmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    expense_id: UUID
    file_name: str
    content_type: str
    file_size: int
    uploaded_by: UUID | None
    created_at: datetime


class ExpenseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dar_entry_id: UUID | None
    call_id: str | None
    expense_date: date
    reporty_id: UUID
    department_id: int | None

    location: str | None
    activity: str | None
    call_name: str | None
    area: str | None
    city: str | None

    bill_number: str | None
    bill_notes: str | None

    self_drive_kms: Decimal
    self_drive_fare: Decimal
    train_fare: Decimal
    bus_fare: Decimal
    auto_fare: Decimal
    taxi_fare: Decimal

    outside_stay: Decimal
    misc_expense: Decimal
    total: Decimal
    da_amount: Decimal
    grand_total: Decimal
    advance_amount: Decimal
    net_payable: Decimal

    status: ExpenseStatus
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    review_comment: str | None

    attachments: list[ExpenseAttachmentResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
