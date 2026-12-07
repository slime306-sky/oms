from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from os_oms.model.employee import Gender


class FamilyMemberCreate(BaseModel):
    member_name: str | None = Field(default=None, max_length=150)
    relation: str | None = Field(default=None, max_length=50)
    date_of_birth: date | None = None
    age: int | None = None
    occupation: str | None = Field(default=None, max_length=100)


class FamilyMemberUpdate(BaseModel):
    member_name: str | None = Field(default=None, max_length=150)
    relation: str | None = Field(default=None, max_length=50)
    date_of_birth: date | None = None
    age: int | None = None
    occupation: str | None = Field(default=None, max_length=100)


class FamilyMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    employee_user_id: UUID
    member_name: str | None
    relation: str | None
    date_of_birth: date | None
    age: int | None
    occupation: str | None


class EmployeeCreateRequest(BaseModel):
    # Auth identity fields
    email: EmailStr
    username: str | None = Field(default=None, min_length=1, max_length=150)
    password: str = Field(min_length=8, max_length=128)
    send_verification_otp: bool = False

    # Optional ACM role assignment
    role_id: UUID | None = None

    # Employee fields
    employee_id: str | None = None
    interview_date: datetime | None = None
    first_name: str = Field(min_length=1, max_length=255)
    middle_name: str | None = Field(default=None, max_length=255)
    last_name: str = Field(min_length=1, max_length=255)
    gender: Gender | None = None

    contact_no: str | None = Field(default=None, max_length=15)
    alt_contact_no: str | None = Field(default=None, max_length=15)
    date_of_birth: date | None = None

    pan: str | None = None
    aadhar: str | None = None

    current_address: str | None = None
    permanent_address: str | None = None

    bank_name: str | None = None
    bank_account_no: str | None = None
    bank_ifsc: str | None = None

    qualifications: list[str] | None = None
    passout_year: int | None = None
    experience_years: Decimal | None = None
    last_salary: Decimal | None = None
    skills: list[str] | None = None

    designation: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=100)
    date_of_joining: date | None = None
    date_of_leaving: date | None = None

    is_active: bool = True
    is_tms_user: bool = False

    department_ids: list[int] = Field(default_factory=list)
    family_members: list[FamilyMemberCreate] = Field(default_factory=list)


class EmployeeCreateResponse(BaseModel):
    user_id: UUID
    email: str
    username: str
    employee_id: str | None
    first_name: str
    middle_name: str | None
    last_name: str
    gender: Gender | None
    designation: str | None
    location: str | None
    is_active: bool
    is_tms_user: bool
    role_id: UUID | None
    department_ids: list[int]


class EmployeeUpdateRequest(BaseModel):
    employee_id: str | None = None
    interview_date: datetime | None = None
    first_name: str | None = Field(default=None, min_length=1, max_length=255)
    middle_name: str | None = Field(default=None, max_length=255)
    last_name: str | None = Field(default=None, min_length=1, max_length=255)
    gender: Gender | None = None
    contact_no: str | None = Field(default=None, max_length=15)
    alt_contact_no: str | None = Field(default=None, max_length=15)
    date_of_birth: date | None = None
    pan: str | None = None
    aadhar: str | None = None
    current_address: str | None = None
    permanent_address: str | None = None
    bank_name: str | None = None
    bank_account_no: str | None = None
    bank_ifsc: str | None = None
    qualifications: list[str] | None = None
    passout_year: int | None = None
    experience_years: Decimal | None = None
    last_salary: Decimal | None = None
    skills: list[str] | None = None
    designation: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=100)
    date_of_joining: date | None = None
    date_of_leaving: date | None = None
    is_active: bool | None = None
    is_tms_user: bool | None = None
    department_ids: list[int] | None = None


class EmployeeDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    employee_id: str | None
    interview_date: datetime | None
    first_name: str
    middle_name: str | None
    last_name: str
    gender: Gender | None
    contact_no: str | None
    alt_contact_no: str | None
    date_of_birth: date | None
    current_address: str | None
    permanent_address: str | None
    qualifications: list[str] | None
    passout_year: int | None
    experience_years: Decimal | None
    last_salary: Decimal | None
    skills: list[str] | None
    designation: str | None
    location: str | None
    date_of_joining: date | None
    date_of_leaving: date | None
    is_active: bool
    is_tms_user: bool
    department_ids: list[int] = Field(default_factory=list)
    family_members: list[FamilyMemberResponse] = Field(default_factory=list)
