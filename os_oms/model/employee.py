from enum import Enum

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import relationship
from sqlalchemy.types import Uuid

from os_oms.core.crypto import EncryptedString
from os_oms.model.base import Base
from os_oms.model.department import employee_departments


class Gender(str, Enum):
    MALE = "male"
    FEMALE = "female"
    OTHER = "other"


class Employee(Base):
    __tablename__ = "employees"

    # Canonical Auth user_id (UUID). Auth owns the users table; no cross-DB FK.
    user_id = Column(Uuid, primary_key=True)

    employee_id = Column(String, unique=True, index=True, nullable=True)
    interview_date = Column(DateTime, nullable=True)

    # Personal details
    first_name = Column(String(255), nullable=False)
    middle_name = Column(String(255), nullable=True)
    last_name = Column(String(255), nullable=False)
    gender = Column(SQLEnum(Gender, name="gender"), nullable=True)

    contact_no = Column(String(15), nullable=True)
    alt_contact_no = Column(String(15), nullable=True)
    date_of_birth = Column(Date, nullable=True)

    pan = Column(EncryptedString, nullable=True)
    aadhar = Column(EncryptedString, nullable=True)

    current_address = Column(Text, nullable=True)
    permanent_address = Column(Text, nullable=True)

    # Bank details
    bank_name = Column(EncryptedString, nullable=True)
    bank_account_no = Column(EncryptedString, nullable=True)
    bank_ifsc = Column(EncryptedString, nullable=True)

    # Qualification & experience
    qualifications = Column(ARRAY(String).with_variant(JSON(), "sqlite"), nullable=True)
    passout_year = Column(Integer, nullable=True)
    experience_years = Column(Numeric(5, 2), nullable=True)
    last_salary = Column(Numeric(12, 2), nullable=True)
    skills = Column(ARRAY(String).with_variant(JSON(), "sqlite"), nullable=True)

    # Job details
    designation = Column(String(100), nullable=True)
    location = Column(String(100), nullable=True)
    date_of_joining = Column(Date, nullable=True)
    date_of_leaving = Column(Date, nullable=True)

    # Status
    is_active = Column(Boolean, default=True, nullable=False)
    is_tms_user = Column(Boolean, default=False, nullable=False)

    # Relationships within OMS
    family_members = relationship(
        "FamilyMember",
        back_populates="employee",
        cascade="all, delete-orphan",
    )
    departments = relationship(
        "Department",
        secondary=employee_departments,
        back_populates="employees",
    )
