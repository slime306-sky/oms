from datetime import date
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_oms.model.customer import Customer
from os_oms.model.dar import DarEntry, DarSalesEntry, DarTaskEntry, DarType, SalesLeadType
from os_oms.model.department import Department, employee_departments
from os_oms.model.employee import Employee
from os_oms.schema.dar import DarSalesCreate, DarTaskCreate, DarUpdate


async def _validate_reporty_and_department(
    db: AsyncSession,
    reporty_id: UUID,
    department_id: int,
) -> tuple[Employee, Department]:
    employee = await db.get(Employee, reporty_id)
    if employee is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Reporty employee not found.",
        )
    if not employee.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive employee cannot submit DAR.",
        )
    department = await db.get(Department, department_id)
    if department is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found.",
        )
    membership = await db.scalar(
        select(employee_departments.c.department_id).where(
            employee_departments.c.employee_user_id == reporty_id,
            employee_departments.c.department_id == department_id,
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Employee is not assigned to this department.",
        )
    return employee, department


async def _next_sr_no_and_custom_id(
    db: AsyncSession,
    employee: Employee,
) -> tuple[int, str]:
    max_sr = await db.scalar(select(func.max(DarEntry.sr_no)))
    next_sr = (max_sr or 0) + 1
    reporty_code = employee.employee_id or str(employee.user_id).replace("-", "")[-4:].upper()
    date_code = date.today().strftime("%d%m%y")
    custom_id = f"{reporty_code}{date_code}{next_sr:03d}"
    return next_sr, custom_id


def ensure_dar_unlocked(entry: DarEntry) -> None:
    if (
        entry.dar_type == DarType.TASK
        and entry.task_detail is not None
        and entry.task_detail.lock_in_recorder
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task DAR entry is locked in recorder and cannot be modified.",
        )


async def load_dar_entry(
    db: AsyncSession, dar_id: UUID, *, for_update: bool = False
) -> DarEntry | None:
    query = (
        select(DarEntry)
        .options(
            selectinload(DarEntry.sales_detail).selectinload(DarSalesEntry.customer),
            selectinload(DarEntry.task_detail),
        )
        .where(DarEntry.id == dar_id)
    )
    if for_update:
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one_or_none()


async def create_sales_dar(
    db: AsyncSession,
    payload: DarSalesCreate,
    default_reporty_id: UUID,
) -> DarEntry:
    reporty_id = payload.reporty_id or default_reporty_id
    employee, _department = await _validate_reporty_and_department(
        db, reporty_id, payload.department_id
    )

    if payload.lead_type == SalesLeadType.NEW:
        customer_data = payload.customer
        assert customer_data is not None
        customer = Customer(
            name=customer_data.name,
            contact_person=customer_data.contact_person,
            area=customer_data.area,
            village_city=customer_data.village_city,
            contact_details=customer_data.contact_details,
            site_address=customer_data.site_address,
            source=customer_data.source or payload.source,
            category=customer_data.category or payload.category,
            customer_type=customer_data.customer_type or payload.sales_type,
            remark=customer_data.remark or payload.remark,
            requirement=customer_data.requirement or payload.requirement,
        )
        db.add(customer)
        await db.flush()
        customer_id = customer.id
    else:
        assert payload.customer_id is not None
        existing_customer = await db.get(Customer, payload.customer_id)
        if existing_customer is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Customer not found.",
            )
        customer_id = existing_customer.id

    sr_no, custom_id = await _next_sr_no_and_custom_id(db, employee)

    entry = DarEntry(
        custom_id=custom_id,
        sr_no=sr_no,
        activity_date=payload.activity_date,
        reporty_id=reporty_id,
        department_id=payload.department_id,
        dar_type=DarType.SALES,
        title=payload.title,
        description=payload.description,
        location=payload.location,
        activity_time=payload.activity_time,
        sales_detail=DarSalesEntry(
            lead_type=payload.lead_type,
            customer_id=customer_id,
            category=payload.category,
            sales_type=payload.sales_type,
            activity=payload.activity,
            followup_action=payload.followup_action,
            response=payload.response,
            source=payload.source,
            remark=payload.remark,
            requirement=payload.requirement,
        ),
    )
    db.add(entry)
    await db.commit()

    loaded = await load_dar_entry(db, entry.id)
    assert loaded is not None
    return loaded


async def create_task_dar(
    db: AsyncSession,
    payload: DarTaskCreate,
    default_reporty_id: UUID,
) -> DarEntry:
    reporty_id = payload.reporty_id or default_reporty_id
    employee, _department = await _validate_reporty_and_department(
        db, reporty_id, payload.department_id
    )

    sr_no, custom_id = await _next_sr_no_and_custom_id(db, employee)

    entry = DarEntry(
        custom_id=custom_id,
        sr_no=sr_no,
        activity_date=payload.activity_date,
        reporty_id=reporty_id,
        department_id=payload.department_id,
        dar_type=DarType.TASK,
        title=payload.title,
        description=payload.description,
        location=payload.location,
        activity_time=payload.activity_time,
        task_detail=DarTaskEntry(
            task_id=payload.task_id,
            activity_form=payload.activity_form,
            lock_in_recorder=payload.lock_in_recorder,
        ),
    )
    db.add(entry)
    await db.commit()

    loaded = await load_dar_entry(db, entry.id)
    assert loaded is not None
    return loaded


async def update_dar_entry(
    db: AsyncSession,
    entry: DarEntry,
    payload: DarUpdate,
) -> DarEntry:
    ensure_dar_unlocked(entry)

    data = payload.model_dump(exclude_unset=True)
    sales_update = data.pop("sales_detail", None)
    task_update = data.pop("task_detail", None)

    if "reporty_id" in data or "department_id" in data:
        target_reporty_id = data.get("reporty_id", entry.reporty_id)
        target_department_id = data.get("department_id", entry.department_id)
        await _validate_reporty_and_department(db, target_reporty_id, target_department_id)

    for field, value in data.items():
        setattr(entry, field, value)

    if sales_update is not None:
        if entry.dar_type != DarType.SALES or entry.sales_detail is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="sales_detail can only be updated on a sales DAR entry.",
            )
        for field, value in sales_update.items():
            setattr(entry.sales_detail, field, value)

    if task_update is not None:
        if entry.dar_type != DarType.TASK or entry.task_detail is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="task_detail can only be updated on a task DAR entry.",
            )
        for field, value in task_update.items():
            setattr(entry.task_detail, field, value)

    await db.commit()
    loaded = await load_dar_entry(db, entry.id)
    assert loaded is not None
    return loaded
