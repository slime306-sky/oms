from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from os_acm.core.database import get_db as get_acm_db
from os_acm.model import Base as ACMBase
from os_acm.model import Permission, Role, RolePermission, Service, UserRole
from os_acm.services.access import get_current_user
from os_oms.core.database import get_db as get_oms_db
from os_oms.main import app
from os_oms.model import (
    AttendanceStatus,
    AttendanceVerificationMethod,
    Base,
    Department,
    Employee,
)
from os_oms.services.attendance import (
    FACE_PUNCH_PURPOSE,
    FACE_TOKEN_ISSUER,
    create_face_enrollment_token,
    derive_attendance_status,
)


def _make_face_verification_token(
    user_id: UUID,
    *,
    secret: str = "test-shared-face-secret-32-bytes-minimum!",
    ttl_seconds: int = 60,
    jti: str | None = None,
) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iss": FACE_TOKEN_ISSUER,
            "purpose": FACE_PUNCH_PURPOSE,
            "jti": jti or str(uuid4()),
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        },
        secret,
        algorithm="HS256",
    )


async def _setup_attendance_env():
    oms_engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    acm_engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    async with oms_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with acm_engine.begin() as conn:
        await conn.run_sync(ACMBase.metadata.create_all)

    oms_session_factory = async_sessionmaker(oms_engine, expire_on_commit=False)
    acm_session_factory = async_sessionmaker(acm_engine, expire_on_commit=False)

    employee_id = uuid4()
    admin_id = uuid4()

    async with oms_session_factory() as oms_db:
        dept = Department(name="Operations")
        emp = Employee(
            user_id=employee_id,
            employee_id="LAOPE12260001",
            first_name="Priya",
            last_name="Sharma",
            departments=[dept],
        )
        adm = Employee(
            user_id=admin_id,
            employee_id="LAOPE12260002",
            first_name="Vikram",
            last_name="Admin",
            departments=[dept],
        )
        oms_db.add_all([dept, emp, adm])
        await oms_db.commit()

    async with acm_session_factory() as acm_db:
        service = Service(identifier="oms", name="OMS", permission_config_path="acm_permissions.py")
        acm_db.add(service)
        await acm_db.flush()

        perm_names = [
            "oms.attendance.punch",
            "oms.attendance.list",
            "oms.attendance.list.all",
            "oms.attendance.override",
            "oms.attendance.manage",
        ]
        perms = {}
        for name in perm_names:
            perm = Permission(service_id=service.id, name=name, description=name)
            acm_db.add(perm)
            perms[name] = perm
        await acm_db.flush()

        emp_role = Role(name="Employee", description="Regular employee")
        admin_role = Role(name="HR Admin", description="Attendance admin")
        acm_db.add_all([emp_role, admin_role])
        await acm_db.flush()

        for p_name in ("oms.attendance.punch", "oms.attendance.list"):
            acm_db.add(RolePermission(role_id=emp_role.id, permission_id=perms[p_name].id))
        for p_name in perm_names:
            acm_db.add(RolePermission(role_id=admin_role.id, permission_id=perms[p_name].id))

        acm_db.add_all(
            [
                UserRole(user_id=employee_id, role_id=emp_role.id),
                UserRole(user_id=admin_id, role_id=admin_role.id),
            ]
        )
        await acm_db.commit()

    return oms_engine, acm_engine, oms_session_factory, acm_session_factory, employee_id, admin_id


def test_derive_attendance_status_all_codes():
    # Regular Monday (2026-12-14)
    monday = date(2026, 12, 14)
    t_in = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)

    # Full day (8.5h) -> P
    st, mins = derive_attendance_status(
        monday, t_in, t_in + timedelta(hours=8, minutes=30),
        is_holiday=False, full_day_hours=8.0, half_day_hours=4.0,
    )
    assert st == AttendanceStatus.P
    assert mins == 510

    # Half day (5h) -> HAD (default) or HDL (if existing HDL)
    st, mins = derive_attendance_status(
        monday, t_in, t_in + timedelta(hours=5),
        is_holiday=False, full_day_hours=8.0, half_day_hours=4.0,
    )
    assert st == AttendanceStatus.HAD
    assert mins == 300

    st, _ = derive_attendance_status(
        monday, t_in, t_in + timedelta(hours=5),
        is_holiday=False, full_day_hours=8.0, half_day_hours=4.0,
        existing_status=AttendanceStatus.HDL,
    )
    assert st == AttendanceStatus.HDL

    # Short day (2h) -> A
    st, _ = derive_attendance_status(
        monday, t_in, t_in + timedelta(hours=2),
        is_holiday=False, full_day_hours=8.0, half_day_hours=4.0,
    )
    assert st == AttendanceStatus.A

    # No punch -> A (or L if existing L)
    st, _ = derive_attendance_status(
        monday, None, None, is_holiday=False, full_day_hours=8.0, half_day_hours=4.0
    )
    assert st == AttendanceStatus.A
    st, _ = derive_attendance_status(
        monday, None, None, is_holiday=False, full_day_hours=8.0, half_day_hours=4.0,
        existing_status=AttendanceStatus.L,
    )
    assert st == AttendanceStatus.L

    # Sunday (2026-12-20) -> SUN if no punch, EWS if punched
    sunday = date(2026, 12, 20)
    st, _ = derive_attendance_status(
        sunday, None, None, is_holiday=False, full_day_hours=8.0, half_day_hours=4.0
    )
    assert st == AttendanceStatus.SUN
    st, _ = derive_attendance_status(
        sunday, t_in, t_in + timedelta(hours=4), is_holiday=False, full_day_hours=8.0, half_day_hours=4.0
    )
    assert st == AttendanceStatus.EWS

    # Holiday -> HLD if no punch, EWH if punched
    st, _ = derive_attendance_status(
        monday, None, None, is_holiday=True, full_day_hours=8.0, half_day_hours=4.0
    )
    assert st == AttendanceStatus.HLD
    st, _ = derive_attendance_status(
        monday, t_in, t_in + timedelta(hours=6), is_holiday=True, full_day_hours=8.0, half_day_hours=4.0
    )
    assert st == AttendanceStatus.EWH


@pytest.mark.asyncio
async def test_punch_in_out_gps_replay_protection_and_admin_override(monkeypatch):
    monkeypatch.setenv("FACE_VERIFICATION_SECRET", "test-shared-face-secret-32-bytes-minimum!")
    oms_engine, acm_engine, oms_sf, acm_sf, employee_id, admin_id = await _setup_attendance_env()

    active_user = {"id": employee_id}

    async def override_oms_db():
        async with oms_sf() as session:
            yield session

    async def override_acm_db():
        async with acm_sf() as session:
            yield session

    async def override_current_user():
        return SimpleNamespace(id=active_user["id"])

    app.dependency_overrides[get_oms_db] = override_oms_db
    app.dependency_overrides[get_acm_db] = override_acm_db
    app.dependency_overrides[get_current_user] = override_current_user

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Wrong user's face token rejected with 403
            wrong_token = _make_face_verification_token(admin_id)
            resp = await client.post(
                "/oms/attendance/punch-in",
                json={
                    "face_verification_token": wrong_token,
                    "latitude": 19.0760,
                    "longitude": 72.8777,
                },
            )
            assert resp.status_code == 403

            # 2. Valid face token punch-in succeeds with GPS
            in_token = _make_face_verification_token(employee_id)
            resp = await client.post(
                "/oms/attendance/punch-in",
                json={
                    "face_verification_token": in_token,
                    "latitude": 19.0760,
                    "longitude": 72.8777,
                },
            )
            assert resp.status_code == 201, resp.text
            in_data = resp.json()
            assert in_data["employee_id"] == str(employee_id)
            assert in_data["in_latitude"] == pytest.approx(19.0760)
            assert in_data["in_longitude"] == pytest.approx(72.8777)
            assert in_data["in_verified_by"] == AttendanceVerificationMethod.FACE.value

            # 3. Duplicate punch-in same day rejected with 409
            resp_dup = await client.post(
                "/oms/attendance/punch-in",
                json={
                    "face_verification_token": _make_face_verification_token(employee_id),
                    "latitude": 19.0760,
                    "longitude": 72.8777,
                },
            )
            assert resp_dup.status_code == 409

            # 4. Reusing punch-in face token for punch-out rejected with 409 (anti-replay)
            resp_replay = await client.post(
                "/oms/attendance/punch-out",
                json={
                    "face_verification_token": in_token,
                    "latitude": 19.0761,
                    "longitude": 72.8778,
                },
            )
            assert resp_replay.status_code == 409

            # 5. Fresh face token punch-out succeeds
            out_token = _make_face_verification_token(employee_id)
            resp_out = await client.post(
                "/oms/attendance/punch-out",
                json={
                    "face_verification_token": out_token,
                    "latitude": 19.0761,
                    "longitude": 72.8778,
                },
            )
            assert resp_out.status_code == 200, resp_out.text
            out_data = resp_out.json()
            assert out_data["punch_out_at"] is not None
            assert out_data["out_latitude"] == pytest.approx(19.0761)
            assert out_data["out_verified_by"] == AttendanceVerificationMethod.FACE.value

            # 6. Employee cannot override attendance
            resp_forbid = await client.post(
                "/oms/attendance/admin/override",
                json={
                    "employee_id": str(employee_id),
                    "attendance_date": "2026-12-15",
                    "status": "P",
                    "override_reason": "Self override attempt",
                },
            )
            assert resp_forbid.status_code == 403

            # 7. Switch to Admin -> override when camera failed (auto-derives P from 9h shift)
            active_user["id"] = admin_id
            override_resp = await client.post(
                "/oms/attendance/admin/override",
                json={
                    "employee_id": str(employee_id),
                    "attendance_date": "2026-12-15",
                    "punch_in_at": "2026-12-15T09:00:00Z",
                    "punch_out_at": "2026-12-15T18:00:00Z",
                    "in_latitude": 19.0760,
                    "in_longitude": 72.8777,
                    "override_reason": "Employee camera malfunctioned",
                },
            )
            assert override_resp.status_code == 200, override_resp.text
            ov_data = override_resp.json()
            assert ov_data["status"] == "P"
            assert ov_data["worked_minutes"] == 540
            assert ov_data["in_verified_by"] == AttendanceVerificationMethod.ADMIN_OVERRIDE.value
            assert ov_data["override_by"] == str(admin_id)
            assert ov_data["override_reason"] == "Employee camera malfunctioned"

            # 8. Admin creates holiday & updates thresholds
            hol_resp = await client.post(
                "/oms/attendance/holidays",
                json={"holiday_date": "2026-12-25", "name": "Christmas"},
            )
            assert hol_resp.status_code == 201

            set_resp = await client.put(
                "/oms/attendance/settings",
                json={"full_day_hours": 7.5, "half_day_hours": 3.5, "timezone": "Asia/Kolkata"},
            )
            assert set_resp.status_code == 200
            assert set_resp.json()["full_day_hours"] == 7.5

            # 9. Admin can verify enrollment token generation
            token, _ = create_face_enrollment_token(employee_id)
            claims = jwt.decode(
                token,
                "test-shared-face-secret-32-bytes-minimum!",
                algorithms=["HS256"],
                issuer="la-lets.oms",
            )
            assert claims["sub"] == str(employee_id)
            assert claims["purpose"] == "face_enrollment"
    finally:
        app.dependency_overrides.clear()
        await oms_engine.dispose()
        await acm_engine.dispose()
