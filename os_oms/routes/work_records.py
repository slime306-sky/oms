from datetime import date
from uuid import UUID

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from os_acm.core.database import get_db as get_acm_db
from os_acm.integration import require_permission
from os_acm.services.access import check_permission, get_current_user
from os_oms.core.database import get_db
from os_oms.model.work_record import WorkRecord, WorkRecordStatus, WorkVerificationStatus
from os_oms.schema.work_records import (
    WorkClockInRequest,
    WorkClockOutRequest,
    WorkRecordResponse,
    WorkRecordSettingsResponse,
    WorkRecordSettingsUpdateRequest,
    WorkRecordUpdateRequest,
    WorkVerificationConfirmRequest,
    WorkVerificationConfirmResponse,
    WorkVerificationLinkRequest,
    WorkVerificationLinkResponse,
)
from os_oms.services.work_records import (
    clock_in_work_record,
    clock_out_work_record,
    create_verification_link,
    delete_work_proof,
    delete_work_record,
    get_work_record_settings,
    reconcile_activity_checks,
    resolve_work_proof_file,
    serialize_work_record,
    update_work_record,
    update_work_record_settings,
    upload_work_proofs,
    verify_work_record_token,
)

router = APIRouter(prefix="/oms/work-records", tags=["oms-work-records"])


async def _load_authorized_record(
    db: AsyncSession,
    acm_db: AsyncSession,
    record_id: UUID,
    user_id: UUID,
) -> WorkRecord:
    record = await db.get(WorkRecord, record_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Work record not found.",
        )
    if record.employee_id != user_id:
        can_access_all = await check_permission(acm_db, user_id, "oms.work_record.list.all")
        if not can_access_all:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot access another employee's work record.",
            )
    return record


@router.post(
    "/clock-in",
    response_model=WorkRecordResponse,
    status_code=status.HTTP_201_CREATED,
)
async def clock_in(
    payload: WorkClockInRequest = Body(default_factory=WorkClockInRequest),
    user=Depends(require_permission("oms.work_record.create", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> WorkRecordResponse:
    """Start a new work recorder session (blocks overlapping active sessions)."""
    can_manage_all = await check_permission(acm_db, user.id, "oms.work_record.list.all")
    record = await clock_in_work_record(
        db,
        payload,
        current_user_id=user.id,
        can_manage_all=can_manage_all,
    )
    return serialize_work_record(record)


@router.get("/active", response_model=WorkRecordResponse | None)
async def get_active_session(
    employee_id: UUID | None = Query(default=None),
    user=Depends(
        require_permission(
            ["oms.work_record.list", "oms.work_record.list.all"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> WorkRecordResponse | None:
    """Return the currently active work recorder session, if any."""
    can_list_all = await check_permission(acm_db, user.id, "oms.work_record.list.all")
    target_employee_id = employee_id if (can_list_all and employee_id is not None) else user.id
    if employee_id is not None and employee_id != user.id and not can_list_all:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot view another employee's active work session.",
        )

    record = await db.scalar(
        select(WorkRecord)
        .where(
            WorkRecord.employee_id == target_employee_id,
            WorkRecord.status == WorkRecordStatus.ACTIVE,
        )
        .order_by(WorkRecord.clock_in_at.desc())
    )
    if record is None:
        return None

    if reconcile_activity_checks(record):
        await db.commit()
        await db.refresh(record)
    return serialize_work_record(record)


@router.get("/verify/{token}", response_model=WorkVerificationConfirmResponse)
async def verify_active_working_get(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> WorkVerificationConfirmResponse:
    """Confirm the employee is actively working when opening the verification link directly."""
    client_ip = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return await verify_work_record_token(
        db,
        token,
        client_ip=client_ip,
        user_agent=user_agent,
    )


@router.post("/verify/{token}", response_model=WorkVerificationConfirmResponse)
async def verify_active_working_post(
    token: str,
    request: Request,
    payload: WorkVerificationConfirmRequest | None = Body(default=None),
    db: AsyncSession = Depends(get_db),
) -> WorkVerificationConfirmResponse:
    """Confirm the employee is actively working via API/frontend with an optional note."""
    client_ip = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return await verify_work_record_token(
        db,
        token,
        verification_note=payload.note if payload is not None else None,
        client_ip=client_ip,
        user_agent=user_agent,
    )


@router.get("", response_model=list[WorkRecordResponse])
async def list_work_records(
    employee_id: UUID | None = Query(default=None),
    work_date: date | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    record_status: WorkRecordStatus | None = Query(default=None, alias="status"),
    verification_status: WorkVerificationStatus | None = Query(default=None),
    dar_entry_id: UUID | None = Query(default=None),
    user=Depends(
        require_permission(
            ["oms.work_record.list", "oms.work_record.list.all"],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> list[WorkRecordResponse]:
    """List work records. Users with oms.work_record.list.all see all; list sees own records."""
    can_list_all = await check_permission(acm_db, user.id, "oms.work_record.list.all")

    query = select(WorkRecord).order_by(
        WorkRecord.work_date.desc(),
        WorkRecord.session_no.desc(),
        WorkRecord.clock_in_at.desc(),
    )

    if not can_list_all:
        query = query.where(WorkRecord.employee_id == user.id)
    elif employee_id is not None:
        query = query.where(WorkRecord.employee_id == employee_id)

    if work_date is not None:
        query = query.where(WorkRecord.work_date == work_date)
    if date_from is not None:
        query = query.where(WorkRecord.work_date >= date_from)
    if date_to is not None:
        query = query.where(WorkRecord.work_date <= date_to)
    if record_status is not None:
        query = query.where(WorkRecord.status == record_status)
    if verification_status is not None:
        query = query.where(WorkRecord.verification_status == verification_status)
    if dar_entry_id is not None:
        query = query.where(WorkRecord.dar_entry_id == dar_entry_id)

    result = await db.execute(query)
    records = list(result.scalars().all())

    dirty = False
    for record in records:
        if reconcile_activity_checks(record):
            dirty = True
    if dirty:
        await db.commit()

    return [serialize_work_record(record) for record in records]


@router.get("/settings", response_model=WorkRecordSettingsResponse)
async def read_work_record_settings(
    user=Depends(
        require_permission(
            [
                "oms.work_record.list",
                "oms.work_record.list.all",
                "oms.work_record.settings.update",
            ],
            condition="ANY",
            current_user=get_current_user,
        )
    ),
    db: AsyncSession = Depends(get_db),
) -> WorkRecordSettingsResponse:
    """Return global work recorder reminder settings."""
    return await get_work_record_settings(db)


@router.put("/settings", response_model=WorkRecordSettingsResponse)
async def save_work_record_settings(
    payload: WorkRecordSettingsUpdateRequest,
    user=Depends(
        require_permission("oms.work_record.settings.update", current_user=get_current_user)
    ),
    db: AsyncSession = Depends(get_db),
) -> WorkRecordSettingsResponse:
    """Update global work recorder reminder settings (requires oms.work_record.settings.update)."""
    return await update_work_record_settings(db, payload, updated_by=user.id)


@router.get("/{record_id}", response_model=WorkRecordResponse)
async def read_work_record(
    record_id: UUID,
    user=Depends(require_permission("oms.work_record.read", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> WorkRecordResponse:
    """Read a single work record with activity checks and proof metadata."""
    record = await _load_authorized_record(db, acm_db, record_id, user.id)
    if reconcile_activity_checks(record):
        await db.commit()
        await db.refresh(record)
    return serialize_work_record(record)


@router.patch("/{record_id}", response_model=WorkRecordResponse)
async def patch_work_record(
    record_id: UUID,
    payload: WorkRecordUpdateRequest,
    user=Depends(require_permission("oms.work_record.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> WorkRecordResponse:
    """Update optional metadata (title, notes, DAR entry link) on a work record."""
    record = await _load_authorized_record(db, acm_db, record_id, user.id)
    updated = await update_work_record(db, record, payload, current_user_id=user.id)
    return serialize_work_record(updated)


@router.post("/{record_id}/clock-out", response_model=WorkRecordResponse)
async def clock_out(
    record_id: UUID,
    payload: WorkClockOutRequest | None = Body(default=None),
    user=Depends(require_permission("oms.work_record.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> WorkRecordResponse:
    """Clock out an active work session and persist duration hours & minutes."""
    record = await _load_authorized_record(db, acm_db, record_id, user.id)
    completed = await clock_out_work_record(db, record, payload, current_user_id=user.id)
    return serialize_work_record(completed)


@router.post(
    "/{record_id}/verification-link",
    response_model=WorkVerificationLinkResponse,
    status_code=status.HTTP_201_CREATED,
)
async def send_verification_link(
    record_id: UUID,
    payload: WorkVerificationLinkRequest = Body(default_factory=WorkVerificationLinkRequest),
    user=Depends(
        require_permission("oms.work_record.verify.send", current_user=get_current_user)
    ),
    db: AsyncSession = Depends(get_db),
) -> WorkVerificationLinkResponse:
    """Generate (and optionally email via Kathayati) an active-working verification link."""
    record = await db.get(WorkRecord, record_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Work record not found.",
        )
    return await create_verification_link(db, record, payload, sent_by_user_id=user.id)


@router.post(
    "/{record_id}/proofs",
    response_model=WorkRecordResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_proofs(
    record_id: UUID,
    files: list[UploadFile] = File(...),
    caption: str | None = Form(default=None),
    user=Depends(require_permission("oms.work_record.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> WorkRecordResponse:
    """Upload one or more proof files/photos to server storage and record metadata."""
    record = await _load_authorized_record(db, acm_db, record_id, user.id)
    updated = await upload_work_proofs(
        db,
        record,
        files,
        caption=caption,
        uploaded_by=user.id,
    )
    return serialize_work_record(updated)


@router.get("/{record_id}/proofs/{proof_id}")
async def download_proof(
    record_id: UUID,
    proof_id: str,
    user=Depends(require_permission("oms.work_record.read", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> FileResponse:
    """Download or view an uploaded proof file from server storage."""
    record = await _load_authorized_record(db, acm_db, record_id, user.id)
    file_path, proof_meta = resolve_work_proof_file(record, proof_id)
    return FileResponse(
        path=file_path,
        media_type=proof_meta["content_type"],
        filename=proof_meta["original_filename"],
    )


@router.delete("/{record_id}/proofs/{proof_id}", response_model=WorkRecordResponse)
async def remove_proof(
    record_id: UUID,
    proof_id: str,
    user=Depends(require_permission("oms.work_record.update", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> WorkRecordResponse:
    """Remove a proof file from server storage and the work record metadata."""
    record = await _load_authorized_record(db, acm_db, record_id, user.id)
    updated = await delete_work_proof(db, record, proof_id, updated_by=user.id)
    return serialize_work_record(updated)


@router.delete("/{record_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_work_record(
    record_id: UUID,
    user=Depends(require_permission("oms.work_record.delete", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> Response:
    """Delete a work record and its uploaded proof files."""
    record = await _load_authorized_record(db, acm_db, record_id, user.id)
    await delete_work_record(db, record)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
