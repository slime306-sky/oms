from __future__ import annotations

import logging
import os
import uuid
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import jwt
import kathayati
from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from os_auth.core.database import SessionLocal as AuthSessionLocal
from os_auth.models.users import User as AuthUser
from os_oms.core.config import settings
from os_oms.model.attendance import (
    AttendanceHoliday,
    AttendanceRecord,
    AttendanceSettings,
    AttendanceStatus,
    AttendanceVerificationMethod,
)
from os_oms.model.employee import Employee
from os_oms.schema.attendance import (
    AttendanceAdminOverrideRequest,
    AttendanceHolidayCreateRequest,
    AttendancePunchInRequest,
    AttendancePunchOutRequest,
    AttendanceRecordResponse,
    AttendanceSettingsUpdateRequest,
    FaceEnrollmentLinkResponse,
)

logger = logging.getLogger(__name__)

_DEV_FALLBACK_VERIFICATION_SECRET = "dev-face-verification-secret-change-in-production"
FACE_TOKEN_ISSUER = "la-lets.face"
OMS_TOKEN_ISSUER = "la-lets.oms"
FACE_PUNCH_PURPOSE = "attendance_punch"
FACE_ENROLLMENT_PURPOSE = "face_enrollment"


def _effective_face_secret() -> str:
    env_override = os.getenv("FACE_VERIFICATION_SECRET", "").strip()
    if env_override:
        return env_override
    if settings.face_verification_secret is not None:
        val = settings.face_verification_secret.get_secret_value().strip()
        if val:
            return val
    if settings.app_env == "production":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="FACE_VERIFICATION_SECRET must be configured in production.",
        )
    return _DEV_FALLBACK_VERIFICATION_SECRET


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def create_face_enrollment_token(
    user_id: UUID,
    *,
    ttl_hours: int | None = None,
) -> tuple[str, datetime]:
    """Create a signed JWT allowing an employee to register their face on the face service."""
    now = datetime.now(UTC)
    hours = ttl_hours if ttl_hours is not None else settings.face_enrollment_ttl_hours
    expires_at = now + timedelta(hours=hours)
    payload = {
        "sub": str(user_id),
        "iss": OMS_TOKEN_ISSUER,
        "purpose": FACE_ENROLLMENT_PURPOSE,
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, _effective_face_secret(), algorithm="HS256")
    return token, expires_at


def build_face_enrollment_url(token: str) -> str:
    base = settings.face_enrollment_base_url.rstrip("/")
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}{urlencode({'token': token})}"


def _send_face_enrollment_email(
    email: str,
    username: str,
    employee_id: str,
    enrollment_url: str,
    expires_in_hours: int,
) -> bool:
    template = os.getenv("OMS_FACE_ENROLLMENT_EMAIL_TEMPLATE", "oms-face-enrollment")
    try:
        kathayati.notify(
            template=template,
            channel="resend",
            recipient=email,
            data={
                "username": username,
                "employee_id": employee_id,
                "enrollment_url": enrollment_url,
                "expires_in_hours": expires_in_hours,
            },
            save_history=False,
        )
        return True
    except (kathayati.NotifyError, SQLAlchemyError, OSError, ValueError) as error:
        # The error itself can contain the enrollment link, so only its type is logged.
        logger.warning(
            "Face enrollment email for employee %s could not be queued: %s",
            employee_id,
            type(error).__name__,
        )
        return False


async def issue_face_enrollment_link(
    user_id: UUID,
    *,
    email: str | None = None,
    username: str = "",
    employee_code: str = "",
    send_email: bool = True,
) -> FaceEnrollmentLinkResponse:
    """Generate a face enrollment link and optionally send it via email."""
    ttl_hours = settings.face_enrollment_ttl_hours
    token, expires_at = create_face_enrollment_token(user_id, ttl_hours=ttl_hours)
    url = build_face_enrollment_url(token)
    email_sent = False
    if send_email and email:
        email_sent = await run_in_threadpool(
            _send_face_enrollment_email,
            email,
            username or employee_code or "Employee",
            employee_code or str(user_id),
            url,
            ttl_hours,
        )
    return FaceEnrollmentLinkResponse(
        employee_id=user_id,
        enrollment_url=url,
        expires_at=expires_at,
        email_sent=email_sent,
    )


def _lookup_auth_email_and_username(user_id: UUID) -> tuple[str | None, str | None]:
    with AuthSessionLocal() as auth_db:
        user = auth_db.query(AuthUser).filter(AuthUser.user_id == user_id).first()
        if user is None:
            return None, None
        return user.email, user.username


async def resend_employee_face_enrollment_link(
    db: AsyncSession,
    employee_id: UUID,
) -> FaceEnrollmentLinkResponse:
    employee = await db.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")
    if not employee.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An inactive employee cannot receive a face enrollment link.",
        )
    email, username = await run_in_threadpool(_lookup_auth_email_and_username, employee.user_id)
    display_name = username or f"{employee.first_name} {employee.last_name}".strip()
    return await issue_face_enrollment_link(
        employee.user_id,
        email=email,
        username=display_name,
        employee_code=employee.employee_id or str(employee.user_id),
        send_email=bool(email),
    )


def verify_face_verification_token(token: str, expected_user_id: UUID) -> str:
    """Verify a short-lived face verification JWT issued by os_face and return its jti."""
    try:
        claims = jwt.decode(
            token,
            _effective_face_secret(),
            algorithms=["HS256"],
            issuer=FACE_TOKEN_ISSUER,
            options={"require": ["sub", "exp", "iat", "iss", "purpose", "jti"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Face verification token has expired. Please verify your face again.",
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid face verification token.",
        ) from exc

    if claims.get("purpose") != FACE_PUNCH_PURPOSE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Face verification token is not valid for attendance punch.",
        )
    if str(claims.get("sub", "")).strip() != str(expected_user_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Face verification token does not match the authenticated employee.",
        )
    jti = str(claims.get("jti", "")).strip()
    if not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Face verification token is missing jti.",
        )
    return jti


async def get_attendance_settings(db: AsyncSession) -> AttendanceSettings:
    record = await db.get(AttendanceSettings, 1)
    if record is None:
        record = AttendanceSettings(
            id=1,
            full_day_hours=settings.attendance_default_full_day_hours,
            half_day_hours=settings.attendance_default_half_day_hours,
            timezone=settings.attendance_default_timezone,
        )
        db.add(record)
        await db.commit()
        await db.refresh(record)
    return record


async def update_attendance_settings(
    db: AsyncSession,
    payload: AttendanceSettingsUpdateRequest,
    updated_by: UUID,
) -> AttendanceSettings:
    try:
        ZoneInfo(payload.timezone)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid timezone: {payload.timezone}",
        ) from exc

    record = await get_attendance_settings(db)
    record.full_day_hours = payload.full_day_hours
    record.half_day_hours = payload.half_day_hours
    record.timezone = payload.timezone
    record.updated_by = updated_by
    await db.commit()
    await db.refresh(record)
    return record


async def _is_holiday(db: AsyncSession, target_date: date) -> bool:
    result = await db.execute(
        select(AttendanceHoliday.id).where(
            AttendanceHoliday.holiday_date == target_date,
            AttendanceHoliday.is_active.is_(True),
        )
    )
    return result.scalar_one_or_none() is not None


def _today_in_timezone(tz_name: str, now_utc: datetime) -> date:
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = UTC
    return now_utc.astimezone(tz).date()


def derive_attendance_status(
    attendance_date: date,
    punch_in_at: datetime | None,
    punch_out_at: datetime | None,
    *,
    is_holiday: bool,
    full_day_hours: float,
    half_day_hours: float,
    existing_status: AttendanceStatus | None = None,
) -> tuple[AttendanceStatus, int | None]:
    """Auto-derive attendance status and worked_minutes from punch times, calendar, and thresholds."""
    worked_minutes: int | None = None
    if punch_in_at is not None and punch_out_at is not None:
        delta_seconds = (_ensure_utc(punch_out_at) - _ensure_utc(punch_in_at)).total_seconds()
        worked_minutes = max(0, int(delta_seconds // 60))

    is_sunday = attendance_date.weekday() == 6
    if is_holiday:
        return (AttendanceStatus.EWH if punch_in_at is not None else AttendanceStatus.HLD), worked_minutes
    if is_sunday:
        return (AttendanceStatus.EWS if punch_in_at is not None else AttendanceStatus.SUN), worked_minutes

    if punch_in_at is None:
        if existing_status == AttendanceStatus.L:
            return AttendanceStatus.L, None
        return AttendanceStatus.A, None

    if punch_out_at is None:
        # Punched in, awaiting punch-out: provisionally Present
        return AttendanceStatus.P, None

    worked_hours = (worked_minutes or 0) / 60.0
    if worked_hours >= full_day_hours:
        return AttendanceStatus.P, worked_minutes
    if worked_hours >= half_day_hours:
        if existing_status == AttendanceStatus.HDL:
            return AttendanceStatus.HDL, worked_minutes
        return AttendanceStatus.HAD, worked_minutes
    return AttendanceStatus.A, worked_minutes


async def _ensure_jti_unused(db: AsyncSession, jti: str) -> None:
    existing = await db.execute(
        select(AttendanceRecord.id).where(
            or_(
                AttendanceRecord.in_verification_jti == jti,
                AttendanceRecord.out_verification_jti == jti,
            )
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This face verification token has already been used. Verify your face again.",
        )


def serialize_attendance_record(record: AttendanceRecord) -> AttendanceRecordResponse:
    employee = record.employee
    employee_name = None
    employee_code = None
    if employee is not None:
        employee_code = employee.employee_id
        parts = [employee.first_name, employee.middle_name, employee.last_name]
        employee_name = " ".join(p for p in parts if p).strip() or None

    return AttendanceRecordResponse(
        id=record.id,
        employee_id=record.employee_id,
        employee_code=employee_code,
        employee_name=employee_name,
        attendance_date=record.attendance_date,
        status=record.status,
        punch_in_at=record.punch_in_at,
        punch_out_at=record.punch_out_at,
        worked_minutes=record.worked_minutes,
        in_latitude=record.in_latitude,
        in_longitude=record.in_longitude,
        out_latitude=record.out_latitude,
        out_longitude=record.out_longitude,
        in_verified_by=record.in_verified_by,
        out_verified_by=record.out_verified_by,
        is_auto_derived=record.is_auto_derived,
        override_by=record.override_by,
        override_reason=record.override_reason,
        overridden_at=record.overridden_at,
        notes=record.notes,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


async def _load_record_with_employee(db: AsyncSession, record_id: UUID) -> AttendanceRecord:
    result = await db.execute(
        select(AttendanceRecord)
        .options(selectinload(AttendanceRecord.employee))
        .where(AttendanceRecord.id == record_id)
    )
    return result.scalar_one()


async def punch_in(
    db: AsyncSession,
    current_user_id: UUID,
    payload: AttendancePunchInRequest,
) -> AttendanceRecord:
    employee = await db.get(Employee, current_user_id)
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee profile not found.")
    if not employee.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Inactive employee cannot punch in.")

    jti = verify_face_verification_token(payload.face_verification_token, current_user_id)
    await _ensure_jti_unused(db, jti)

    att_settings = await get_attendance_settings(db)
    now_utc = datetime.now(UTC)
    today = _today_in_timezone(att_settings.timezone, now_utc)

    existing_result = await db.execute(
        select(AttendanceRecord).where(
            AttendanceRecord.employee_id == current_user_id,
            AttendanceRecord.attendance_date == today,
        )
    )
    record = existing_result.scalar_one_or_none()
    if record is not None and record.punch_in_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already punched in for today. Only one punch-in per day is allowed.",
        )

    is_holiday = await _is_holiday(db, today)
    derived_status, worked_minutes = derive_attendance_status(
        today,
        now_utc,
        None,
        is_holiday=is_holiday,
        full_day_hours=att_settings.full_day_hours,
        half_day_hours=att_settings.half_day_hours,
        existing_status=record.status if record is not None else None,
    )

    if record is None:
        record = AttendanceRecord(
            employee_id=current_user_id,
            attendance_date=today,
            status=derived_status,
            punch_in_at=now_utc,
            worked_minutes=worked_minutes,
            in_latitude=payload.latitude,
            in_longitude=payload.longitude,
            in_verified_by=AttendanceVerificationMethod.FACE,
            in_verification_jti=jti,
            is_auto_derived=True,
            notes=payload.notes,
        )
        db.add(record)
    else:
        record.status = derived_status
        record.punch_in_at = now_utc
        record.worked_minutes = worked_minutes
        record.in_latitude = payload.latitude
        record.in_longitude = payload.longitude
        record.in_verified_by = AttendanceVerificationMethod.FACE
        record.in_verification_jti = jti
        record.is_auto_derived = True
        if payload.notes is not None:
            record.notes = payload.notes

    await db.commit()
    return await _load_record_with_employee(db, record.id)


async def punch_out(
    db: AsyncSession,
    current_user_id: UUID,
    payload: AttendancePunchOutRequest,
) -> AttendanceRecord:
    employee = await db.get(Employee, current_user_id)
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee profile not found.")
    if not employee.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Inactive employee cannot punch out."
        )

    jti = verify_face_verification_token(payload.face_verification_token, current_user_id)
    await _ensure_jti_unused(db, jti)

    att_settings = await get_attendance_settings(db)
    now_utc = datetime.now(UTC)
    today = _today_in_timezone(att_settings.timezone, now_utc)

    existing_result = await db.execute(
        select(AttendanceRecord).where(
            AttendanceRecord.employee_id == current_user_id,
            AttendanceRecord.attendance_date == today,
        )
    )
    record = existing_result.scalar_one_or_none()
    if record is None or record.punch_in_at is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot punch out before punching in for today.",
        )
    if record.punch_out_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already punched out for today. Only one punch-out per day is allowed.",
        )

    is_holiday = await _is_holiday(db, today)
    derived_status, worked_minutes = derive_attendance_status(
        today,
        record.punch_in_at,
        now_utc,
        is_holiday=is_holiday,
        full_day_hours=att_settings.full_day_hours,
        half_day_hours=att_settings.half_day_hours,
        existing_status=record.status,
    )

    record.punch_out_at = now_utc
    record.out_latitude = payload.latitude
    record.out_longitude = payload.longitude
    record.out_verified_by = AttendanceVerificationMethod.FACE
    record.out_verification_jti = jti
    record.worked_minutes = worked_minutes
    record.status = derived_status
    record.is_auto_derived = True
    if payload.notes is not None:
        record.notes = payload.notes

    await db.commit()
    return await _load_record_with_employee(db, record.id)


async def admin_override_attendance(
    db: AsyncSession,
    admin_user_id: UUID,
    payload: AttendanceAdminOverrideRequest,
) -> AttendanceRecord:
    """Admin override for camera/verification failure or manual attendance adjustment."""
    employee = await db.get(Employee, payload.employee_id)
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")

    att_settings = await get_attendance_settings(db)
    now_utc = datetime.now(UTC)

    existing_result = await db.execute(
        select(AttendanceRecord).where(
            AttendanceRecord.employee_id == payload.employee_id,
            AttendanceRecord.attendance_date == payload.attendance_date,
        )
    )
    record = existing_result.scalar_one_or_none()

    punch_in_at = (
        _ensure_utc(payload.punch_in_at)
        if payload.punch_in_at is not None
        else (record.punch_in_at if record is not None else None)
    )
    punch_out_at = (
        _ensure_utc(payload.punch_out_at)
        if payload.punch_out_at is not None
        else (record.punch_out_at if record is not None else None)
    )
    if punch_in_at and punch_out_at and _ensure_utc(punch_out_at) < _ensure_utc(punch_in_at):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="punch_out_at cannot be earlier than punch_in_at.",
        )

    is_holiday = await _is_holiday(db, payload.attendance_date)
    derived_status, worked_minutes = derive_attendance_status(
        payload.attendance_date,
        punch_in_at,
        punch_out_at,
        is_holiday=is_holiday,
        full_day_hours=att_settings.full_day_hours,
        half_day_hours=att_settings.half_day_hours,
        existing_status=record.status if record is not None else None,
    )
    final_status = payload.status if payload.status is not None else derived_status
    is_auto_derived = payload.status is None

    if record is None:
        record = AttendanceRecord(
            employee_id=payload.employee_id,
            attendance_date=payload.attendance_date,
            status=final_status,
            punch_in_at=punch_in_at,
            punch_out_at=punch_out_at,
            worked_minutes=worked_minutes,
            in_latitude=payload.in_latitude,
            in_longitude=payload.in_longitude,
            out_latitude=payload.out_latitude,
            out_longitude=payload.out_longitude,
            in_verified_by=(
                AttendanceVerificationMethod.ADMIN_OVERRIDE if punch_in_at is not None else None
            ),
            out_verified_by=(
                AttendanceVerificationMethod.ADMIN_OVERRIDE if punch_out_at is not None else None
            ),
            is_auto_derived=is_auto_derived,
            override_by=admin_user_id,
            override_reason=payload.override_reason,
            overridden_at=now_utc,
            notes=payload.notes,
        )
        db.add(record)
    else:
        record.status = final_status
        record.worked_minutes = worked_minutes
        if payload.punch_in_at is not None:
            record.punch_in_at = punch_in_at
            record.in_verified_by = AttendanceVerificationMethod.ADMIN_OVERRIDE
        if payload.punch_out_at is not None:
            record.punch_out_at = punch_out_at
            record.out_verified_by = AttendanceVerificationMethod.ADMIN_OVERRIDE
        if payload.in_latitude is not None and payload.in_longitude is not None:
            record.in_latitude = payload.in_latitude
            record.in_longitude = payload.in_longitude
        if payload.out_latitude is not None and payload.out_longitude is not None:
            record.out_latitude = payload.out_latitude
            record.out_longitude = payload.out_longitude
        record.is_auto_derived = is_auto_derived
        record.override_by = admin_user_id
        record.override_reason = payload.override_reason
        record.overridden_at = now_utc
        if payload.notes is not None:
            record.notes = payload.notes

    await db.commit()
    return await _load_record_with_employee(db, record.id)


async def list_holidays(db: AsyncSession) -> list[AttendanceHoliday]:
    result = await db.execute(
        select(AttendanceHoliday).order_by(AttendanceHoliday.holiday_date.asc())
    )
    return list(result.scalars().all())


async def create_holiday(
    db: AsyncSession,
    payload: AttendanceHolidayCreateRequest,
) -> AttendanceHoliday:
    holiday = AttendanceHoliday(
        holiday_date=payload.holiday_date,
        name=payload.name.strip(),
        is_active=payload.is_active,
    )
    db.add(holiday)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A holiday already exists for this date.",
        ) from exc
    await db.refresh(holiday)
    return holiday


async def delete_holiday(db: AsyncSession, holiday_id: UUID) -> None:
    holiday = await db.get(AttendanceHoliday, holiday_id)
    if holiday is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Holiday not found.")
    await db.delete(holiday)
    await db.commit()
