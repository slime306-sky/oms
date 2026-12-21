from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_acm.services.access import get_user_role_level
from os_oms.model.employee import Employee
from os_oms.model.field_query import (
    FieldQuery,
    FieldQueryCategory,
    FieldQueryHistory,
    FieldQueryStatus,
    LookupOption,
    LookupOptionGroup,
)
from os_oms.schema.field_query import (
    ExpenseDecisionRequest,
    FieldQueryCreate,
    FieldQueryUpdate,
)

DEFAULT_LOOKUP_OPTIONS: dict[LookupOptionGroup, list[str]] = {
    LookupOptionGroup.MODE: ["Public transport", "Company transport"],
    LookupOptionGroup.EXPENSE_TYPE: [
        "Pending reimbursement",
        "Daily allowance increase",
        "Advance for field work",
    ],
}

ALLOWED_STATUS_TRANSITIONS: dict[FieldQueryStatus, set[FieldQueryStatus]] = {
    FieldQueryStatus.IN_REVIEW: {FieldQueryStatus.IN_PROGRESS, FieldQueryStatus.RESOLVED},
    FieldQueryStatus.IN_PROGRESS: {FieldQueryStatus.RESOLVED},
    FieldQueryStatus.RESOLVED: set(),
    FieldQueryStatus.REJECTED: set(),
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def get_active_lookup_labels(
    db: AsyncSession,
    group: LookupOptionGroup,
) -> list[str]:
    """Return active lookup option labels for a group, falling back to defaults if unseeded."""
    result = await db.execute(
        select(LookupOption)
        .where(LookupOption.group == group)
        .order_by(LookupOption.created_at.asc(), LookupOption.label.asc())
    )
    rows = list(result.scalars().all())
    if not rows:
        return list(DEFAULT_LOOKUP_OPTIONS[group])
    return [row.label for row in rows if row.active]


async def _generate_query_number(db: AsyncSession) -> str:
    today = _utcnow().strftime("%Y%m%d")
    prefix = f"FQ-{today}-"
    count_result = await db.execute(
        select(func.count(FieldQuery.id)).where(FieldQuery.query_number.like(f"{prefix}%"))
    )
    seq = (count_result.scalar_one() or 0) + 1
    candidate = f"{prefix}{seq:04d}"
    while True:
        existing = await db.execute(
            select(FieldQuery.id).where(FieldQuery.query_number == candidate)
        )
        if existing.scalar_one_or_none() is None:
            return candidate
        seq += 1
        candidate = f"{prefix}{seq:04d}"


async def load_field_query(
    db: AsyncSession, query_id: UUID, *, for_update: bool = False
) -> FieldQuery | None:
    statement = (
        select(FieldQuery)
        .options(selectinload(FieldQuery.history))
        .where(FieldQuery.id == query_id)
        .execution_options(populate_existing=True)
    )
    if for_update:
        statement = statement.with_for_update()
    return (await db.execute(statement)).scalar_one_or_none()


async def create_field_query(
    db: AsyncSession,
    payload: FieldQueryCreate,
    user_id: UUID,
) -> FieldQuery:
    employee = await db.get(Employee, user_id)
    if employee is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Employee profile not found for current user.",
        )

    if payload.category == FieldQueryCategory.TRANSPORTATION:
        valid_modes = await get_active_lookup_labels(db, LookupOptionGroup.MODE)
        if payload.details["mode"] not in valid_modes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid transportation mode. Allowed values: {', '.join(valid_modes)}.",
            )
    elif payload.category == FieldQueryCategory.EXPENSE:
        valid_types = await get_active_lookup_labels(db, LookupOptionGroup.EXPENSE_TYPE)
        if payload.details["type"] not in valid_types:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid expense type. Allowed values: {', '.join(valid_types)}.",
            )

    for attempt in range(15):
        query_number = await _generate_query_number(db)
        if attempt >= 5:
            today = _utcnow().strftime("%Y%m%d")
            query_number = f"FQ-{today}-{uuid4().hex[:6].upper()}"
        query = FieldQuery(
            query_number=query_number,
            user_id=user_id,
            category=payload.category,
            status=FieldQueryStatus.IN_REVIEW,
            details=payload.details,
        )
        db.add(query)
        try:
            await db.flush()
            db.add(
                FieldQueryHistory(
                    query_id=query.id,
                    old_status=None,
                    new_status=FieldQueryStatus.IN_REVIEW,
                    changed_by=user_id,
                    comment="Query submitted",
                )
            )
            await db.commit()
            loaded = await load_field_query(db, query.id)
            assert loaded is not None
            return loaded
        except IntegrityError:
            await db.rollback()
            continue

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Could not allocate a unique query number. Please retry.",
    )


async def decide_expense_query(
    db: AsyncSession,
    acm_db: AsyncSession,
    query: FieldQuery,
    payload: ExpenseDecisionRequest,
    approver_id: UUID,
) -> FieldQuery:
    if query.category != FieldQueryCategory.EXPENSE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Expense approval applies only to expense queries.",
        )
    if approver_id == query.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot approve or reject your own expense request.",
        )
    approver_level = await get_user_role_level(acm_db, approver_id)
    if approver_level < await get_user_role_level(acm_db, query.user_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot decide an expense request from someone above your level.",
        )
    if query.status != FieldQueryStatus.IN_REVIEW:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Expense requests can only be approved or rejected while In review.",
        )

    now = _utcnow()
    if payload.decision == "approve":
        new_status = FieldQueryStatus.IN_PROGRESS
        history_comment = payload.comment or "Expense approved"
        update_values = {
            "status": new_status,
            "approved_by": approver_id,
            "approved_at": now,
        }
    else:
        new_status = FieldQueryStatus.REJECTED
        history_comment = payload.rejection_reason
        update_values = {
            "status": new_status,
            "approved_by": approver_id,
            "approved_at": now,
            "rejection_reason": payload.rejection_reason,
            "resolved_at": now,
        }

    result = await db.execute(
        update(FieldQuery)
        .where(
            FieldQuery.id == query.id,
            FieldQuery.category == FieldQueryCategory.EXPENSE,
            FieldQuery.status == FieldQueryStatus.IN_REVIEW,
        )
        .values(**update_values)
    )
    if result.rowcount != 1:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Expense requests can only be approved or rejected while In review.",
        )

    db.add(
        FieldQueryHistory(
            query_id=query.id,
            old_status=FieldQueryStatus.IN_REVIEW,
            new_status=new_status,
            changed_by=approver_id,
            comment=history_comment,
        )
    )
    await db.commit()

    loaded = await load_field_query(db, query.id)
    assert loaded is not None
    return loaded


async def update_field_query(
    db: AsyncSession,
    query: FieldQuery,
    payload: FieldQueryUpdate,
    actor_id: UUID,
    *,
    can_manage_all: bool,
) -> FieldQuery:
    """Process a query as a manager or its assignee. Its submitter may only comment."""
    if not can_manage_all:
        is_assignee = actor_id == query.assigned_to
        processes = payload.status is not None or payload.resolution_note is not None
        if (
            (not is_assignee and actor_id != query.user_id)
            or (processes and not is_assignee)
            or payload.assigned_to is not None
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not allowed to process this field query.",
            )

    if payload.assigned_to is not None:
        assignee = await db.get(Employee, payload.assigned_to)
        if assignee is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Assigned employee not found.",
            )
        if not assignee.is_active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An inactive employee cannot be assigned work.",
            )
        query.assigned_to = payload.assigned_to

    cleaned_comment = payload.comment.strip() if payload.comment is not None else None
    if cleaned_comment == "":
        cleaned_comment = None

    if payload.status is not None and payload.status != query.status:
        if query.status in (FieldQueryStatus.RESOLVED, FieldQueryStatus.REJECTED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Resolved and rejected queries cannot be reopened.",
            )

        allowed = ALLOWED_STATUS_TRANSITIONS[query.status]
        if payload.status not in allowed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Cannot move query status from {query.status.value} "
                    f"to {payload.status.value}."
                ),
            )

        if (
            query.category == FieldQueryCategory.EXPENSE
            and query.status == FieldQueryStatus.IN_REVIEW
            and query.approved_by is None
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Expense requests cannot move to In progress without back office approval.",
            )

        if payload.status == FieldQueryStatus.RESOLVED:
            note = (payload.resolution_note or "").strip()
            if not note:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A resolution note is required to mark a query Resolved.",
                )
            query.resolution_note = note
            query.resolved_at = _utcnow()

        old_status = query.status
        query.status = payload.status
        db.add(
            FieldQueryHistory(
                query_id=query.id,
                old_status=old_status,
                new_status=payload.status,
                changed_by=actor_id,
                comment=cleaned_comment or query.resolution_note,
            )
        )
    elif cleaned_comment is not None:
        db.add(
            FieldQueryHistory(
                query_id=query.id,
                old_status=query.status,
                new_status=query.status,
                changed_by=actor_id,
                comment=cleaned_comment,
            )
        )

    await db.commit()
    loaded = await load_field_query(db, query.id)
    assert loaded is not None
    return loaded
