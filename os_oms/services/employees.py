import logging
import os
import secrets
import string
from datetime import date
from uuid import UUID

import kathayati
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from os_acm.core.database import SessionFactory as ACMSessionFactory
from os_acm.services.roles import assign_role, ensure_can_grant_role
from os_auth.core.database import SessionLocal as AuthSessionLocal
from os_auth.models.users import User as AuthUser
from os_auth.services.auth_services import AuthError, AuthService, Identity
from os_auth.services.otp_services import EmailDeliveryError, issue_email_otp
from os_oms.model.department import Department
from os_oms.model.employee import Employee
from os_oms.model.family_member import FamilyMember
from os_oms.schema.employees import EmployeeCreateRequest, EmployeeCreateResponse
from os_oms.services.attendance import issue_face_enrollment_link

logger = logging.getLogger(__name__)


def _generate_random_password(length: int = 12) -> str:
    """Generate a cryptographically random password meeting complexity rules."""
    upper = string.ascii_uppercase
    lower = string.ascii_lowercase
    digits = string.digits
    symbols = "@"
    all_chars = upper + lower + digits + symbols
    chars = [
        secrets.choice(upper),
        secrets.choice(lower),
        secrets.choice(digits),
        secrets.choice(symbols),
        *(secrets.choice(all_chars) for _ in range(max(length - 4, 4))),
    ]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _send_employee_credentials_email(
    email: str,
    username: str,
    password: str,
    employee_id: str,
) -> None:
    """Queue an email with the employee's generated login password."""
    template = os.getenv("OMS_CREDENTIALS_EMAIL_TEMPLATE", "oms-employee-credentials")
    try:
        kathayati.notify(
            template=template,
            channel="resend",
            recipient=email,
            data={
                "username": username,
                "password": password,
                "employee_id": employee_id,
            },
            save_history=False,
        )
    except (kathayati.NotifyError, SQLAlchemyError, OSError, ValueError) as error:
        raise EmailDeliveryError("Employee credentials email could not be queued.") from error


def _register_auth_user(
    email: str,
    username: str,
    password: str,
    *,
    send_verification_otp: bool = True,
    is_active: bool = True,
) -> Identity:
    service = AuthService()
    with AuthSessionLocal() as auth_db:
        identity = service.register_user(auth_db, email, username, password)
        try:
            if send_verification_otp:
                issue_email_otp(auth_db, identity.user_id)
            if not is_active:
                service.deactivate_user(auth_db, identity.user_id)
        except Exception:
            auth_db.rollback()
            service.delete_user(auth_db, identity.user_id)
            raise
        return identity


def _delete_auth_user(user_id: UUID) -> None:
    service = AuthService()
    with AuthSessionLocal() as auth_db:
        service.delete_user(auth_db, user_id)


def _set_auth_user_active(user_id: UUID, is_active: bool) -> None:
    """Sync an employee's active state with Auth (deactivating revokes sessions)."""
    service = AuthService()
    with AuthSessionLocal() as auth_db:
        if not is_active:
            try:
                service.deactivate_user(auth_db, user_id)
            except AuthError as error:
                if "not found" not in str(error).lower():
                    raise
            return

        user = auth_db.query(AuthUser).filter(AuthUser.user_id == user_id).first()
        if user is not None and not user.is_active:
            user.is_active = True
            auth_db.commit()


async def sync_employee_active_with_auth(user_id: UUID, is_active: bool) -> None:
    """Asynchronously sync employee active state to Auth."""
    await run_in_threadpool(_set_auth_user_active, user_id, is_active)


async def _ensure_role_can_be_granted(actor_user_id: UUID, role_id: UUID) -> None:
    """Refuse a role the creator may not hand out, before any account exists."""
    async with ACMSessionFactory() as acm_db:
        try:
            await ensure_can_grant_role(acm_db, actor_user_id, role_id)
        except PermissionError as error:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not allowed to assign this role.",
            ) from error
        except LookupError as error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Role not found."
            ) from error


def generate_employee_id(
    user_id: UUID,
    departments: list[Department],
    date_of_joining: date | None = None,
) -> str:
    """Generate an employee ID in the format LA<DEPT3><MMYY><ID4>."""
    if not departments:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot generate employee ID without a department.",
        )
    dept_code = departments[0].name[:3].upper()
    join_date = date_of_joining or date.today()
    mmyy = join_date.strftime("%m%y")
    id_tail = str(user_id).replace("-", "")[-4:].upper()
    return f"LA{dept_code}{mmyy}{id_tail}"


async def create_employee_with_auth(
    db: AsyncSession,
    payload: EmployeeCreateRequest,
    *,
    actor_user_id: UUID,
) -> EmployeeCreateResponse:
    """Create an Auth identity, an OMS Employee record, and an ACM role assignment."""
    await _ensure_role_can_be_granted(actor_user_id, payload.role_id)
    if not payload.department_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot generate employee ID without a department.",
        )

    username = payload.username or f"{payload.first_name} {payload.last_name}".strip()

    unique_dept_ids = list(dict.fromkeys(payload.department_ids))
    result = await db.execute(select(Department).where(Department.id.in_(unique_dept_ids)))
    fetched_departments = list(result.scalars().all())
    dept_by_id = {dept.id: dept for dept in fetched_departments}
    missing_ids = [dept_id for dept_id in unique_dept_ids if dept_id not in dept_by_id]
    if missing_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Departments not found: {missing_ids}",
        )
    departments = [dept_by_id[dept_id] for dept_id in unique_dept_ids]

    raw_password = payload.password or _generate_random_password()

    try:
        identity = await run_in_threadpool(
            _register_auth_user,
            str(payload.email),
            username,
            raw_password,
            send_verification_otp=payload.send_verification_otp,
            is_active=payload.is_active,
        )
    except AuthError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message) from error
    except EmailDeliveryError as error:
        logger.error(
            "Employee verification email could not be queued: %s",
            type(error.__cause__ or error).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Verification email could not be delivered.",
        ) from error

    generated_employee_id = generate_employee_id(
        identity.user_id,
        departments,
        payload.date_of_joining,
    )

    if payload.password is None:
        try:
            await run_in_threadpool(
                _send_employee_credentials_email,
                str(payload.email),
                username,
                raw_password,
                generated_employee_id,
            )
        except EmailDeliveryError as error:
            # The underlying error can contain the generated password, so it is not logged.
            logger.error(
                "Credentials email for employee %s could not be queued: %s",
                generated_employee_id,
                type(error.__cause__ or error).__name__,
            )
            await run_in_threadpool(_delete_auth_user, identity.user_id)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Employee credentials email could not be delivered.",
            ) from error

    employee = Employee(
        user_id=identity.user_id,
        employee_id=generated_employee_id,
        interview_date=payload.interview_date,
        first_name=payload.first_name,
        middle_name=payload.middle_name,
        last_name=payload.last_name,
        gender=payload.gender,
        contact_no=payload.contact_no,
        alt_contact_no=payload.alt_contact_no,
        date_of_birth=payload.date_of_birth,
        pan=payload.pan,
        aadhar=payload.aadhar,
        current_address=payload.current_address,
        permanent_address=payload.permanent_address,
        bank_name=payload.bank_name,
        bank_account_no=payload.bank_account_no,
        bank_ifsc=payload.bank_ifsc,
        qualifications=payload.qualifications,
        passout_year=payload.passout_year,
        experience_years=payload.experience_years,
        last_salary=payload.last_salary,
        skills=payload.skills,
        designation=payload.designation,
        location=payload.location,
        date_of_joining=payload.date_of_joining,
        date_of_leaving=payload.date_of_leaving,
        is_active=payload.is_active,
        departments=departments,
        family_members=[
            FamilyMember(
                member_name=member.member_name,
                relation=member.relation,
                date_of_birth=member.date_of_birth,
                age=member.age,
                occupation=member.occupation,
            )
            for member in payload.family_members
        ],
    )

    try:
        db.add(employee)
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        await run_in_threadpool(_delete_auth_user, identity.user_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Employee with this identifier already exists.",
        ) from error
    except Exception:
        await db.rollback()
        await run_in_threadpool(_delete_auth_user, identity.user_id)
        raise

    async with ACMSessionFactory() as acm_db:
        try:
            await assign_role(
                acm_db, identity.user_id, payload.role_id, actor_user_id=actor_user_id
            )
            await acm_db.commit()
        except Exception as error:
            await acm_db.rollback()
            # Remove the login first: it is the part that must not survive a failure.
            await run_in_threadpool(_delete_auth_user, identity.user_id)
            await db.delete(employee)
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to assign ACM role to employee.",
            ) from error

    face_enrollment_url: str | None = None
    if payload.send_face_enrollment_link and payload.is_active:
        enrollment_link = await issue_face_enrollment_link(
            identity.user_id,
            email=str(payload.email),
            username=username,
            employee_code=generated_employee_id,
            send_email=True,
        )
        face_enrollment_url = enrollment_link.enrollment_url

    return EmployeeCreateResponse(
        user_id=identity.user_id,
        email=identity.email,
        username=identity.username,
        employee_id=employee.employee_id,
        first_name=employee.first_name,
        middle_name=employee.middle_name,
        last_name=employee.last_name,
        gender=employee.gender,
        designation=employee.designation,
        location=employee.location,
        is_active=employee.is_active,
        role_id=payload.role_id,
        department_ids=[dept.id for dept in departments],
        face_enrollment_url=face_enrollment_url,
    )
