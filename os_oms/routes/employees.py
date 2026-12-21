from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_acm.core.database import get_db as get_acm_db
from os_acm.integration import require_permission
from os_acm.services.access import check_permission, get_current_user
try:
    from os_acm.services.roles import ensure_can_change_account_status
except ImportError:
    async def ensure_can_change_account_status(*args, **kwargs) -> None:
        return None
from os_oms.core.database import get_db
from os_oms.model.department import Department
from os_oms.model.employee import Employee
from os_oms.model.family_member import FamilyMember
from os_oms.schema.employees import (
    EmployeeCreateRequest,
    EmployeeCreateResponse,
    EmployeeDetailResponse,
    EmployeeUpdateRequest,
    FamilyMemberCreate,
    FamilyMemberResponse,
    FamilyMemberUpdate,
)
from os_oms.services.employees import (
    create_employee_with_auth,
    sync_employee_active_with_auth,
)
from os_oms.services.work_records import cancel_pending_checks

router = APIRouter(prefix="/oms/employees", tags=["oms-employees"])


# Everything else on an employee record is maintained by HR (oms.employee.manage.all).
SELF_EDITABLE_FIELDS = {
    "contact_no",
    "alt_contact_no",
    "current_address",
    "permanent_address",
    "qualifications",
    "skills",
}


async def _ensure_employee_access(
    acm_db: AsyncSession,
    current_user_id: UUID,
    target_user_id: UUID,
    *,
    write: bool = False,
) -> None:
    if target_user_id == current_user_id:
        return
    permission = "oms.employee.manage.all" if write else "oms.employee.list"
    if not await check_permission(acm_db, current_user_id, permission):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")


async def _ensure_can_change_login(
    acm_db: AsyncSession, current_user_id: UUID, target_user_id: UUID
) -> None:
    """Disabling or restoring a login needs its own permission and enough seniority."""
    if not await check_permission(acm_db, current_user_id, "oms.employee.delete"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not allowed to activate or deactivate employees.",
        )
    try:
        await ensure_can_change_account_status(acm_db, current_user_id, target_user_id)
    except PermissionError as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error)) from error


async def _save_with_login_status(
    db: AsyncSession, user_id: UUID, *, is_active: bool, previous: bool
) -> None:
    """Commit the employee record and its login together, or leave both as they were."""
    if not is_active:
        await cancel_pending_checks(db, user_id)
    await db.flush()
    await sync_employee_active_with_auth(user_id, is_active)
    try:
        await db.commit()
    except Exception:
        await sync_employee_active_with_auth(user_id, previous)
        raise


def _to_employee_detail(employee: Employee) -> EmployeeDetailResponse:
    return EmployeeDetailResponse(
        user_id=employee.user_id,
        employee_id=employee.employee_id,
        interview_date=employee.interview_date,
        first_name=employee.first_name,
        middle_name=employee.middle_name,
        last_name=employee.last_name,
        gender=employee.gender,
        contact_no=employee.contact_no,
        alt_contact_no=employee.alt_contact_no,
        date_of_birth=employee.date_of_birth,
        current_address=employee.current_address,
        permanent_address=employee.permanent_address,
        qualifications=employee.qualifications,
        passout_year=employee.passout_year,
        experience_years=employee.experience_years,
        last_salary=employee.last_salary,
        skills=employee.skills,
        designation=employee.designation,
        location=employee.location,
        date_of_joining=employee.date_of_joining,
        date_of_leaving=employee.date_of_leaving,
        is_active=employee.is_active,
        department_ids=[dept.id for dept in employee.departments],
        family_members=[
            FamilyMemberResponse.model_validate(member) for member in employee.family_members
        ],
    )


@router.post("", response_model=EmployeeCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_employee(
    payload: EmployeeCreateRequest,
    user=Depends(require_permission("oms.employee.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> EmployeeCreateResponse:
    """Create an Auth user, an OMS Employee record, and an ACM role the caller may grant."""
    return await create_employee_with_auth(db, payload, actor_user_id=user.id)


@router.get("")
async def list_employees(
    user=Depends(require_permission("oms.employee.list", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """List employees in OMS (requires oms.employee.list)."""
    result = await db.execute(select(Employee))
    employees = result.scalars().all()
    return {
        "requested_by": str(user.id),
        "employees": [
            {
                "user_id": str(emp.user_id),
                "employee_id": emp.employee_id,
                "first_name": emp.first_name,
                "last_name": emp.last_name,
                "designation": emp.designation,
                "is_active": emp.is_active,
            }
            for emp in employees
        ],
    }


@router.get("/me")
async def get_my_employee_profile(
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Return the authenticated Auth user's OMS employee profile, if present."""
    employee = await db.get(Employee, user.id)
    return {
        "user_id": str(user.id),
        "username": getattr(user, "username", None),
        "email": getattr(user, "email", None),
        "employee": (
            {
                "employee_id": employee.employee_id,
                "first_name": employee.first_name,
                "last_name": employee.last_name,
                "designation": employee.designation,
                "is_active": employee.is_active,
            }
            if employee
            else None
        ),
    }


@router.get("/{user_id}", response_model=EmployeeDetailResponse)
async def read_employee(
    user_id: UUID,
    user=Depends(require_permission("oms.employee.read", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> EmployeeDetailResponse:
    """Read an OMS employee by Auth user_id."""
    await _ensure_employee_access(acm_db, user.id, user_id)
    result = await db.execute(
        select(Employee)
        .options(selectinload(Employee.departments), selectinload(Employee.family_members))
        .where(Employee.user_id == user_id)
    )
    employee = result.scalar_one_or_none()
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")
    return _to_employee_detail(employee)


@router.patch("/{user_id}", response_model=EmployeeDetailResponse)
async def update_employee(
    user_id: UUID,
    payload: EmployeeUpdateRequest,
    user=Depends(require_permission("oms.employee.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> EmployeeDetailResponse:
    """Update an OMS employee. Without oms.employee.manage.all, only own contact details."""
    await _ensure_employee_access(acm_db, user.id, user_id, write=True)
    updates = payload.model_dump(exclude_unset=True)
    protected = sorted(set(updates) - SELF_EDITABLE_FIELDS)
    if protected and not await check_permission(acm_db, user.id, "oms.employee.manage.all"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"These fields can only be changed by HR: {', '.join(protected)}.",
        )

    result = await db.execute(
        select(Employee)
        .options(selectinload(Employee.departments), selectinload(Employee.family_members))
        .where(Employee.user_id == user_id)
        .with_for_update()
    )
    employee = result.scalar_one_or_none()
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")

    prev_is_active = employee.is_active
    login_changes = updates.get("is_active", prev_is_active) != prev_is_active
    if login_changes:
        await _ensure_can_change_login(acm_db, user.id, user_id)

    department_ids = updates.pop("department_ids", None)
    if department_ids is not None:
        dept_result = await db.execute(select(Department).where(Department.id.in_(department_ids)))
        departments = list(dept_result.scalars().all())
        found_ids = {dept.id for dept in departments}
        missing_ids = [dept_id for dept_id in department_ids if dept_id not in found_ids]
        if missing_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Departments not found: {missing_ids}",
            )
        employee.departments = departments

    for field, value in updates.items():
        setattr(employee, field, value)

    try:
        if login_changes:
            await _save_with_login_status(
                db, user_id, is_active=employee.is_active, previous=prev_is_active
            )
        else:
            await db.commit()
    except IntegrityError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Employee with this identifier already exists.",
        ) from error
    except Exception:
        await db.rollback()
        raise

    refreshed = await db.execute(
        select(Employee)
        .options(selectinload(Employee.departments), selectinload(Employee.family_members))
        .where(Employee.user_id == user_id)
    )
    return _to_employee_detail(refreshed.scalar_one())


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_employee(
    user_id: UUID,
    user=Depends(require_permission("oms.employee.delete", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Response:
    """Soft-delete an OMS employee and deactivate their Auth account."""
    await _ensure_employee_access(acm_db, user.id, user_id, write=True)
    await _ensure_can_change_login(acm_db, user.id, user_id)
    employee = await db.get(Employee, user_id, with_for_update=True)
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")

    prev_is_active = employee.is_active
    employee.is_active = False
    if employee.date_of_leaving is None:
        employee.date_of_leaving = date.today()

    try:
        await _save_with_login_status(db, user_id, is_active=False, previous=prev_is_active)
    except Exception:
        await db.rollback()
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{user_id}/family-members",
    response_model=FamilyMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_family_member(
    user_id: UUID,
    payload: FamilyMemberCreate,
    user=Depends(require_permission("oms.family_member.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> FamilyMember:
    """Add a family member to an OMS employee."""
    await _ensure_employee_access(acm_db, user.id, user_id, write=True)
    employee = await db.get(Employee, user_id)
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")

    member = FamilyMember(
        employee_user_id=user_id,
        member_name=payload.member_name,
        relation=payload.relation,
        date_of_birth=payload.date_of_birth,
        age=payload.age,
        occupation=payload.occupation,
    )
    db.add(member)
    await db.commit()
    await db.refresh(member)
    return member


@router.get("/{user_id}/family-members", response_model=list[FamilyMemberResponse])
async def list_family_members(
    user_id: UUID,
    user=Depends(require_permission("oms.family_member.list", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> list[FamilyMember]:
    """List family members for an OMS employee."""
    await _ensure_employee_access(acm_db, user.id, user_id)
    employee = await db.get(Employee, user_id)
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")

    result = await db.execute(
        select(FamilyMember).where(FamilyMember.employee_user_id == user_id)
    )
    return list(result.scalars().all())


@router.patch(
    "/{user_id}/family-members/{member_id}",
    response_model=FamilyMemberResponse,
)
async def update_family_member(
    user_id: UUID,
    member_id: int,
    payload: FamilyMemberUpdate,
    user=Depends(require_permission("oms.family_member.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> FamilyMember:
    """Update a family member belonging to an OMS employee."""
    await _ensure_employee_access(acm_db, user.id, user_id, write=True)
    result = await db.execute(
        select(FamilyMember).where(
            FamilyMember.id == member_id,
            FamilyMember.employee_user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Family member not found."
        )

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(member, field, value)

    await db.commit()
    await db.refresh(member)
    return member


@router.delete(
    "/{user_id}/family-members/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_family_member(
    user_id: UUID,
    member_id: int,
    user=Depends(require_permission("oms.family_member.delete", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Response:
    """Delete a family member belonging to an OMS employee."""
    await _ensure_employee_access(acm_db, user.id, user_id, write=True)
    result = await db.execute(
        select(FamilyMember).where(
            FamilyMember.id == member_id,
            FamilyMember.employee_user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Family member not found."
        )
    await db.delete(member)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
