from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_acm.core.database import get_db as get_acm_db
from os_acm.integration import require_permission
from os_acm.services.access import check_permission, get_current_user
from os_oms.core.database import get_db
from os_oms.model.customer import Customer
from os_oms.model.dar import DarEntry, DarSalesEntry, DarType, SalesLeadType
from os_oms.schema.dar import (
    CustomerCreate,
    CustomerResponse,
    CustomerUpdate,
    DarEntryResponse,
    DarSalesCreate,
    DarTaskCreate,
    DarUpdate,
)
from os_oms.services.dar import (
    create_sales_dar,
    create_task_dar,
    ensure_dar_unlocked,
    load_dar_entry,
    update_dar_entry,
)

router = APIRouter(prefix="/oms/dar", tags=["oms-dar"])


async def _ensure_reporty_allowed(
    acm_db: AsyncSession,
    current_user_id: UUID,
    target_reporty_id: UUID | None,
) -> None:
    if target_reporty_id is None or target_reporty_id == current_user_id:
        return
    if not await check_permission(acm_db, current_user_id, "oms.dar.manage.all"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")


async def _load_authorized_dar(
    db: AsyncSession,
    acm_db: AsyncSession,
    dar_id: UUID,
    current_user_id: UUID,
    *,
    write: bool = False,
) -> DarEntry:
    entry = await load_dar_entry(db, dar_id, for_update=write)
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="DAR entry not found.")
    permission = "oms.dar.manage.all" if write else "oms.dar.list.all"
    if entry.reporty_id != current_user_id and not await check_permission(
        acm_db, current_user_id, permission
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    return entry


# ---------------------------------------------------------------------------
# Customers (linked to Sales DAR)
# ---------------------------------------------------------------------------


@router.post(
    "/customers",
    response_model=CustomerResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_customer(
    payload: CustomerCreate,
    _user=Depends(require_permission("oms.customer.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> Customer:
    """Create a customer record."""
    customer = Customer(**payload.model_dump())
    db.add(customer)
    await db.commit()
    await db.refresh(customer)
    return customer


@router.get("/customers", response_model=list[CustomerResponse])
async def list_customers(
    search: str | None = Query(default=None, description="Filter customers by name"),
    _user=Depends(require_permission("oms.customer.list", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> list[Customer]:
    """List customers, optionally filtered by name."""
    query = select(Customer).order_by(Customer.name.asc())
    if search:
        query = query.where(Customer.name.ilike(f"%{search}%"))
    result = await db.execute(query)
    return list(result.scalars().all())


@router.get("/customers/{customer_id}", response_model=CustomerResponse)
async def read_customer(
    customer_id: UUID,
    _user=Depends(require_permission("oms.customer.read", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> Customer:
    """Read a single customer."""
    customer = await db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")
    return customer


@router.patch("/customers/{customer_id}", response_model=CustomerResponse)
async def update_customer(
    customer_id: UUID,
    payload: CustomerUpdate,
    _user=Depends(require_permission("oms.customer.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> Customer:
    """Update a customer."""
    customer = await db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(customer, field, value)
    await db.commit()
    await db.refresh(customer)
    return customer


@router.delete("/customers/{customer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_customer(
    customer_id: UUID,
    _user=Depends(require_permission("oms.customer.delete", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Delete a customer."""
    customer = await db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found.")
    await db.delete(customer)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# DAR Entries (Sales & Task)
# ---------------------------------------------------------------------------


@router.post(
    "/sales",
    response_model=DarEntryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_dar_sales(
    payload: DarSalesCreate,
    user=Depends(require_permission("oms.dar.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> DarEntry:
    """Create a Sales DAR entry (new customer or old customer follow-up)."""
    await _ensure_reporty_allowed(acm_db, user.id, payload.reporty_id)
    return await create_sales_dar(db, payload, default_reporty_id=user.id)


@router.post(
    "/tasks",
    response_model=DarEntryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_dar_task(
    payload: DarTaskCreate,
    user=Depends(require_permission("oms.dar.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> DarEntry:
    """Create a Task DAR entry (skeleton for future ToDo integration)."""
    await _ensure_reporty_allowed(acm_db, user.id, payload.reporty_id)
    return await create_task_dar(db, payload, default_reporty_id=user.id)


@router.get("", response_model=list[DarEntryResponse])
async def list_dar_entries(
    dar_type: DarType | None = Query(default=None),
    reporty_id: UUID | None = Query(default=None),
    department_id: int | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    lead_type: SalesLeadType | None = Query(default=None),
    customer_id: UUID | None = Query(default=None),
    user=Depends(
        require_permission(
            ["oms.dar.list", "oms.dar.list.all"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> list[DarEntry]:
    """List DAR entries. Users with oms.dar.list.all see all; oms.dar.list sees own entries."""
    can_list_all = await check_permission(acm_db, user.id, "oms.dar.list.all")

    query = (
        select(DarEntry)
        .options(
            selectinload(DarEntry.sales_detail).selectinload(DarSalesEntry.customer),
            selectinload(DarEntry.task_detail),
        )
        .order_by(DarEntry.activity_date.desc(), DarEntry.sr_no.desc())
    )

    if not can_list_all:
        query = query.where(DarEntry.reporty_id == user.id)
    elif reporty_id is not None:
        query = query.where(DarEntry.reporty_id == reporty_id)

    if dar_type is not None:
        query = query.where(DarEntry.dar_type == dar_type)
    if department_id is not None:
        query = query.where(DarEntry.department_id == department_id)
    if date_from is not None:
        query = query.where(DarEntry.activity_date >= date_from)
    if date_to is not None:
        query = query.where(DarEntry.activity_date <= date_to)
    if lead_type is not None or customer_id is not None:
        query = query.join(DarSalesEntry, DarSalesEntry.dar_entry_id == DarEntry.id)
        if lead_type is not None:
            query = query.where(DarSalesEntry.lead_type == lead_type)
        if customer_id is not None:
            query = query.where(DarSalesEntry.customer_id == customer_id)

    result = await db.execute(query)
    return list(result.scalars().all())


@router.get("/{dar_id}", response_model=DarEntryResponse)
async def read_dar_entry(
    dar_id: UUID,
    user=Depends(require_permission("oms.dar.read", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> DarEntry:
    """Read a single DAR entry by ID."""
    return await _load_authorized_dar(db, acm_db, dar_id, user.id)


@router.patch("/{dar_id}", response_model=DarEntryResponse)
async def patch_dar_entry(
    dar_id: UUID,
    payload: DarUpdate,
    user=Depends(require_permission("oms.dar.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> DarEntry:
    """Update a DAR entry."""
    entry = await _load_authorized_dar(db, acm_db, dar_id, user.id, write=True)
    return await update_dar_entry(db, entry, payload)


@router.delete("/{dar_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dar_entry(
    dar_id: UUID,
    user=Depends(require_permission("oms.dar.delete", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Response:
    """Delete a DAR entry."""
    entry = await _load_authorized_dar(db, acm_db, dar_id, user.id, write=True)
    ensure_dar_unlocked(entry)
    await db.delete(entry)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
