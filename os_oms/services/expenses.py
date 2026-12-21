from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_acm.services.access import get_user_role_level
from os_oms.core.config import settings
from os_oms.model.dar import DarEntry, DarSalesEntry
from os_oms.model.department import Department, employee_departments
from os_oms.model.employee import Employee
from os_oms.model.expense import Expense, ExpenseAttachment, ExpenseStatus
from os_oms.schema.expenses import (
    ExpenseCreate,
    ExpenseReviewRequest,
    ExpenseUpdate,
)
from os_oms.utils.uploads import discard_uploads, store_uploads


def _storage_root() -> Path:
    return Path(settings.expense_attachment_storage_dir).resolve()


def _resolve_attachment_path(attachment: ExpenseAttachment) -> Path | None:
    root = _storage_root()
    path = (root / attachment.storage_path).resolve()
    return path if path.is_relative_to(root) else None


def _record_change(expense: Expense, user_id: UUID) -> None:
    """Note who changed the expense and make any review of the earlier version invalid."""
    expense.updated_by = user_id
    expense.version += 1


def _compute_totals(expense: Expense) -> None:
    travel_and_other = (
        Decimal(expense.self_drive_fare or 0)
        + Decimal(expense.train_fare or 0)
        + Decimal(expense.bus_fare or 0)
        + Decimal(expense.auto_fare or 0)
        + Decimal(expense.taxi_fare or 0)
        + Decimal(expense.outside_stay or 0)
        + Decimal(expense.misc_expense or 0)
    )
    da = Decimal(expense.da_amount or 0)
    advance = Decimal(expense.advance_amount or 0)

    expense.total = travel_and_other
    expense.grand_total = travel_and_other + da
    expense.net_payable = expense.grand_total - advance


async def _validate_reporty_and_department(
    db: AsyncSession,
    reporty_id: UUID,
    department_id: int | None,
) -> None:
    employee = await db.get(Employee, reporty_id)
    if employee is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Reporty employee not found.",
        )
    if not employee.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive employees cannot submit expenses.",
        )

    if department_id is not None:
        department = await db.get(Department, department_id)
        if department is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Department not found.",
            )
        membership = (
            await db.execute(
                select(employee_departments.c.department_id).where(
                    employee_departments.c.employee_user_id == reporty_id,
                    employee_departments.c.department_id == department_id,
                )
            )
        ).first()
        if membership is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Employee is not assigned to the selected department.",
            )


async def _load_dar_for_autofill(
    db: AsyncSession,
    dar_entry_id: UUID,
    reporty_id: UUID,
    *,
    can_manage_all: bool,
) -> DarEntry:
    dar_entry = (
        await db.execute(
            select(DarEntry)
            .options(
                selectinload(DarEntry.sales_detail).selectinload(DarSalesEntry.customer)
            )
            .where(DarEntry.id == dar_entry_id)
        )
    ).scalar_one_or_none()

    if dar_entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Linked DAR entry not found.",
        )
    if not can_manage_all and dar_entry.reporty_id != reporty_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot link an expense to another employee's DAR entry.",
        )
    return dar_entry


async def load_expense_with_attachments(
    db: AsyncSession,
    expense_id: UUID,
    *,
    for_update: bool = False,
) -> Expense | None:
    query = (
        select(Expense)
        .options(selectinload(Expense.attachments))
        .where(Expense.id == expense_id)
        .execution_options(populate_existing=True)
    )
    if for_update:
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one_or_none()


async def create_expense(
    db: AsyncSession,
    payload: ExpenseCreate,
    *,
    current_user_id: UUID,
    can_manage_all: bool,
) -> Expense:
    if (
        payload.reporty_id is not None
        and payload.reporty_id != current_user_id
        and not can_manage_all
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot create an expense on behalf of another employee.",
        )

    reporty_id = payload.reporty_id or current_user_id

    dar_entry: DarEntry | None = None
    if payload.dar_entry_id is not None:
        dar_entry = await _load_dar_for_autofill(
            db,
            payload.dar_entry_id,
            reporty_id,
            can_manage_all=can_manage_all,
        )

    department_id = (
        payload.department_id
        if payload.department_id is not None
        else (dar_entry.department_id if dar_entry is not None else None)
    )
    await _validate_reporty_and_department(db, reporty_id, department_id)

    expense_date = payload.expense_date
    if expense_date is None:
        expense_date = dar_entry.activity_date if dar_entry is not None else date.today()

    call_id = payload.call_id
    location = payload.location
    activity = payload.activity
    call_name = payload.call_name
    area = payload.area
    city = payload.city

    if dar_entry is not None:
        if call_id is None:
            call_id = dar_entry.custom_id
        if location is None:
            location = dar_entry.location
        if activity is None:
            if dar_entry.sales_detail is not None:
                activity = dar_entry.sales_detail.activity
            else:
                activity = dar_entry.title
        if dar_entry.sales_detail is not None and dar_entry.sales_detail.customer is not None:
            customer = dar_entry.sales_detail.customer
            if call_name is None:
                call_name = customer.name or customer.contact_person
            if area is None:
                area = customer.area
            if city is None:
                city = customer.village_city

    expense = Expense(
        dar_entry_id=dar_entry.id if dar_entry is not None else None,
        call_id=call_id,
        expense_date=expense_date,
        reporty_id=reporty_id,
        department_id=department_id,
        location=location,
        activity=activity,
        call_name=call_name,
        area=area,
        city=city,
        bill_number=payload.bill_number,
        bill_notes=payload.bill_notes,
        self_drive_kms=payload.self_drive_kms,
        self_drive_fare=payload.self_drive_fare,
        train_fare=payload.train_fare,
        bus_fare=payload.bus_fare,
        auto_fare=payload.auto_fare,
        taxi_fare=payload.taxi_fare,
        outside_stay=payload.outside_stay,
        misc_expense=payload.misc_expense,
        da_amount=payload.da_amount,
        advance_amount=payload.advance_amount,
        status=ExpenseStatus.PENDING,
        created_by=current_user_id,
        updated_by=current_user_id,
        version=1,
    )
    _compute_totals(expense)
    db.add(expense)
    await db.commit()

    loaded = await load_expense_with_attachments(db, expense.id)
    assert loaded is not None
    return loaded


async def update_expense(
    db: AsyncSession,
    expense: Expense,
    payload: ExpenseUpdate,
    *,
    current_user_id: UUID,
    can_manage_all: bool,
) -> Expense:
    if expense.status != ExpenseStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only pending expenses can be edited.",
        )

    updates = payload.model_dump(exclude_unset=True)

    if "dar_entry_id" in updates and updates["dar_entry_id"] is not None:
        await _load_dar_for_autofill(
            db,
            updates["dar_entry_id"],
            expense.reporty_id,
            can_manage_all=can_manage_all,
        )

    if "department_id" in updates:
        await _validate_reporty_and_department(
            db, expense.reporty_id, updates["department_id"]
        )

    for field, value in updates.items():
        setattr(expense, field, value)

    _compute_totals(expense)
    _record_change(expense, current_user_id)
    await db.commit()

    loaded = await load_expense_with_attachments(db, expense.id)
    assert loaded is not None
    return loaded


async def delete_expense(db: AsyncSession, expense: Expense) -> None:
    if expense.status != ExpenseStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only pending expenses can be deleted.",
        )

    paths = [
        path for item in expense.attachments if (path := _resolve_attachment_path(item)) is not None
    ]
    directory = _storage_root() / str(expense.id)
    await db.delete(expense)
    await db.commit()
    discard_uploads(directory, paths)


async def review_expense(
    db: AsyncSession,
    acm_db: AsyncSession,
    expense: Expense,
    payload: ExpenseReviewRequest,
    *,
    reviewer_id: UUID,
) -> Expense:
    if expense.status != ExpenseStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Expense is already {expense.status.value}.",
        )

    if payload.version != expense.version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This expense changed after you opened it. Review the current version.",
        )

    if reviewer_id == expense.reporty_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot approve or reject your own expense.",
        )
    if reviewer_id in (expense.created_by, expense.updated_by):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot approve or reject an expense that you entered or edited.",
        )

    reviewer_level = await get_user_role_level(acm_db, reviewer_id)
    # Both the employee who is paid and the person who entered the claim count as submitters.
    submitter_levels = [
        await get_user_role_level(acm_db, submitter_id)
        for submitter_id in {expense.reporty_id, expense.created_by} - {None}
    ]

    if reviewer_level <= max(submitter_levels):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Your role hierarchy level must be higher than the submitter's "
                "level to review this expense."
            ),
        )

    expense.status = (
        ExpenseStatus.APPROVED
        if payload.decision == "approved"
        else ExpenseStatus.REJECTED
    )
    expense.reviewed_by = reviewer_id
    expense.reviewed_at = datetime.now(UTC)
    expense.review_comment = payload.comment

    await db.commit()
    loaded = await load_expense_with_attachments(db, expense.id)
    assert loaded is not None
    return loaded


async def upload_expense_attachments(
    db: AsyncSession,
    expense: Expense,
    files: list[UploadFile],
    *,
    uploaded_by: UUID,
) -> list[ExpenseAttachment]:
    if expense.status != ExpenseStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Attachments can only be added to pending expenses.",
        )

    root = _storage_root()
    uploads = await store_uploads(
        files,
        storage_root=root,
        record_id=expense.id,
        existing_count=len(expense.attachments),
        max_file_bytes=settings.expense_attachment_max_file_size_bytes,
        allow_documents=False,
        fallback_name="receipt",
    )
    try:
        created = [
            ExpenseAttachment(
                expense_id=expense.id,
                file_name=upload.original_filename,
                content_type=upload.content_type,
                file_size=upload.file_size,
                storage_path=f"{expense.id}/{upload.stored_filename}",
                uploaded_by=uploaded_by,
            )
            for upload in uploads
        ]
        db.add_all(created)
        _record_change(expense, uploaded_by)
        await db.commit()
    except BaseException:
        discard_uploads(root / str(expense.id), uploads)
        raise
    for item in created:
        await db.refresh(item)
    return created


def resolve_expense_attachment_file(attachment: ExpenseAttachment) -> Path:
    file_path = _resolve_attachment_path(attachment)
    if file_path is None or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attachment file not found on disk.",
        )
    return file_path


async def delete_expense_attachment(
    db: AsyncSession,
    expense: Expense,
    attachment_id: UUID,
    *,
    current_user_id: UUID,
) -> None:
    if expense.status != ExpenseStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Attachments can only be removed from pending expenses.",
        )

    attachment = next(
        (item for item in expense.attachments if item.id == attachment_id),
        None,
    )
    if attachment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attachment not found.",
        )

    file_path = _resolve_attachment_path(attachment)
    await db.delete(attachment)
    _record_change(expense, current_user_id)
    await db.commit()
    if file_path is not None:
        file_path.unlink(missing_ok=True)
