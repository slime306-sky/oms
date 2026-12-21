from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_acm.core.database import get_db as get_acm_db
from os_acm.integration import require_permission
from os_acm.services.access import check_permission, get_current_user
from os_oms.core.database import get_db
from os_oms.model.expense import Expense, ExpenseStatus
from os_oms.schema.expenses import (
    ExpenseAttachmentResponse,
    ExpenseCreate,
    ExpenseResponse,
    ExpenseReviewRequest,
    ExpenseUpdate,
)
from os_oms.services.expenses import (
    create_expense,
    delete_expense,
    delete_expense_attachment,
    load_expense_with_attachments,
    resolve_expense_attachment_file,
    review_expense,
    update_expense,
    upload_expense_attachments,
)
from os_oms.utils.uploads import attachment_response

router = APIRouter(prefix="/oms/expenses", tags=["oms-expenses"])


async def _load_authorized_expense(
    db: AsyncSession,
    acm_db: AsyncSession,
    expense_id: UUID,
    user_id: UUID,
    *,
    allow_approver: bool = False,
    write: bool = False,
) -> Expense:
    expense = await load_expense_with_attachments(db, expense_id, for_update=write)
    if expense is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Expense not found.",
        )
    if expense.reporty_id != user_id:
        can_access_all = await check_permission(
            acm_db, user_id, "oms.expense.manage.all" if write else "oms.expense.list.all"
        )
        if not can_access_all and allow_approver:
            can_access_all = await check_permission(acm_db, user_id, "oms.expense.approve")
        if not can_access_all:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot access another employee's expense.",
            )
    return expense


@router.post("", response_model=ExpenseResponse, status_code=status.HTTP_201_CREATED)
async def create_expense_route(
    payload: ExpenseCreate,
    user=Depends(require_permission("oms.expense.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> ExpenseResponse:
    """Create a new expense request (optionally linked to a DAR entry)."""
    can_manage_all = await check_permission(acm_db, user.id, "oms.expense.manage.all")
    expense = await create_expense(
        db,
        payload,
        current_user_id=user.id,
        can_manage_all=can_manage_all,
    )
    return ExpenseResponse.model_validate(expense)


@router.get("", response_model=list[ExpenseResponse])
async def list_expenses_route(
    reporty_id: UUID | None = Query(default=None),
    department_id: int | None = Query(default=None),
    dar_entry_id: UUID | None = Query(default=None),
    expense_status: ExpenseStatus | None = Query(default=None, alias="status"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user=Depends(
        require_permission(
            ["oms.expense.list", "oms.expense.list.all", "oms.expense.approve"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> list[ExpenseResponse]:
    """List expense requests (scoped to own unless user has list.all or approve)."""
    can_list_all = await check_permission(acm_db, user.id, "oms.expense.list.all")
    if not can_list_all:
        can_list_all = await check_permission(acm_db, user.id, "oms.expense.approve")

    stmt = (
        select(Expense)
        .options(selectinload(Expense.attachments))
        .order_by(Expense.expense_date.desc(), Expense.created_at.desc())
        .offset(offset)
        .limit(limit)
    )

    if can_list_all:
        if reporty_id is not None:
            stmt = stmt.where(Expense.reporty_id == reporty_id)
    else:
        if reporty_id is not None and reporty_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot list another employee's expenses.",
            )
        stmt = stmt.where(Expense.reporty_id == user.id)

    if department_id is not None:
        stmt = stmt.where(Expense.department_id == department_id)
    if dar_entry_id is not None:
        stmt = stmt.where(Expense.dar_entry_id == dar_entry_id)
    if expense_status is not None:
        stmt = stmt.where(Expense.status == expense_status)
    if date_from is not None:
        stmt = stmt.where(Expense.expense_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(Expense.expense_date <= date_to)

    rows = (await db.execute(stmt)).scalars().all()
    return [ExpenseResponse.model_validate(item) for item in rows]


@router.get("/{expense_id}", response_model=ExpenseResponse)
async def get_expense_route(
    expense_id: UUID,
    user=Depends(
        require_permission(
            ["oms.expense.read", "oms.expense.approve"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> ExpenseResponse:
    """Get a single expense request with its attachments."""
    expense = await _load_authorized_expense(
        db, acm_db, expense_id, user.id, allow_approver=True
    )
    return ExpenseResponse.model_validate(expense)


@router.patch("/{expense_id}", response_model=ExpenseResponse)
async def update_expense_route(
    expense_id: UUID,
    payload: ExpenseUpdate,
    user=Depends(require_permission("oms.expense.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> ExpenseResponse:
    """Update a pending expense request."""
    expense = await _load_authorized_expense(db, acm_db, expense_id, user.id, write=True)
    can_manage_all = await check_permission(acm_db, user.id, "oms.expense.manage.all")
    updated = await update_expense(
        db, expense, payload, current_user_id=user.id, can_manage_all=can_manage_all
    )
    return ExpenseResponse.model_validate(updated)


@router.delete("/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_expense_route(
    expense_id: UUID,
    user=Depends(require_permission("oms.expense.delete", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Response:
    """Delete a pending expense request."""
    expense = await _load_authorized_expense(db, acm_db, expense_id, user.id, write=True)
    await delete_expense(db, expense)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{expense_id}/review", response_model=ExpenseResponse)
async def review_expense_route(
    expense_id: UUID,
    payload: ExpenseReviewRequest,
    user=Depends(require_permission("oms.expense.approve", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> ExpenseResponse:
    """Approve or reject the reviewed version of a pending expense.

    The reviewer needs a higher ACM role level than the submitter and must not have entered
    or edited the claim.
    """
    expense = await load_expense_with_attachments(db, expense_id, for_update=True)
    if expense is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Expense not found.",
        )
    reviewed = await review_expense(
        db,
        acm_db,
        expense,
        payload,
        reviewer_id=user.id,
    )
    return ExpenseResponse.model_validate(reviewed)


@router.post(
    "/{expense_id}/attachments",
    response_model=list[ExpenseAttachmentResponse],
    status_code=status.HTTP_201_CREATED,
)
async def upload_expense_attachments_route(
    expense_id: UUID,
    files: list[UploadFile] = File(...),
    user=Depends(
        require_permission(
            ["oms.expense.create", "oms.expense.update"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> list[ExpenseAttachmentResponse]:
    """Upload one or more receipt/bill attachments (images or PDFs) to a pending expense."""
    expense = await _load_authorized_expense(db, acm_db, expense_id, user.id, write=True)
    attachments = await upload_expense_attachments(
        db, expense, files, uploaded_by=user.id
    )
    return [ExpenseAttachmentResponse.model_validate(item) for item in attachments]


@router.get("/{expense_id}/attachments/{attachment_id}")
async def download_expense_attachment_route(
    expense_id: UUID,
    attachment_id: UUID,
    user=Depends(
        require_permission(
            ["oms.expense.read", "oms.expense.approve"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> FileResponse:
    """Download a receipt/bill attachment."""
    expense = await _load_authorized_expense(
        db, acm_db, expense_id, user.id, allow_approver=True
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
    file_path = resolve_expense_attachment_file(attachment)
    return attachment_response(file_path, attachment.content_type, attachment.file_name)


@router.delete(
    "/{expense_id}/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_expense_attachment_route(
    expense_id: UUID,
    attachment_id: UUID,
    user=Depends(require_permission("oms.expense.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Response:
    """Delete a receipt/bill attachment from a pending expense."""
    expense = await _load_authorized_expense(db, acm_db, expense_id, user.id, write=True)
    await delete_expense_attachment(db, expense, attachment_id, current_user_id=user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
