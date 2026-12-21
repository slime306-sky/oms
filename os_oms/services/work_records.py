import hashlib
import logging
import os
import secrets
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import kathayati
from fastapi import HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from os_auth.core.database import SessionLocal as AuthSessionLocal
from os_auth.models.users import User as AuthUser
from os_oms.core.config import settings
from os_oms.model.dar import DarEntry
from os_oms.model.employee import Employee
from os_oms.model.work_record import (
    WorkRecord,
    WorkRecordSettings,
    WorkRecordStatus,
    WorkVerificationStatus,
)
from os_oms.schema.work_records import (
    ActivityCheckResponse,
    ProofAttachmentResponse,
    WorkClockInRequest,
    WorkClockOutRequest,
    WorkRecordResponse,
    WorkRecordSettingsResponse,
    WorkRecordSettingsUpdateRequest,
    WorkRecordUpdateRequest,
    WorkVerificationConfirmResponse,
    WorkVerificationLinkRequest,
    WorkVerificationLinkResponse,
    WorkVerificationPreviewResponse,
)
from os_oms.utils.uploads import discard_uploads, store_uploads

logger = logging.getLogger(__name__)

_DOCUMENT_MIME_PREFIXES = (
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.",
    "application/vnd.ms-",
    "text/",
)

_INVALID_LINK = "Invalid, expired, or already used verification link."


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_iso_utc(value: str) -> datetime:
    return _as_utc(datetime.fromisoformat(value))


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _storage_root() -> Path:
    return Path(settings.work_proof_storage_dir).resolve()


def _classify_file_category(content_type: str) -> str:
    lowered = content_type.lower()
    if lowered.startswith("image/"):
        return "image"
    if lowered.startswith(_DOCUMENT_MIME_PREFIXES):
        return "document"
    return "other"


def _compute_verification_status(checks: list[dict[str, Any]]) -> WorkVerificationStatus:
    if any(item.get("status") == "pending" for item in checks):
        return WorkVerificationStatus.PENDING
    if not checks:
        return WorkVerificationStatus.NOT_REQUESTED

    relevant = [item for item in checks if item.get("status") != "superseded"]
    if not relevant:
        return WorkVerificationStatus.NOT_REQUESTED

    latest_status = relevant[-1].get("status")
    if latest_status == "verified":
        return WorkVerificationStatus.VERIFIED
    if latest_status == "expired":
        return WorkVerificationStatus.MISSED
    return WorkVerificationStatus.NOT_REQUESTED


def reconcile_activity_checks(
    record: WorkRecord,
    *,
    now: datetime | None = None,
    expire_all_pending: bool = False,
) -> bool:
    """Mark expired pending verification pings and synchronize summary columns."""
    current_time = now or datetime.now(UTC)
    existing = list(record.activity_checks or [])
    updated_checks: list[dict[str, Any]] = []
    changed = False

    for raw_item in existing:
        item = dict(raw_item)
        if item.get("status") == "pending":
            expires_at = _parse_iso_utc(item["expires_at"])
            if expire_all_pending or expires_at <= current_time:
                item["status"] = "expired"
                changed = True
        updated_checks.append(item)

    if record.active_verification_expires_at is not None:
        active_exp = _as_utc(record.active_verification_expires_at)
        if expire_all_pending or active_exp <= current_time:
            record.active_verification_token_hash = None
            record.active_verification_expires_at = None
            changed = True
    elif expire_all_pending and record.active_verification_token_hash is not None:
        record.active_verification_token_hash = None
        changed = True

    new_status = _compute_verification_status(updated_checks)
    if record.verification_status != new_status:
        record.verification_status = new_status
        changed = True

    if changed:
        record.activity_checks = updated_checks
    return changed


def _has_lapsed_check(record: WorkRecord, now: datetime) -> bool:
    expires_at = record.active_verification_expires_at
    if expires_at is not None and _as_utc(expires_at) <= now:
        return True
    return any(
        item.get("status") == "pending" and _parse_iso_utc(item["expires_at"]) <= now
        for item in (record.activity_checks or [])
    )


async def save_lapsed_checks(db: AsyncSession, records: list[WorkRecord]) -> None:
    """Mark lapsed checks on records that are about to be shown.

    The affected rows are locked and read again first, so that viewing a record never
    overwrites a confirmation that arrives at the same moment.
    """
    now = datetime.now(UTC)
    lapsed = [record for record in records if _has_lapsed_check(record, now)]
    if not lapsed:
        return
    await db.execute(
        select(WorkRecord)
        .where(WorkRecord.id.in_([record.id for record in lapsed]))
        .order_by(WorkRecord.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for record in lapsed:
        reconcile_activity_checks(record, now=now)
    await db.commit()
    for record in lapsed:
        await db.refresh(record)


async def cancel_pending_checks(db: AsyncSession, employee_id: UUID) -> None:
    """Expire an employee's open verification links. The caller commits."""
    records = await db.scalars(
        select(WorkRecord)
        .where(
            WorkRecord.employee_id == employee_id,
            WorkRecord.status == WorkRecordStatus.ACTIVE,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for record in records:
        reconcile_activity_checks(record, expire_all_pending=True)


def serialize_work_record(
    record: WorkRecord,
    *,
    now: datetime | None = None,
) -> WorkRecordResponse:
    """Convert a WorkRecord ORM instance to WorkRecordResponse without leaking secrets/paths."""
    current_time = now or datetime.now(UTC)
    clock_in = _as_utc(record.clock_in_at)
    clock_out = _as_utc(record.clock_out_at) if record.clock_out_at is not None else None

    if record.total_minutes is not None:
        elapsed_total = record.total_minutes
        elapsed_hours = (
            record.duration_hours if record.duration_hours is not None else elapsed_total // 60
        )
        elapsed_minutes = (
            record.duration_minutes if record.duration_minutes is not None else elapsed_total % 60
        )
    else:
        end_ref = clock_out or current_time
        elapsed_total = max(0, int((end_ref - clock_in).total_seconds()) // 60)
        elapsed_hours = elapsed_total // 60
        elapsed_minutes = elapsed_total % 60

    raw_checks = list(record.activity_checks or [])
    checks_out = [
        ActivityCheckResponse(
            check_id=item["check_id"],
            sent_at=_parse_iso_utc(item["sent_at"]),
            expires_at=_parse_iso_utc(item["expires_at"]),
            verified_at=_parse_iso_utc(item["verified_at"]) if item.get("verified_at") else None,
            status=item["status"],
            sent_by=item["sent_by"],
            recipient_email=item.get("recipient_email"),
            email_sent=bool(item.get("email_sent", False)),
            email_error=item.get("email_error"),
            note=item.get("note"),
            verification_note=item.get("verification_note"),
            verified_ip=item.get("verified_ip"),
            verified_user_agent=item.get("verified_user_agent"),
        )
        for item in raw_checks
    ]

    verified_count = sum(1 for item in checks_out if item.status == "verified")
    missed_count = sum(1 for item in checks_out if item.status == "expired")
    pending_count = sum(1 for item in checks_out if item.status == "pending")

    raw_proofs = list(record.proof_attachments or [])
    proofs_out = [
        ProofAttachmentResponse(
            id=item["id"],
            original_filename=item["original_filename"],
            stored_filename=item["stored_filename"],
            content_type=item["content_type"],
            file_size=int(item["file_size"]),
            sha256=item["sha256"],
            file_category=item["file_category"],
            caption=item.get("caption"),
            uploaded_by=item["uploaded_by"],
            uploaded_at=_parse_iso_utc(item["uploaded_at"]),
            download_url=f"/oms/work-records/{record.id}/proofs/{item['id']}",
        )
        for item in raw_proofs
    ]

    return WorkRecordResponse(
        id=record.id,
        employee_id=record.employee_id,
        work_date=record.work_date,
        session_no=record.session_no,
        status=record.status,
        work_mode=record.work_mode,
        title=record.title,
        notes=record.notes,
        dar_entry_id=record.dar_entry_id,
        tms_task_id=record.tms_task_id,
        clock_in_at=clock_in,
        clock_out_at=clock_out,
        duration_hours=record.duration_hours,
        duration_minutes=record.duration_minutes,
        total_minutes=record.total_minutes,
        end_reason=record.end_reason,
        time_correction_reason=record.time_correction_reason,
        time_corrected_by=record.time_corrected_by,
        elapsed_hours=elapsed_hours,
        elapsed_minutes=elapsed_minutes,
        elapsed_total_minutes=elapsed_total,
        verification_status=record.verification_status,
        active_verification_expires_at=(
            _as_utc(record.active_verification_expires_at)
            if record.active_verification_expires_at is not None
            else None
        ),
        last_verified_at=(
            _as_utc(record.last_verified_at) if record.last_verified_at is not None else None
        ),
        total_checks_count=len(checks_out),
        verified_checks_count=verified_count,
        missed_checks_count=missed_count,
        pending_checks_count=pending_count,
        activity_checks=checks_out,
        proof_attachments=proofs_out,
        created_by=record.created_by,
        updated_by=record.updated_by,
        created_at=_as_utc(record.created_at),
        updated_at=_as_utc(record.updated_at),
    )


def _lookup_auth_email(employee_id: UUID) -> str | None:
    try:
        with AuthSessionLocal() as auth_db:
            user = auth_db.query(AuthUser).filter(AuthUser.user_id == employee_id).first()
            return user.email if user is not None else None
    except SQLAlchemyError:
        return None


def _lookup_active_auth_user_id(email: str) -> UUID | None:
    with AuthSessionLocal() as auth_db:
        user = (
            auth_db.query(AuthUser).filter(func.lower(AuthUser.email) == email.lower()).first()
        )
        return user.user_id if user is not None and user.is_active else None


async def _validate_recipient(db: AsyncSession, email: str) -> None:
    """Only let a check go to the login email of an active employee."""
    user_id = await run_in_threadpool(_lookup_active_auth_user_id, email)
    employee = await db.get(Employee, user_id) if user_id is not None else None
    if employee is None or not employee.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="recipient_email must belong to an active employee.",
        )


def _send_work_verification_email(
    recipient_email: str,
    employee_name: str,
    verification_url: str,
    expires_in_minutes: int,
    note: str | None = None,
) -> None:
    template = os.getenv("OMS_WORK_VERIFICATION_EMAIL_TEMPLATE", "oms-work-activity-check")
    kathayati.notify(
        template=template,
        channel="resend",
        recipient=recipient_email,
        data={
            "employee_name": employee_name,
            "verification_url": verification_url,
            "expires_in_minutes": expires_in_minutes,
            "note": note or "",
        },
        save_history=False,
    )


async def _validate_dar_entry(
    db: AsyncSession, dar_entry_id: UUID | None, employee_id: UUID
) -> None:
    if dar_entry_id is None:
        return
    dar_entry = await db.get(DarEntry, dar_entry_id)
    if dar_entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="DAR entry not found.",
        )
    if dar_entry.reporty_id != employee_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The DAR entry belongs to another employee.",
        )


def _corrected_time(
    requested: datetime | None,
    reason: str | None,
    *,
    employee_id: UUID,
    current_user_id: UUID,
    can_manage_all: bool,
) -> datetime | None:
    """Return a manager's time correction for someone else's record, or None for server time.

    Times sent by employees for their own record come from their device and are ignored.
    """
    if requested is None or employee_id == current_user_id or not can_manage_all:
        return None
    if not (reason or "").strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="correction_reason is required when setting a time for another employee.",
        )
    corrected = _as_utc(requested)
    if corrected > datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A corrected time cannot be in the future.",
        )
    return corrected


async def clock_in_work_record(
    db: AsyncSession,
    payload: WorkClockInRequest,
    *,
    current_user_id: UUID,
    can_manage_all: bool,
) -> WorkRecord:
    target_employee_id = payload.employee_id or current_user_id
    if target_employee_id != current_user_id and not can_manage_all:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot clock in on behalf of another employee.",
        )

    # Locking the employee makes simultaneous clock-ins wait for each other.
    employee = await db.get(Employee, target_employee_id, with_for_update=True)
    if employee is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Employee not found.",
        )
    if not employee.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive employees cannot clock in.",
        )

    await _validate_dar_entry(db, payload.dar_entry_id, target_employee_id)

    already_active = HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Employee already has an active work session. Clock out before starting a new one.",
    )
    active_session = await db.scalar(
        select(WorkRecord.id).where(
            WorkRecord.employee_id == target_employee_id,
            WorkRecord.status == WorkRecordStatus.ACTIVE,
        )
    )
    if active_session is not None:
        raise already_active

    corrected_at = _corrected_time(
        payload.clock_in_at,
        payload.correction_reason,
        employee_id=target_employee_id,
        current_user_id=current_user_id,
        can_manage_all=can_manage_all,
    )
    clock_in_at = corrected_at or datetime.now(UTC)
    work_date = clock_in_at.date()

    max_session_no = await db.scalar(
        select(func.max(WorkRecord.session_no)).where(
            WorkRecord.employee_id == target_employee_id,
            WorkRecord.work_date == work_date,
        )
    )
    next_session_no = (max_session_no or 0) + 1

    record = WorkRecord(
        employee_id=target_employee_id,
        work_date=work_date,
        session_no=next_session_no,
        status=WorkRecordStatus.ACTIVE,
        work_mode=payload.work_mode,
        title=payload.title,
        notes=payload.notes,
        dar_entry_id=payload.dar_entry_id,
        tms_task_id=payload.tms_task_id,
        clock_in_at=clock_in_at,
        time_correction_reason=(
            f"Clock-in: {payload.correction_reason}" if corrected_at is not None else None
        ),
        time_corrected_by=current_user_id if corrected_at is not None else None,
        verification_status=WorkVerificationStatus.NOT_REQUESTED,
        activity_checks=[],
        proof_attachments=[],
        created_by=current_user_id,
        updated_by=current_user_id,
    )
    db.add(record)
    try:
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        raise already_active from error
    await db.refresh(record)
    return record


async def clock_out_work_record(
    db: AsyncSession,
    record: WorkRecord,
    payload: WorkClockOutRequest | None,
    *,
    current_user_id: UUID,
    can_manage_all: bool,
) -> WorkRecord:
    if record.status != WorkRecordStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Work session is already clocked out.",
        )

    clock_in_at = _as_utc(record.clock_in_at)
    corrected_at = (
        _corrected_time(
            payload.clock_out_at,
            payload.correction_reason,
            employee_id=record.employee_id,
            current_user_id=current_user_id,
            can_manage_all=can_manage_all,
        )
        if payload is not None
        else None
    )
    clock_out_at = corrected_at or max(datetime.now(UTC), clock_in_at)
    if clock_out_at < clock_in_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="clock_out_at cannot be earlier than clock_in_at.",
        )

    if payload is not None:
        update_data = payload.model_dump(
            exclude_unset=True, exclude={"clock_out_at", "correction_reason"}
        )
        if "dar_entry_id" in update_data:
            await _validate_dar_entry(db, update_data["dar_entry_id"], record.employee_id)
        for field, value in update_data.items():
            setattr(record, field, value)

    elapsed_seconds = int((clock_out_at - clock_in_at).total_seconds())
    total_minutes = elapsed_seconds // 60
    record.clock_out_at = clock_out_at
    record.total_minutes = total_minutes
    record.duration_hours = total_minutes // 60
    record.duration_minutes = total_minutes % 60
    record.status = WorkRecordStatus.COMPLETED
    record.end_reason = "manual_clock_out"
    if corrected_at is not None:
        reasons = [record.time_correction_reason, f"Clock-out: {payload.correction_reason}"]
        record.time_correction_reason = "\n".join(reason for reason in reasons if reason)
        record.time_corrected_by = current_user_id
    record.updated_by = current_user_id

    reconcile_activity_checks(record, now=clock_out_at, expire_all_pending=True)

    await db.commit()
    await db.refresh(record)
    return record


def _ensure_not_completed(record: WorkRecord) -> None:
    if record.status == WorkRecordStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A completed work record and its proofs cannot be changed.",
        )


async def update_work_record(
    db: AsyncSession,
    record: WorkRecord,
    payload: WorkRecordUpdateRequest,
    *,
    current_user_id: UUID,
) -> WorkRecord:
    _ensure_not_completed(record)
    update_data = payload.model_dump(exclude_unset=True)
    if "dar_entry_id" in update_data:
        await _validate_dar_entry(db, update_data["dar_entry_id"], record.employee_id)
    for field, value in update_data.items():
        setattr(record, field, value)
    record.updated_by = current_user_id

    reconcile_activity_checks(record)
    await db.commit()
    await db.refresh(record)
    return record


async def create_verification_link(
    db: AsyncSession,
    record: WorkRecord,
    payload: WorkVerificationLinkRequest,
    *,
    sent_by_user_id: UUID | None,
) -> WorkVerificationLinkResponse:
    """Replace any open check with a new one. ``sent_by_user_id`` is None for the scheduler."""
    if sent_by_user_id == record.employee_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot request a verification link for your own work.",
        )
    if record.status != WorkRecordStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot send an activity verification link for a completed work session.",
        )
    employee = await db.get(Employee, record.employee_id)
    if employee is None or not employee.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot send a verification link for an inactive employee.",
        )
    if payload.recipient_email:
        await _validate_recipient(db, payload.recipient_email)

    now = datetime.now(UTC)
    reconcile_activity_checks(record, now=now)

    checks = [dict(item) for item in (record.activity_checks or [])]
    for item in checks:
        if item.get("status") == "pending":
            item["status"] = "superseded"

    ttl_minutes = payload.expires_in_minutes or settings.work_verification_default_ttl_minutes
    expires_at = now + timedelta(minutes=ttl_minutes)
    check_id = str(uuid4())
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token)
    verification_url = f"{settings.work_verification_base_url.rstrip('/')}/{raw_token}"

    should_send_email = (
        payload.send_email
        if payload.send_email is not None
        else (payload.recipient_email is not None)
    )
    recipient_email = payload.recipient_email
    email_sent = False
    email_error: str | None = None

    if should_send_email:
        if not recipient_email:
            recipient_email = await run_in_threadpool(_lookup_auth_email, record.employee_id)
        if not recipient_email:
            email_error = "No recipient email found for employee."
        else:
            employee_name = f"{employee.first_name} {employee.last_name}".strip()
            try:
                await run_in_threadpool(
                    _send_work_verification_email,
                    recipient_email,
                    employee_name,
                    verification_url,
                    ttl_minutes,
                    payload.note,
                )
                email_sent = True
            except (kathayati.NotifyError, SQLAlchemyError, OSError, ValueError) as exc:
                # The error itself can contain the verification link.
                logger.warning(
                    "Work activity verification email for record %s could not be queued: %s",
                    record.id,
                    type(exc).__name__,
                )
                email_error = "Verification email could not be queued."

    checks.append(
        {
            "check_id": check_id,
            "token_hash": token_hash,
            "sent_at": now.isoformat(),
            "expires_at": expires_at.isoformat(),
            "verified_at": None,
            "status": "pending",
            "sent_by": str(sent_by_user_id) if sent_by_user_id is not None else "system",
            "recipient_email": recipient_email,
            "email_sent": email_sent,
            "email_error": email_error,
            "note": payload.note,
            "verification_note": None,
            "verified_ip": None,
            "verified_user_agent": None,
        }
    )

    record.activity_checks = checks
    record.active_verification_token_hash = token_hash
    record.active_verification_expires_at = expires_at
    record.verification_status = WorkVerificationStatus.PENDING
    if sent_by_user_id is not None:
        record.updated_by = sent_by_user_id

    await db.commit()
    await db.refresh(record)

    return WorkVerificationLinkResponse(
        record_id=record.id,
        check_id=check_id,
        token=raw_token,
        verification_url=verification_url,
        sent_at=now,
        expires_at=expires_at,
        email_sent=email_sent,
        recipient_email=recipient_email,
        email_error=email_error,
    )


async def preview_verification(
    db: AsyncSession, raw_token: str
) -> WorkVerificationPreviewResponse:
    """Describe a verification link without using it up or changing anything."""
    record = await db.scalar(
        select(WorkRecord).where(
            WorkRecord.active_verification_token_hash == _hash_token(raw_token)
        )
    )
    if record is None or record.active_verification_expires_at is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_INVALID_LINK)
    if record.status != WorkRecordStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Work session is already clocked out."
        )
    expires_at = _as_utc(record.active_verification_expires_at)
    if expires_at <= datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_410_GONE, detail="Verification link has expired."
        )
    return WorkVerificationPreviewResponse(
        work_date=record.work_date,
        clock_in_at=_as_utc(record.clock_in_at),
        expires_at=expires_at,
    )


async def verify_work_record_token(
    db: AsyncSession,
    raw_token: str,
    *,
    verification_note: str | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> WorkVerificationConfirmResponse:
    token_hash = _hash_token(raw_token)
    # A second request for the same link waits here and then no longer finds the token.
    record = await db.scalar(
        select(WorkRecord)
        .where(WorkRecord.active_verification_token_hash == token_hash)
        .with_for_update()
    )
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_INVALID_LINK)

    now = datetime.now(UTC)

    if record.status != WorkRecordStatus.ACTIVE:
        reconcile_activity_checks(record, now=now, expire_all_pending=True)
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Work session is already clocked out.",
        )

    employee = await db.get(Employee, record.employee_id)
    if employee is None or not employee.is_active:
        reconcile_activity_checks(record, now=now, expire_all_pending=True)
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This employee is no longer active.",
        )

    if (
        record.active_verification_expires_at is not None
        and _as_utc(record.active_verification_expires_at) <= now
    ):
        reconcile_activity_checks(record, now=now)
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Verification link has expired.",
        )

    checks = [dict(item) for item in (record.activity_checks or [])]
    matched_check_id: str | None = None
    for item in checks:
        if item.get("token_hash") == token_hash and item.get("status") == "pending":
            item["status"] = "verified"
            item["verified_at"] = now.isoformat()
            item["verification_note"] = verification_note
            item["verified_ip"] = client_ip
            item["verified_user_agent"] = user_agent[:500] if user_agent else None
            matched_check_id = item["check_id"]
            break

    if matched_check_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_INVALID_LINK)

    record.activity_checks = checks
    record.active_verification_token_hash = None
    record.active_verification_expires_at = None
    record.last_verified_at = now
    record.verification_status = _compute_verification_status(checks)

    await db.commit()
    await db.refresh(record)

    verified_count = sum(1 for item in checks if item.get("status") == "verified")
    missed_count = sum(1 for item in checks if item.get("status") == "expired")

    return WorkVerificationConfirmResponse(
        record_id=record.id,
        check_id=matched_check_id,
        verified=True,
        verified_at=now,
        verification_status=record.verification_status,
        verified_checks_count=verified_count,
        missed_checks_count=missed_count,
    )


async def upload_work_proofs(
    db: AsyncSession,
    record: WorkRecord,
    files: list[UploadFile],
    *,
    caption: str | None,
    uploaded_by: UUID,
) -> WorkRecord:
    _ensure_not_completed(record)
    existing = list(record.proof_attachments or [])
    storage_root = _storage_root()
    uploads = await store_uploads(
        files,
        storage_root=storage_root,
        record_id=record.id,
        existing_count=len(existing),
        max_file_bytes=settings.work_proof_max_file_size_bytes,
        allow_documents=True,
        fallback_name="proof",
    )
    now = datetime.now(UTC)
    try:
        record.proof_attachments = [
            *existing,
            *(
                {
                    "id": Path(upload.stored_filename).stem,
                    "original_filename": upload.original_filename,
                    "stored_filename": upload.stored_filename,
                    "storage_rel_path": f"{record.id}/{upload.stored_filename}",
                    "content_type": upload.content_type,
                    "file_size": upload.file_size,
                    "sha256": upload.sha256,
                    "file_category": _classify_file_category(upload.content_type),
                    "caption": caption,
                    "uploaded_by": str(uploaded_by),
                    "uploaded_at": now.isoformat(),
                }
                for upload in uploads
            ),
        ]
        record.updated_by = uploaded_by
        reconcile_activity_checks(record, now=now)
        await db.commit()
    except BaseException:
        discard_uploads(storage_root / str(record.id), uploads)
        raise
    await db.refresh(record)
    return record


def resolve_work_proof_file(record: WorkRecord, proof_id: str) -> tuple[Path, dict[str, Any]]:
    proof_entry = next(
        (item for item in (record.proof_attachments or []) if item.get("id") == proof_id),
        None,
    )
    if proof_entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Proof attachment not found.",
        )

    storage_root = _storage_root()
    file_path = (storage_root / proof_entry["storage_rel_path"]).resolve()
    if not file_path.is_relative_to(storage_root) or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Proof file not found on server storage.",
        )
    return file_path, proof_entry


async def delete_work_proof(
    db: AsyncSession,
    record: WorkRecord,
    proof_id: str,
    *,
    updated_by: UUID,
) -> WorkRecord:
    _ensure_not_completed(record)
    existing = list(record.proof_attachments or [])
    target = next((item for item in existing if item.get("id") == proof_id), None)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Proof attachment not found.",
        )

    record.proof_attachments = [item for item in existing if item.get("id") != proof_id]
    record.updated_by = updated_by
    await db.commit()

    storage_root = _storage_root()
    file_path = (storage_root / target["storage_rel_path"]).resolve()
    if file_path.is_relative_to(storage_root):
        file_path.unlink(missing_ok=True)
    await db.refresh(record)
    return record


async def delete_work_record(
    db: AsyncSession, record: WorkRecord, *, current_user_id: UUID
) -> None:
    if record.employee_id == current_user_id:
        # Access to other people's records already requires oms.work_record.manage.all.
        _ensure_not_completed(record)

    record_dir = _storage_root() / str(record.id)
    await db.delete(record)
    await db.commit()
    shutil.rmtree(record_dir, ignore_errors=True)


def _serialize_settings(row: WorkRecordSettings) -> WorkRecordSettingsResponse:
    return WorkRecordSettingsResponse(
        enabled=bool(row.enabled),
        reminder_interval_minutes=row.reminder_interval_minutes,
        verification_ttl_minutes=row.verification_ttl_minutes,
        updated_by=row.updated_by,
        updated_at=_as_utc(row.updated_at) if row.updated_at is not None else None,
    )


async def get_work_record_settings(db: AsyncSession) -> WorkRecordSettingsResponse:
    row = await db.get(WorkRecordSettings, 1)
    if row is None:
        default_interval = settings.work_verification_default_interval_minutes
        return WorkRecordSettingsResponse(
            enabled=default_interval > 0,
            reminder_interval_minutes=default_interval,
            verification_ttl_minutes=settings.work_verification_default_ttl_minutes,
            updated_by=None,
            updated_at=None,
        )
    return _serialize_settings(row)


async def update_work_record_settings(
    db: AsyncSession,
    payload: WorkRecordSettingsUpdateRequest,
    *,
    updated_by: UUID,
) -> WorkRecordSettingsResponse:
    row = await db.get(WorkRecordSettings, 1)
    if row is None:
        default_interval = settings.work_verification_default_interval_minutes
        row = WorkRecordSettings(
            id=1,
            enabled=default_interval > 0,
            reminder_interval_minutes=default_interval,
            verification_ttl_minutes=settings.work_verification_default_ttl_minutes,
        )
        db.add(row)

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, field, value)
    row.updated_by = updated_by

    await db.commit()
    await db.refresh(row)
    return _serialize_settings(row)


async def process_due_work_record_reminders(
    db: AsyncSession,
    *,
    now: datetime | None = None,
) -> int:
    """Reconcile active sessions and send verification links when the global interval has elapsed."""
    cfg = await get_work_record_settings(db)
    if not cfg.enabled or cfg.reminder_interval_minutes <= 0:
        return 0

    current_time = now or datetime.now(UTC)
    interval = timedelta(minutes=cfg.reminder_interval_minutes)
    active_ids = list(
        (
            await db.scalars(
                select(WorkRecord.id).where(WorkRecord.status == WorkRecordStatus.ACTIVE)
            )
        ).all()
    )
    await db.commit()

    sent_count = 0
    for record_id in active_ids:
        # Each record is read again under a lock: it may have been clocked out meanwhile, and
        # one that is in use right now is left for the next run.
        record = await db.scalar(
            select(WorkRecord)
            .where(WorkRecord.id == record_id, WorkRecord.status == WorkRecordStatus.ACTIVE)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        if record is None:
            await db.commit()
            continue
        clock_in_utc = _as_utc(record.clock_in_at)
        if current_time.date() > record.work_date or current_time - clock_in_utc >= timedelta(
            hours=24
        ):
            reconcile_activity_checks(record, now=current_time, expire_all_pending=True)
            elapsed_seconds = max(0, int((current_time - clock_in_utc).total_seconds()))
            total_minutes = elapsed_seconds // 60
            record.clock_out_at = current_time
            record.total_minutes = total_minutes
            record.duration_hours = total_minutes // 60
            record.duration_minutes = total_minutes % 60
            record.status = WorkRecordStatus.COMPLETED
            record.end_reason = (
                "verification_missed"
                if record.verification_status == WorkVerificationStatus.MISSED
                else "expired_24h"
            )
            await db.commit()
            continue

        employee = await db.get(Employee, record.employee_id, populate_existing=True)
        is_active = employee is not None and employee.is_active
        reconcile_activity_checks(record, now=current_time, expire_all_pending=not is_active)
        checks = list(record.activity_checks or [])
        if not is_active or any(item.get("status") == "pending" for item in checks):
            await db.commit()
            continue

        anchor = (
            _parse_iso_utc(checks[-1]["sent_at"])
            if checks
            else _as_utc(record.clock_in_at)
        )
        if current_time - anchor >= interval:
            await create_verification_link(
                db,
                record,
                WorkVerificationLinkRequest(
                    expires_in_minutes=cfg.verification_ttl_minutes,
                    send_email=True,
                    note=f"Automated {cfg.reminder_interval_minutes}-minute work activity check",
                ),
                sent_by_user_id=None,
            )
            sent_count += 1
        else:
            await db.commit()

    return sent_count
