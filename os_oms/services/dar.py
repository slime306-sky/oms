from datetime import UTC, date, datetime, time
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_crm.integration import (
    CRMIngestRejected,
    DarActivity,
    DarCorrectionEvent,
    DarCustomer,
    DarSalesEvent,
    DarVoidEvent,
    ingest_dar_correction,
    ingest_dar_sales,
    void_dar_activity,
)
from os_oms.model.dar import DarEntry, DarSalesEntry, DarTaskEntry, DarType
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
            selectinload(DarEntry.sales_detail),
            selectinload(DarEntry.task_detail),
        )
        .where(DarEntry.id == dar_id)
    )
    if for_update:
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one_or_none()


ACTIVITY_FIELDS = (
    "channel",
    "execution_status",
    "type_code",
    "location_code",
    "category_code",
    "activity_code",
    "followup_action_code",
    "response_code",
    "remark",
    "followup_due_at",
)

_IDEMPOTENCY_NAMESPACE = uuid5(NAMESPACE_URL, "os-oms/dar-sales")


def crm_http_error(error: CRMIngestRejected) -> HTTPException:
    """Pass CRM's rejection to the DAR client; nothing was saved."""
    detail: dict[str, object] = {"code": error.code, "message": error.message}
    if error.field_errors:
        detail["field_errors"] = error.field_errors
    return HTTPException(status_code=error.status_code, detail=detail)


def _occurred_at(activity_date: date, activity_time: time | None) -> datetime:
    when = activity_time or datetime.now(UTC).time().replace(microsecond=0)
    return datetime.combine(activity_date, when.replace(tzinfo=None), tzinfo=UTC)


def _dar_activity(values: dict[str, object], occurred_at: datetime) -> DarActivity:
    return DarActivity(
        **{field: values.get(field) for field in ACTIVITY_FIELDS}, occurred_at=occurred_at
    )


async def _find_by_idempotency_key(db: AsyncSession, key: str) -> DarEntry | None:
    entry_id = await db.scalar(
        select(DarSalesEntry.dar_entry_id).where(DarSalesEntry.idempotency_key == key)
    )
    return await load_dar_entry(db, entry_id) if entry_id is not None else None


async def create_sales_dar(
    db: AsyncSession,
    payload: DarSalesCreate,
    default_reporty_id: UUID,
    *,
    acm_db: AsyncSession | None = None,
    idempotency_key: str | None = None,
) -> DarEntry:
    """Record the DAR in CRM first; save it in OMS only if CRM accepts it."""
    reporty_id = payload.reporty_id or default_reporty_id
    employee, _department = await _validate_reporty_and_department(
        db, reporty_id, payload.department_id
    )

    scoped_key = f"{reporty_id}:{idempotency_key}" if idempotency_key else None
    if scoped_key is not None:
        existing = await _find_by_idempotency_key(db, scoped_key)
        if existing is not None:
            return existing
        # Same key → same DAR id → CRM sees an identical event and replays its receipt.
        dar_id = uuid5(_IDEMPOTENCY_NAMESPACE, scoped_key)
    else:
        dar_id = uuid4()

    values = payload.model_dump()
    event = DarSalesEvent(
        event_id=f"dar:{dar_id}",
        dar_entry_id=dar_id,
        reporter_id=reporty_id,
        lead_type=payload.lead_type.value,
        customer=DarCustomer(**payload.customer.model_dump()) if payload.customer else None,
        customer_id=payload.customer_id,
        source_code=payload.source_code,
        application_type_code=payload.application_type_code,
        requirement=payload.requirement,
        activity=_dar_activity(values, _occurred_at(payload.activity_date, payload.activity_time)),
    )
    try:
        result = await ingest_dar_sales(event, acm_session=acm_db)
    except CRMIngestRejected as error:
        raise crm_http_error(error) from None

    sr_no, custom_id = await _next_sr_no_and_custom_id(db, employee)

    entry = DarEntry(
        id=dar_id,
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
            customer_id=result.customer_id,
            crm_inquiry_id=result.inquiry_id,
            crm_inquiry_no=result.inquiry_no,
            crm_activity_id=result.activity_id,
            idempotency_key=scoped_key,
            source_code=payload.source_code,
            application_type_code=payload.application_type_code,
            requirement=payload.requirement,
            **{field: values.get(field) for field in ACTIVITY_FIELDS},
        ),
    )
    db.add(entry)
    await db.commit()

    loaded = await load_dar_entry(db, entry.id)
    assert loaded is not None
    return loaded


async def correct_sales_in_crm(
    entry: DarEntry,
    changes: dict[str, object],
    actor_id: UUID,
    *,
    acm_db: AsyncSession | None = None,
) -> UUID | None:
    """Send a sales-field edit to CRM as a correction; returns the new CRM activity id."""
    detail = entry.sales_detail
    merged = {field: getattr(detail, field) for field in ACTIVITY_FIELDS}
    merged.update(changes)
    event = DarCorrectionEvent(
        event_id=f"dar:{entry.id}:correction:{uuid4()}",
        dar_entry_id=entry.id,
        reporter_id=actor_id,
        activity=_dar_activity(merged, _occurred_at(entry.activity_date, entry.activity_time)),
    )
    try:
        result = await ingest_dar_correction(event, acm_session=acm_db)
    except CRMIngestRejected as error:
        raise crm_http_error(error) from None
    return result.activity_id


async def void_sales_in_crm(
    entry: DarEntry, actor_id: UUID, *, acm_db: AsyncSession | None = None
) -> None:
    """Before deleting a sales DAR, void its CRM activity (refused for the intake DAR)."""
    event = DarVoidEvent(
        event_id=f"dar:{entry.id}:void",
        dar_entry_id=entry.id,
        reporter_id=actor_id,
        reason="DAR entry deleted in OMS",
    )
    try:
        await void_dar_activity(event, acm_session=acm_db)
    except CRMIngestRejected as error:
        if error.code != "not_found":  # nothing active in CRM: deleting is safe
            raise crm_http_error(error) from None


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
    *,
    actor_id: UUID | None = None,
    acm_db: AsyncSession | None = None,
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
        if sales_update:
            # CRM records the correction first; OMS mirrors it only if CRM accepts it.
            new_activity_id = await correct_sales_in_crm(
                entry, sales_update, actor_id or entry.reporty_id, acm_db=acm_db
            )
            for field, value in sales_update.items():
                setattr(entry.sales_detail, field, value)
            entry.sales_detail.crm_activity_id = new_activity_id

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
