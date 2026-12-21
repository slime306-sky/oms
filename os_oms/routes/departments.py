from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_acm.core.database import get_db as get_acm_db
from os_acm.integration import require_permission
from os_acm.services.access import check_permission, get_current_user
from os_oms.core.database import get_db
from os_oms.model.category import Category
from os_oms.model.department import Department, employee_departments
from os_oms.schema.departments import (
    CategoryCreate,
    CategoryResponse,
    CategoryUpdate,
    DepartmentCreate,
    DepartmentResponse,
    DepartmentUpdate,
)

router = APIRouter(prefix="/oms/departments", tags=["oms-departments"])


async def _ensure_department_access(
    db: AsyncSession,
    acm_db: AsyncSession,
    department_id: int,
    user_id: UUID,
    *,
    all_permission: str,
    detail: str,
) -> None:
    """Require membership or the given company-wide permission.

    The refusal is the same 404 a missing record gets, so it does not reveal what exists.
    """
    if await check_permission(acm_db, user_id, all_permission):
        return
    membership = await db.scalar(
        select(employee_departments.c.department_id).where(
            employee_departments.c.department_id == department_id,
            employee_departments.c.employee_user_id == user_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


@router.post("", response_model=DepartmentResponse, status_code=status.HTTP_201_CREATED)
async def create_department(
    payload: DepartmentCreate,
    _user=Depends(require_permission("oms.department.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> Department:
    """Create a department with optional categories."""
    department = Department(
        name=payload.name,
        categories=[
            Category(name=cat.name, description=cat.description) for cat in payload.categories
        ],
    )
    db.add(department)
    try:
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Department or duplicate category already exists.",
        ) from error
    result = await db.execute(
        select(Department)
        .options(selectinload(Department.categories))
        .where(Department.id == department.id)
    )
    return result.scalar_one()


@router.get("")
async def list_departments(
    user=Depends(
        require_permission(
            ["oms.department.list", "oms.department.list.all"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> dict[str, object]:
    """List all departments with oms.department.list.all, or only own departments with oms.department.list."""
    can_list_all = await check_permission(acm_db, user.id, "oms.department.list.all")
    query = select(Department).options(selectinload(Department.categories))
    if not can_list_all:
        query = query.join(
            employee_departments,
            employee_departments.c.department_id == Department.id,
        ).where(employee_departments.c.employee_user_id == user.id)

    result = await db.execute(query)
    departments = result.scalars().all()
    return {
        "requested_by": str(user.id),
        "departments": [
            DepartmentResponse.model_validate(dept).model_dump() for dept in departments
        ],
    }


@router.post(
    "/{department_id}/categories",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_department_category(
    department_id: int,
    payload: CategoryCreate,
    user=Depends(require_permission("oms.category.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Category:
    """Add a category to an existing department."""
    await _ensure_department_access(
        db,
        acm_db,
        department_id,
        user.id,
        all_permission="oms.category.manage.all",
        detail="Department not found.",
    )
    department = await db.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")

    category = Category(
        department_id=department_id,
        name=payload.name,
        description=payload.description,
    )
    db.add(category)
    try:
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Category already exists in this department.",
        ) from error
    await db.refresh(category)
    return category


@router.get("/{department_id}/categories", response_model=list[CategoryResponse])
async def list_department_categories(
    department_id: int,
    user=Depends(
        require_permission(
            ["oms.category.list", "oms.category.list.all"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> list[Category]:
    """List categories for any department with oms.category.list.all, or own department with oms.category.list."""
    department = await db.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")

    await _ensure_department_access(
        db,
        acm_db,
        department_id,
        user.id,
        all_permission="oms.category.list.all",
        detail="Department not found.",
    )

    result = await db.execute(select(Category).where(Category.department_id == department_id))
    return list(result.scalars().all())


@router.get("/{department_id}", response_model=DepartmentResponse)
async def read_department(
    department_id: int,
    user=Depends(require_permission("oms.department.read", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Department:
    """Read a department and its categories."""
    result = await db.execute(
        select(Department)
        .options(selectinload(Department.categories))
        .where(Department.id == department_id)
    )
    department = result.scalar_one_or_none()
    if department is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")
    await _ensure_department_access(
        db,
        acm_db,
        department_id,
        user.id,
        all_permission="oms.department.list.all",
        detail="Department not found.",
    )
    return department


@router.patch("/{department_id}", response_model=DepartmentResponse)
async def update_department(
    department_id: int,
    payload: DepartmentUpdate,
    user=Depends(require_permission("oms.department.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Department:
    """Update a department."""
    await _ensure_department_access(
        db,
        acm_db,
        department_id,
        user.id,
        all_permission="oms.department.manage.all",
        detail="Department not found.",
    )
    result = await db.execute(
        select(Department)
        .options(selectinload(Department.categories))
        .where(Department.id == department_id)
    )
    department = result.scalar_one_or_none()
    if department is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(department, field, value)

    try:
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Department name already exists.",
        ) from error

    refreshed = await db.execute(
        select(Department)
        .options(selectinload(Department.categories))
        .where(Department.id == department_id)
    )
    return refreshed.scalar_one()


@router.delete("/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_department(
    department_id: int,
    user=Depends(require_permission("oms.department.delete", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Response:
    """Delete a department (and cascade its categories)."""
    await _ensure_department_access(
        db,
        acm_db,
        department_id,
        user.id,
        all_permission="oms.department.manage.all",
        detail="Department not found.",
    )
    department = await db.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")
    await db.delete(department)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{department_id}/categories/{category_id}",
    response_model=CategoryResponse,
)
async def read_department_category(
    department_id: int,
    category_id: int,
    user=Depends(require_permission("oms.category.read", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Category:
    """Read a single category belonging to a department."""
    result = await db.execute(
        select(Category).where(
            Category.id == category_id,
            Category.department_id == department_id,
        )
    )
    category = result.scalar_one_or_none()
    if category is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found.")
    await _ensure_department_access(
        db,
        acm_db,
        department_id,
        user.id,
        all_permission="oms.category.list.all",
        detail="Category not found.",
    )
    return category


@router.patch(
    "/{department_id}/categories/{category_id}",
    response_model=CategoryResponse,
)
async def update_department_category(
    department_id: int,
    category_id: int,
    payload: CategoryUpdate,
    user=Depends(require_permission("oms.category.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Category:
    """Update a category belonging to a department."""
    await _ensure_department_access(
        db,
        acm_db,
        department_id,
        user.id,
        all_permission="oms.category.manage.all",
        detail="Category not found.",
    )
    result = await db.execute(
        select(Category).where(
            Category.id == category_id,
            Category.department_id == department_id,
        )
    )
    category = result.scalar_one_or_none()
    if category is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found.")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(category, field, value)

    try:
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Category already exists in this department.",
        ) from error
    await db.refresh(category)
    return category


@router.delete(
    "/{department_id}/categories/{category_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_department_category(
    department_id: int,
    category_id: int,
    user=Depends(require_permission("oms.category.delete", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Response:
    """Delete a category belonging to a department."""
    await _ensure_department_access(
        db,
        acm_db,
        department_id,
        user.id,
        all_permission="oms.category.manage.all",
        detail="Category not found.",
    )
    result = await db.execute(
        select(Category).where(
            Category.id == category_id,
            Category.department_id == department_id,
        )
    )
    category = result.scalar_one_or_none()
    if category is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found.")
    await db.delete(category)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
