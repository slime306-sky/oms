from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, model_validator

from os_oms.model.employee import Gender
from os_oms.utils.limits import LongText


def _to_naive_utc(value: datetime) -> datetime:
    """Convert timezone-aware datetimes to naive UTC for TIMESTAMP WITHOUT TIME ZONE."""
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


NaiveDatetime = Annotated[datetime, AfterValidator(_to_naive_utc)]
PersonAge = Annotated[int, Field(ge=0, le=130)]
PassoutYear = Annotated[int, Field(ge=1950, le=2100)]
ExperienceYears = Annotated[Decimal, Field(ge=0, le=80, decimal_places=2)]
Salary = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
PersonalDetail = Annotated[str, Field(max_length=255)]
DetailList = Annotated[list[Annotated[str, Field(max_length=255)]], Field(max_length=50)]


class FamilyMemberCreate(BaseModel):
    member_name: str = Field(min_length=1, max_length=150)
    relation: str = Field(min_length=1, max_length=50)
    date_of_birth: date
    age: PersonAge
    occupation: str = Field(min_length=1, max_length=100)


class FamilyMemberUpdate(BaseModel):
    member_name: str | None = Field(default=None, max_length=150)
    relation: str | None = Field(default=None, max_length=50)
    date_of_birth: date | None = None
    age: PersonAge | None = None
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
    username: str = Field(min_length=1, max_length=150)
    password: str | None = Field(default=None, min_length=8, max_length=128)
    send_verification_otp: bool = True
    send_face_enrollment_link: bool = True

    # ACM role assignment
    role_id: UUID

    # Employee fields
    interview_date: NaiveDatetime
    first_name: str = Field(min_length=1, max_length=255)
    middle_name: str = Field(min_length=1, max_length=255)
    last_name: str = Field(min_length=1, max_length=255)
    gender: Gender

    contact_no: str = Field(min_length=1, max_length=15)
    alt_contact_no: str = Field(min_length=1, max_length=15)
    date_of_birth: date

    pan: PersonalDetail = Field(min_length=1)
    aadhar: PersonalDetail = Field(min_length=1)

    current_address: LongText = Field(min_length=1)
    permanent_address: LongText = Field(min_length=1)

    bank_name: PersonalDetail = Field(min_length=1)
    bank_account_no: PersonalDetail = Field(min_length=1)
    bank_ifsc: PersonalDetail = Field(min_length=1)

    qualifications: DetailList = Field(min_length=1)
    passout_year: PassoutYear
    experience_years: ExperienceYears
    last_salary: Salary
    skills: DetailList = Field(min_length=1)

    designation: str = Field(min_length=1, max_length=100)
    location: str = Field(min_length=1, max_length=100)
    date_of_joining: date
    date_of_leaving: date | None = None

    is_active: bool = True

    department_ids: list[int] = Field(min_length=1, max_length=50)
    family_members: list[FamilyMemberCreate] = Field(min_length=1, max_length=50)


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
    role_id: UUID | None
    department_ids: list[int]
    face_enrollment_url: str | None = None


class EmployeeUpdateRequest(BaseModel):
    employee_id: PersonalDetail | None = None
    interview_date: NaiveDatetime | None = None
    first_name: str | None = Field(default=None, min_length=1, max_length=255)
    middle_name: str | None = Field(default=None, max_length=255)
    last_name: str | None = Field(default=None, min_length=1, max_length=255)
    gender: Gender | None = None
    contact_no: str | None = Field(default=None, max_length=15)
    alt_contact_no: str | None = Field(default=None, max_length=15)
    date_of_birth: date | None = None
    pan: PersonalDetail | None = None
    aadhar: PersonalDetail | None = None
    current_address: LongText | None = None
    permanent_address: LongText | None = None
    bank_name: PersonalDetail | None = None
    bank_account_no: PersonalDetail | None = None
    bank_ifsc: PersonalDetail | None = None
    qualifications: DetailList | None = None
    passout_year: PassoutYear | None = None
    experience_years: ExperienceYears | None = None
    last_salary: Salary | None = None
    skills: DetailList | None = None
    designation: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=100)
    date_of_joining: date | None = None
    date_of_leaving: date | None = None
    is_active: bool | None = None
    department_ids: list[int] | None = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def reject_cleared_required_fields(self) -> "EmployeeUpdateRequest":
        for field in ("first_name", "last_name", "is_active"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be empty.")
        return self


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
    department_ids: list[int] = Field(default_factory=list)
    family_members: list[FamilyMemberResponse] = Field(default_factory=list)
