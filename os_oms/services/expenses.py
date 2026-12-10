import mimetypes
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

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

_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,15}$")
_ALLOWED_CONTENT_TYPE_PREFIXES = ("image/", "application/pdf")
_CHUNK_SIZE = 64 * 1024


def _storage_root() -> Path:
    return Path(settings.expense_attachment_storage_dir).resolve()


def _safe_extension(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext and _SAFE_EXT_RE.match(ext):
        return ext
    return ""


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
) -> Expense | None:
    result = await db.execute(
        select(Expense)
        .options(selectinload(Expense.attachments))
        .where(Expense.id == expense_id)
    )
    return result.scalar_one_or_none()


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

    root = _storage_root()
    for attachment in list(expense.attachments):
        file_path = (root / attachment.storage_path).resolve()
        if str(file_path).startswith(str(root)) and file_path.is_file():
            file_path.unlink(missing_ok=True)

    await db.delete(expense)
    await db.commit()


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

    if reviewer_id == expense.reporty_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot approve or reject your own expense.",
        )

    reviewer_level = await get_user_role_level(acm_db, reviewer_id)
    submitter_level = await get_user_role_level(acm_db, expense.reporty_id)

    if reviewer_level <= submitter_level:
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
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one file is required.",
        )

    root = _storage_root()
    expense_dir = root / str(expense.id)
    expense_dir.mkdir(parents=True, exist_ok=True)

    max_bytes = settings.expense_attachment_max_file_size_bytes
    created: list[ExpenseAttachment] = []

    for upload in files:
        original_name = Path(upload.filename or "receipt").name
        content_type = (
            upload.content_type
            or mimetypes.guess_type(original_name)[0]
            or "application/octet-stream"
        )
        if not any(content_type.lower().startswith(p) for p in _ALLOWED_CONTENT_TYPE_PREFIXES):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only image and PDF attachments are allowed.",
            )

        ext = _safe_extension(original_name)
        stored_name = f"{uuid4().hex}{ext}"
        target_path = expense_dir / stored_name

        total_size = 0
        try:
            with target_path.open("wb") as out:
                while True:
                    chunk = await upload.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > max_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"File '{original_name}' exceeds maximum size of {max_bytes} bytes.",
                        )
                    out.write(chunk)
        except Exception:
            target_path.unlink(missing_ok=True)
            raise

        if total_size == 0:
            target_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File '{original_name}' is empty.",
            )

        attachment = ExpenseAttachment(
            expense_id=expense.id,
            file_name=original_name,
            content_type=content_type,
            file_size=total_size,
            storage_path=f"{expense.id}/{stored_name}",
            uploaded_by=uploaded_by,
        )
        db.add(attachment)
        created.append(attachment)

    await db.commit()
    for item in created:
        await db.refresh(item)
    return created


def resolve_expense_attachment_file(attachment: ExpenseAttachment) -> Path:
    root = _storage_root()
    file_path = (root / attachment.storage_path).resolve()
    if not str(file_path).startswith(str(root)) or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attachment file not found on disk.",
        )
    return file_path


async def delete_expense_attachment(
    db: AsyncSession,
    expense: Expense,
    attachment_id: UUID,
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

    root = _storage_root()
    file_path = (root / attachment.storage_path).resolve()
    if str(file_path).startswith(str(root)) and file_path.is_file():
        file_path.unlink(missing_ok=True)

    await db.delete(attachment)
    await db.commit()
