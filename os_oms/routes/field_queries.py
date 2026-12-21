from datetime import date, datetime, time, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_acm.core.database import get_db as get_acm_db
from os_acm.integration import require_permission
from os_acm.services.access import check_permission, get_current_user
from os_oms.core.database import get_db
from os_oms.model.field_query import (
    FieldQuery,
    FieldQueryCategory,
    FieldQueryStatus,
    LookupOption,
    LookupOptionGroup,
)
from os_oms.schema.field_query import (
    ExpenseDecisionRequest,
    FieldQueryCreate,
    FieldQueryResponse,
    FieldQueryUpdate,
    FormConfigResponse,
    LookupOptionCreate,
    LookupOptionResponse,
    LookupOptionUpdate,
)
from os_oms.services.field_query import (
    create_field_query,
    decide_expense_query,
    get_active_lookup_labels,
    load_field_query,
    update_field_query,
)

router = APIRouter(prefix="/oms/field-queries", tags=["oms-field-queries"])


@router.get("/form-config", response_model=FormConfigResponse)
async def get_form_config(
    user=Depends(
        require_permission(
            ["oms.field_query.create", "oms.field_query.list", "oms.field_query.list.all"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> FormConfigResponse:
    """Return categories visible to the current user and active dropdown options."""
    can_expense = await check_permission(acm_db, user.id, "oms.field_query.expense.create")
    categories = [
        FieldQueryCategory.TRANSPORTATION,
        FieldQueryCategory.GENERAL,
        FieldQueryCategory.EQUIPMENT,
    ]
    if can_expense:
        categories.insert(2, FieldQueryCategory.EXPENSE)

    modes = await get_active_lookup_labels(db, LookupOptionGroup.MODE)
    expense_types = await get_active_lookup_labels(db, LookupOptionGroup.EXPENSE_TYPE)
    return FormConfigResponse(
        categories=categories,
        modes=modes,
        expense_types=expense_types,
    )


@router.get("/lookup-options", response_model=list[LookupOptionResponse])
async def list_lookup_options(
    group: LookupOptionGroup | None = Query(default=None),
    active: bool | None = Query(default=None),
    _user=Depends(
        require_permission(
            [
                "oms.field_query.create",
                "oms.field_query.list",
                "oms.field_query.list.all",
                "oms.lookup_option.manage",
            ],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
) -> list[LookupOption]:
    """List lookup options for field query dropdowns."""
    query = select(LookupOption).order_by(LookupOption.group.asc(), LookupOption.label.asc())
    if group is not None:
        query = query.where(LookupOption.group == group)
    if active is not None:
        query = query.where(LookupOption.active == active)
    result = await db.execute(query)
    return list(result.scalars().all())


@router.post(
    "/lookup-options",
    response_model=LookupOptionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_lookup_option(
    payload: LookupOptionCreate,
    _user=Depends(require_permission("oms.lookup_option.manage", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> LookupOption:
    """Create a dropdown lookup option (admin)."""
    option = LookupOption(**payload.model_dump())
    db.add(option)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Lookup option with this group and label already exists.",
        ) from exc
    await db.refresh(option)
    return option


@router.patch("/lookup-options/{option_id}", response_model=LookupOptionResponse)
async def update_lookup_option(
    option_id: UUID,
    payload: LookupOptionUpdate,
    _user=Depends(require_permission("oms.lookup_option.manage", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> LookupOption:
    """Update a dropdown lookup option (admin)."""
    option = await db.get(LookupOption, option_id)
    if option is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Lookup option not found.",
        )
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(option, field, value)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Lookup option with this group and label already exists.",
        ) from exc
    await db.refresh(option)
    return option


@router.post("", response_model=FieldQueryResponse, status_code=status.HTTP_201_CREATED)
async def submit_field_query(
    payload: FieldQueryCreate,
    user=Depends(require_permission("oms.field_query.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> FieldQuery:
    """Submit a field operations query. Expense category is restricted to sales employees."""
    if payload.category == FieldQueryCategory.EXPENSE:
        can_expense = await check_permission(acm_db, user.id, "oms.field_query.expense.create")
        if not can_expense:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only sales employees can submit expense queries.",
            )
    return await create_field_query(db, payload, user_id=user.id)


@router.get("", response_model=list[FieldQueryResponse])
async def list_field_queries(
    category: FieldQueryCategory | None = Query(default=None),
    query_status: FieldQueryStatus | None = Query(default=None, alias="status"),
    user_id: UUID | None = Query(default=None),
    assigned_to: UUID | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user=Depends(
        require_permission(
            ["oms.field_query.list", "oms.field_query.list.all"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> list[FieldQuery]:
    """List field queries. Operations sees all; others see what they submitted or work on."""
    can_list_all = await check_permission(acm_db, user.id, "oms.field_query.list.all")

    query = (
        select(FieldQuery)
        .options(selectinload(FieldQuery.history))
        .order_by(FieldQuery.created_at.desc(), FieldQuery.id)
        .offset(offset)
        .limit(limit)
    )

    if not can_list_all:
        query = query.where(
            or_(FieldQuery.user_id == user.id, FieldQuery.assigned_to == user.id)
        )
    elif user_id is not None:
        query = query.where(FieldQuery.user_id == user_id)

    if category is not None:
        query = query.where(FieldQuery.category == category)
    if query_status is not None:
        query = query.where(FieldQuery.status == query_status)
    if assigned_to is not None:
        query = query.where(FieldQuery.assigned_to == assigned_to)
    if date_from is not None:
        start_dt = datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        query = query.where(FieldQuery.created_at >= start_dt)
    if date_to is not None:
        end_dt = datetime.combine(date_to, time.max, tzinfo=timezone.utc)
        query = query.where(FieldQuery.created_at <= end_dt)

    result = await db.execute(query)
    return list(result.scalars().all())


@router.get("/{query_id}", response_model=FieldQueryResponse)
async def read_field_query(
    query_id: UUID,
    user=Depends(require_permission("oms.field_query.read", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> FieldQuery:
    """Read a single field query and its status history."""
    query = await load_field_query(db, query_id)
    if query is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Field query not found.")

    can_list_all = await check_permission(acm_db, user.id, "oms.field_query.list.all")
    if not can_list_all and user.id not in (query.user_id, query.assigned_to):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own field queries.",
        )
    return query


@router.post("/{query_id}/expense-decision", response_model=FieldQueryResponse)
async def expense_decision(
    query_id: UUID,
    payload: ExpenseDecisionRequest,
    user=Depends(require_permission("oms.field_query.approve", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> FieldQuery:
    """Approve or reject someone else's expense field query while it is In review."""
    query = await load_field_query(db, query_id, for_update=True)
    if query is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Field query not found.")
    return await decide_expense_query(db, acm_db, query, payload, approver_id=user.id)


@router.patch("/{query_id}", response_model=FieldQueryResponse)
async def patch_field_query(
    query_id: UUID,
    payload: FieldQueryUpdate,
    user=Depends(require_permission("oms.field_query.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> FieldQuery:
    """Assign, comment, or advance status on a field query."""
    query = await load_field_query(db, query_id, for_update=True)
    if query is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Field query not found.")
    can_manage_all = await check_permission(acm_db, user.id, "oms.field_query.manage.all")
    return await update_field_query(
        db, query, payload, actor_id=user.id, can_manage_all=can_manage_all
    )
