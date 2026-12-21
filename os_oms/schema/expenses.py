from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from os_oms.model.expense import ExpenseStatus
from os_oms.utils.limits import LongText

Amount = Annotated[
    Decimal, Field(ge=0, le=10_000_000, decimal_places=2, allow_inf_nan=False)
]
Kilometres = Annotated[Decimal, Field(ge=0, le=100_000, decimal_places=2, allow_inf_nan=False)]

_REQUIRED_WHEN_UPDATED = (
    "expense_date",
    "self_drive_kms",
    "self_drive_fare",
    "train_fare",
    "bus_fare",
    "auto_fare",
    "taxi_fare",
    "outside_stay",
    "misc_expense",
    "da_amount",
    "advance_amount",
)


class ExpenseCreate(BaseModel):
    dar_entry_id: UUID | None = None
    call_id: str | None = Field(default=None, max_length=100)
    expense_date: date | None = None
    reporty_id: UUID | None = None
    department_id: int | None = None

    # CALL section
    location: str | None = Field(default=None, max_length=255)
    activity: LongText | None = None
    call_name: str | None = Field(default=None, max_length=255)
    area: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=255)

    # BILL section
    bill_number: str | None = Field(default=None, max_length=100)
    bill_notes: LongText | None = None

    # MODE OF TRAVEL
    self_drive_kms: Kilometres = Decimal("0")
    self_drive_fare: Amount = Decimal("0")
    train_fare: Amount = Decimal("0")
    bus_fare: Amount = Decimal("0")
    auto_fare: Amount = Decimal("0")
    taxi_fare: Amount = Decimal("0")

    # Other & Allowances
    outside_stay: Amount = Decimal("0")
    misc_expense: Amount = Decimal("0")
    da_amount: Amount = Decimal("0")
    advance_amount: Amount = Decimal("0")


class ExpenseUpdate(BaseModel):
    dar_entry_id: UUID | None = None
    call_id: str | None = Field(default=None, max_length=100)
    expense_date: date | None = None
    department_id: int | None = None

    location: str | None = Field(default=None, max_length=255)
    activity: LongText | None = None
    call_name: str | None = Field(default=None, max_length=255)
    area: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=255)

    bill_number: str | None = Field(default=None, max_length=100)
    bill_notes: LongText | None = None

    self_drive_kms: Kilometres | None = None
    self_drive_fare: Amount | None = None
    train_fare: Amount | None = None
    bus_fare: Amount | None = None
    auto_fare: Amount | None = None
    taxi_fare: Amount | None = None

    outside_stay: Amount | None = None
    misc_expense: Amount | None = None
    da_amount: Amount | None = None
    advance_amount: Amount | None = None

    @model_validator(mode="after")
    def reject_cleared_required_fields(self) -> "ExpenseUpdate":
        for field in _REQUIRED_WHEN_UPDATED:
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be empty.")
        return self


class ExpenseReviewRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    # The version the reviewer looked at. A changed expense has to be reviewed again.
    version: int = Field(ge=1)
    comment: LongText | None = None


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
    version: int
    created_by: UUID | None
    updated_by: UUID | None
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    review_comment: str | None

    attachments: list[ExpenseAttachmentResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
