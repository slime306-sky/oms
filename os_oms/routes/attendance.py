from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from os_acm.core.database import get_db as get_acm_db
from os_acm.integration import require_permission
from os_acm.services.access import check_permission, get_current_user
from os_oms.core.database import get_db
from os_oms.model.attendance import AttendanceRecord, AttendanceStatus
from os_oms.schema.attendance import (
    AttendanceAdminOverrideRequest,
    AttendanceHolidayCreateRequest,
    AttendanceHolidayResponse,
    AttendancePunchInRequest,
    AttendancePunchOutRequest,
    AttendanceRecordResponse,
    AttendanceSettingsResponse,
    AttendanceSettingsUpdateRequest,
    FaceEnrollmentLinkResponse,
)
from os_oms.services.attendance import (
    _today_in_timezone,
    admin_override_attendance,
    create_holiday,
    delete_holiday,
    get_attendance_settings,
    list_holidays,
    punch_in,
    punch_out,
    resend_employee_face_enrollment_link,
    serialize_attendance_record,
    update_attendance_settings,
)

router = APIRouter(prefix="/oms/attendance", tags=["oms-attendance"])


@router.post(
    "/punch-in",
    response_model=AttendanceRecordResponse,
    status_code=status.HTTP_201_CREATED,
)
async def punch_in_route(
    payload: AttendancePunchInRequest,
    user=Depends(require_permission("oms.attendance.punch", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> AttendanceRecordResponse:
    """Punch in for today after verifying face via face_verification service."""
    record = await punch_in(db, user.id, payload)
    return serialize_attendance_record(record)


@router.post(
    "/punch-out",
    response_model=AttendanceRecordResponse,
)
async def punch_out_route(
    payload: AttendancePunchOutRequest,
    user=Depends(require_permission("oms.attendance.punch", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> AttendanceRecordResponse:
    """Punch out for today after verifying face via face_verification service."""
    record = await punch_out(db, user.id, payload)
    return serialize_attendance_record(record)


@router.get("/today", response_model=AttendanceRecordResponse | None)
async def get_today_attendance_route(
    user=Depends(require_permission("oms.attendance.list", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> AttendanceRecordResponse | None:
    """Return the authenticated employee's attendance record for today, if any."""
    att_settings = await get_attendance_settings(db)
    today = _today_in_timezone(att_settings.timezone, datetime.now(UTC))
    result = await db.execute(
        select(AttendanceRecord)
        .options(selectinload(AttendanceRecord.employee))
        .where(
            AttendanceRecord.employee_id == user.id,
            AttendanceRecord.attendance_date == today,
        )
    )
    record = result.scalar_one_or_none()
    return serialize_attendance_record(record) if record is not None else None


@router.get("", response_model=list[AttendanceRecordResponse])
async def list_attendance_route(
    employee_id: UUID | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    attendance_status: AttendanceStatus | None = Query(default=None, alias="status"),
    user=Depends(require_permission("oms.attendance.list", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
    acm_db: AsyncSession = Depends(get_acm_db),
) -> list[AttendanceRecordResponse]:
    """List attendance records (scoped to own records unless user has oms.attendance.list.all)."""
    can_list_all = await check_permission(acm_db, user.id, "oms.attendance.list.all")
    stmt = (
        select(AttendanceRecord)
        .options(selectinload(AttendanceRecord.employee))
        .order_by(AttendanceRecord.attendance_date.desc(), AttendanceRecord.created_at.desc())
    )
    if can_list_all:
        if employee_id is not None:
            stmt = stmt.where(AttendanceRecord.employee_id == employee_id)
    else:
        if employee_id is not None and employee_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot view another employee's attendance records.",
            )
        stmt = stmt.where(AttendanceRecord.employee_id == user.id)

    if date_from is not None:
        stmt = stmt.where(AttendanceRecord.attendance_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(AttendanceRecord.attendance_date <= date_to)
    if attendance_status is not None:
        stmt = stmt.where(AttendanceRecord.status == attendance_status)

    result = await db.execute(stmt)
    return [serialize_attendance_record(r) for r in result.scalars().all()]


@router.post("/admin/override", response_model=AttendanceRecordResponse)
async def admin_override_route(
    payload: AttendanceAdminOverrideRequest,
    user=Depends(require_permission("oms.attendance.override", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> AttendanceRecordResponse:
    """Admin override for camera/verification failures or manual status updates."""
    record = await admin_override_attendance(db, user.id, payload)
    return serialize_attendance_record(record)


@router.post(
    "/employees/{employee_id}/face-enrollment-link",
    response_model=FaceEnrollmentLinkResponse,
)
async def resend_face_enrollment_link_route(
    employee_id: UUID,
    _user=Depends(require_permission("oms.attendance.manage", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> FaceEnrollmentLinkResponse:
    """Generate and email a fresh face enrollment link for an employee."""
    return await resend_employee_face_enrollment_link(db, employee_id)


@router.get("/settings", response_model=AttendanceSettingsResponse)
async def get_attendance_settings_route(
    _user=Depends(require_permission("oms.attendance.list", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> AttendanceSettingsResponse:
    record = await get_attendance_settings(db)
    return AttendanceSettingsResponse.model_validate(record)


@router.put("/settings", response_model=AttendanceSettingsResponse)
async def update_attendance_settings_route(
    payload: AttendanceSettingsUpdateRequest,
    user=Depends(require_permission("oms.attendance.manage", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> AttendanceSettingsResponse:
    record = await update_attendance_settings(db, payload, updated_by=user.id)
    return AttendanceSettingsResponse.model_validate(record)


@router.get("/holidays", response_model=list[AttendanceHolidayResponse])
async def list_holidays_route(
    _user=Depends(require_permission("oms.attendance.list", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> list[AttendanceHolidayResponse]:
    holidays = await list_holidays(db)
    return [AttendanceHolidayResponse.model_validate(h) for h in holidays]


@router.post(
    "/holidays",
    response_model=AttendanceHolidayResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_holiday_route(
    payload: AttendanceHolidayCreateRequest,
    _user=Depends(require_permission("oms.attendance.manage", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> AttendanceHolidayResponse:
    holiday = await create_holiday(db, payload)
    return AttendanceHolidayResponse.model_validate(holiday)


@router.delete("/holidays/{holiday_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_holiday_route(
    holiday_id: UUID,
    _user=Depends(require_permission("oms.attendance.manage", current_user=get_current_user)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await delete_holiday(db, holiday_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
