from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from os_oms.model.field_query import (
    FieldQueryCategory,
    FieldQueryStatus,
    LookupOptionGroup,
)
from os_oms.utils.limits import LongText


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty.")
    return cleaned


class TransportationDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = Field(..., min_length=1, max_length=255)
    issue: LongText = Field(..., min_length=1)

    @field_validator("mode")
    @classmethod
    def validate_mode(cls, v: str) -> str:
        return _require_non_empty(v, "mode")

    @field_validator("issue")
    @classmethod
    def validate_issue(cls, v: str) -> str:
        return _require_non_empty(v, "issue")


class GeneralDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issue: LongText = Field(..., min_length=1)

    @field_validator("issue")
    @classmethod
    def validate_issue(cls, v: str) -> str:
        return _require_non_empty(v, "issue")


class ExpenseDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(..., min_length=1, max_length=255)
    exact_reason: LongText = Field(..., min_length=1)

    @field_validator("type")
    @classmethod
    def validate_type(cls, v: str) -> str:
        return _require_non_empty(v, "type")

    @field_validator("exact_reason")
    @classmethod
    def validate_exact_reason(cls, v: str) -> str:
        return _require_non_empty(v, "exact_reason")


class EquipmentDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    equipment_name: str = Field(..., min_length=1, max_length=255)
    issue_in_equipment: LongText = Field(..., min_length=1)
    note: LongText | None = None

    @field_validator("equipment_name")
    @classmethod
    def validate_equipment_name(cls, v: str) -> str:
        return _require_non_empty(v, "equipment_name")

    @field_validator("issue_in_equipment")
    @classmethod
    def validate_issue_in_equipment(cls, v: str) -> str:
        return _require_non_empty(v, "issue_in_equipment")

    @field_validator("note")
    @classmethod
    def clean_note(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned or None


CATEGORY_DETAIL_SCHEMAS: dict[FieldQueryCategory, type[BaseModel]] = {
    FieldQueryCategory.TRANSPORTATION: TransportationDetails,
    FieldQueryCategory.GENERAL: GeneralDetails,
    FieldQueryCategory.EXPENSE: ExpenseDetails,
    FieldQueryCategory.EQUIPMENT: EquipmentDetails,
}


class FieldQueryCreate(BaseModel):
    category: FieldQueryCategory
    details: dict[str, Any]

    @model_validator(mode="after")
    def validate_category_details(self) -> "FieldQueryCreate":
        schema_cls = CATEGORY_DETAIL_SCHEMAS[self.category]
        validated = schema_cls.model_validate(self.details)
        self.details = validated.model_dump()
        return self


class FieldQueryUpdate(BaseModel):
    assigned_to: UUID | None = None
    status: FieldQueryStatus | None = None
    comment: LongText | None = None
    resolution_note: LongText | None = None


class ExpenseDecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    rejection_reason: LongText | None = None
    comment: LongText | None = None

    @model_validator(mode="after")
    def validate_decision(self) -> "ExpenseDecisionRequest":
        if self.decision == "reject":
            if not self.rejection_reason or not self.rejection_reason.strip():
                raise ValueError("rejection_reason is required when rejecting an expense request.")
            self.rejection_reason = self.rejection_reason.strip()
        if self.comment is not None:
            self.comment = self.comment.strip() or None
        return self


class FieldQueryHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    query_id: UUID
    old_status: FieldQueryStatus | None
    new_status: FieldQueryStatus
    changed_by: UUID
    comment: str | None
    changed_at: datetime


class FieldQueryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    query_number: str
    user_id: UUID
    category: FieldQueryCategory
    status: FieldQueryStatus
    assigned_to: UUID | None
    details: dict[str, Any]
    approved_by: UUID | None
    approved_at: datetime | None
    rejection_reason: str | None
    resolution_note: str | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime
    history: list[FieldQueryHistoryResponse] = []


class LookupOptionCreate(BaseModel):
    group: LookupOptionGroup
    label: str = Field(..., min_length=1, max_length=255)
    active: bool = True

    @field_validator("label")
    @classmethod
    def validate_label(cls, v: str) -> str:
        return _require_non_empty(v, "label")


class LookupOptionUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=255)
    active: bool | None = None

    @field_validator("label")
    @classmethod
    def validate_label(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _require_non_empty(v, "label")


class LookupOptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    group: LookupOptionGroup
    label: str
    active: bool
    created_at: datetime
    updated_at: datetime


class FormConfigResponse(BaseModel):
    categories: list[FieldQueryCategory]
    modes: list[str]
    expense_types: list[str]
