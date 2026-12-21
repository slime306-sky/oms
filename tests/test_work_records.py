import hashlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import kathayati
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import os_oms.services.work_records as work_service_module
from os_acm.core.database import get_db as get_acm_db
from os_acm.model import Base as ACMBase
from os_acm.model import Permission, Role, RolePermission, Service, UserRole
from os_acm.services.access import get_current_user
from os_oms.core.config import settings
from os_oms.core.database import get_db as get_oms_db
from os_oms.main import app
from os_oms.model import Base, DarEntry, DarType, Department, Employee, WorkRecord


async def _setup_work_recorder_env(tmp_path: Path):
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
    manager_id = uuid4()

    async with oms_session_factory() as oms_db:
        dept = Department(name="Engineering")
        emp = Employee(
            user_id=employee_id,
            employee_id="EMP10",
            first_name="Asha",
            last_name="Mehta",
            departments=[dept],
        )
        mgr = Employee(
            user_id=manager_id,
            employee_id="MGR01",
            first_name="Rohan",
            last_name="Verma",
            departments=[dept],
        )
        oms_db.add_all([dept, emp, mgr])
        await oms_db.flush()

        dar = DarEntry(
            custom_id="EMP10091226001",
            sr_no=1,
            activity_date=date(2026, 12, 9),
            reporty_id=employee_id,
            department_id=dept.id,
            dar_type=DarType.TASK,
            title="Deploy telemetry pipeline",
        )
        oms_db.add(dar)
        await oms_db.commit()
        dar_id = dar.id

    async with acm_session_factory() as acm_db:
        service = Service(identifier="oms", name="OMS", permission_config_path="acm_permissions.py")
        acm_db.add(service)
        await acm_db.flush()

        emp_role = Role(name="work_employee", description="Employee Work Recorder")
        mgr_role = Role(name="work_manager", description="Manager Work Recorder")
        acm_db.add_all([emp_role, mgr_role])
        await acm_db.flush()

        all_perms = [
            "oms.work_record.create",
            "oms.work_record.list",
            "oms.work_record.list.all",
            "oms.work_record.read",
            "oms.work_record.update",
            "oms.work_record.delete",
            "oms.work_record.verify.send",
            "oms.work_record.settings.update",
            "oms.work_record.manage.all",
        ]
        emp_perms = {
            "oms.work_record.create",
            "oms.work_record.list",
            "oms.work_record.read",
            "oms.work_record.update",
            "oms.work_record.delete",
        }

        for perm_name in all_perms:
            perm = Permission(name=perm_name, service_id=service.id)
            acm_db.add(perm)
            await acm_db.flush()
            acm_db.add(RolePermission(role_id=mgr_role.id, permission_id=perm.id))
            if perm_name in emp_perms:
                acm_db.add(RolePermission(role_id=emp_role.id, permission_id=perm.id))

        acm_db.add_all(
            [
                UserRole(user_id=employee_id, role_id=emp_role.id),
                UserRole(user_id=manager_id, role_id=mgr_role.id),
            ]
        )
        await acm_db.commit()

    active_user = {"id": employee_id}

    async def override_oms_db():
        async with oms_session_factory() as session:
            yield session

    async def override_acm_db():
        async with acm_session_factory() as session:
            yield session

    async def override_current_user():
        return SimpleNamespace(id=active_user["id"])

    app.dependency_overrides[get_oms_db] = override_oms_db
    app.dependency_overrides[get_acm_db] = override_acm_db
    app.dependency_overrides[get_current_user] = override_current_user

    orig_storage_dir = settings.work_proof_storage_dir
    orig_max_size = settings.work_proof_max_file_size_bytes
    orig_base_url = settings.work_verification_base_url
    settings.work_proof_storage_dir = str(tmp_path / "work_proofs")
    settings.work_proof_max_file_size_bytes = 1024 * 1024
    settings.work_verification_base_url = "https://oms.example.com/oms/work-records/verify"

    async def cleanup():
        app.dependency_overrides.clear()
        settings.work_proof_storage_dir = orig_storage_dir
        settings.work_proof_max_file_size_bytes = orig_max_size
        settings.work_verification_base_url = orig_base_url
        await oms_engine.dispose()
        await acm_engine.dispose()

    return {
        "employee_id": employee_id,
        "manager_id": manager_id,
        "dar_id": dar_id,
        "active_user": active_user,
        "oms_session_factory": oms_session_factory,
        "cleanup": cleanup,
    }


async def test_clock_in_out_multiple_sessions_same_day_and_duration(tmp_path: Path) -> None:
    env = await _setup_work_recorder_env(tmp_path)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # A manager enters past sessions for the employee, so exact times can be used.
            env["active_user"]["id"] = env["manager_id"]
            employee = {"employee_id": str(env["employee_id"])}
            reason = {"correction_reason": "Forgot to clock in"}
            day = (datetime.now(UTC) - timedelta(days=2)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            work_date = day.date().isoformat()
            t1_in = day + timedelta(hours=9)
            t1_out = day + timedelta(hours=11, minutes=35)

            # 1. Clock in session #1 with optional DAR link
            r1 = await client.post(
                "/oms/work-records/clock-in",
                json={
                    **employee,
                    **reason,
                    "title": "Morning shift",
                    "notes": "Working on pipeline",
                    "dar_entry_id": str(env["dar_id"]),
                    "clock_in_at": t1_in.isoformat(),
                },
            )
            assert r1.status_code == 201, r1.text
            s1 = r1.json()
            assert s1["session_no"] == 1
            assert s1["work_date"] == work_date
            assert s1["status"] == "active"
            assert s1["dar_entry_id"] == str(env["dar_id"])
            assert s1["duration_hours"] is None
            assert s1["duration_minutes"] is None

            # 2. Overlapping active session is blocked (409)
            overlap = await client.post("/oms/work-records/clock-in", json={**employee, "title": "Second"})
            assert overlap.status_code == 409

            # 3. GET /active returns session #1
            active_resp = await client.get("/oms/work-records/active", params=employee)
            assert active_resp.status_code == 200
            assert active_resp.json()["id"] == s1["id"]

            # 4. Invalid clock-out earlier than clock-in fails (400)
            bad_out = await client.post(
                f"/oms/work-records/{s1['id']}/clock-out",
                json={**reason, "clock_out_at": (t1_in - timedelta(minutes=5)).isoformat()},
            )
            assert bad_out.status_code == 400

            # 5. Clock out session #1 -> persists 2 hours 35 minutes (155 total)
            out1 = await client.post(
                f"/oms/work-records/{s1['id']}/clock-out",
                json={
                    **reason,
                    "clock_out_at": t1_out.isoformat(),
                    "notes": "Morning work done",
                },
            )
            assert out1.status_code == 200, out1.text
            completed1 = out1.json()
            assert completed1["status"] == "completed"
            assert completed1["duration_hours"] == 2
            assert completed1["duration_minutes"] == 35
            assert completed1["total_minutes"] == 155
            assert completed1["notes"] == "Morning work done"

            # Double clock-out rejected (409)
            dup_out = await client.post(f"/oms/work-records/{s1['id']}/clock-out")
            assert dup_out.status_code == 409

            # 6. Start session #2 on the SAME day -> session_no == 2
            t2_in = day + timedelta(hours=13)
            t2_out = day + timedelta(hours=14, minutes=15)
            r2 = await client.post(
                "/oms/work-records/clock-in",
                json={
                    **employee,
                    **reason,
                    "title": "Afternoon shift",
                    "clock_in_at": t2_in.isoformat(),
                },
            )
            assert r2.status_code == 201, r2.text
            s2 = r2.json()
            assert s2["session_no"] == 2
            assert s2["work_date"] == work_date

            out2 = await client.post(
                f"/oms/work-records/{s2['id']}/clock-out",
                json={**reason, "clock_out_at": t2_out.isoformat()},
            )
            assert out2.status_code == 200
            assert out2.json()["duration_hours"] == 1
            assert out2.json()["duration_minutes"] == 15
            assert out2.json()["total_minutes"] == 75

            # 7. List returns both sessions for that day
            list_resp = await client.get(
                "/oms/work-records",
                params={"work_date": work_date},
            )
            assert list_resp.status_code == 200
            items = list_resp.json()
            assert len(items) == 2
            assert [item["session_no"] for item in items] == [2, 1]
    finally:
        await env["cleanup"]()


async def test_activity_verification_links_and_expiry_tracking(
    tmp_path: Path, monkeypatch
) -> None:
    env = await _setup_work_recorder_env(tmp_path)
    sent_emails: list[dict] = []

    def fake_notify(**kwargs):
        sent_emails.append(kwargs)

    monkeypatch.setattr(work_service_module.kathayati, "notify", fake_notify)
    monkeypatch.setattr(
        work_service_module, "_lookup_active_auth_user_id", lambda _email: env["employee_id"]
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Employee clocks in
            clock_in_resp = await client.post(
                "/oms/work-records/clock-in",
                json={"title": "Remote work session"},
            )
            assert clock_in_resp.status_code == 201
            record_id = clock_in_resp.json()["id"]

            # Regular employee lacks oms.work_record.verify.send -> 403
            forbidden_link = await client.post(
                f"/oms/work-records/{record_id}/verification-link",
                json={"expires_in_minutes": 10},
            )
            assert forbidden_link.status_code == 403

            # Manager sends verification link with Kathayati email
            env["active_user"]["id"] = env["manager_id"]
            link_resp = await client.post(
                f"/oms/work-records/{record_id}/verification-link",
                json={
                    "expires_in_minutes": 15,
                    "recipient_email": "asha@example.com",
                    "send_email": True,
                    "note": "Morning check-in",
                },
            )
            assert link_resp.status_code == 201, link_resp.text
            link_data = link_resp.json()
            assert link_data["email_sent"] is True
            assert link_data["verification_url"].startswith(
                "https://oms.example.com/oms/work-records/verify/"
            )
            assert len(sent_emails) == 1
            assert sent_emails[0]["template"] == "oms-work-activity-check"
            assert sent_emails[0]["recipient"] == "asha@example.com"

            # Verify via POST /verify/{token}
            verify_resp = await client.post(
                f"/oms/work-records/verify/{link_data['token']}",
                json={"note": "Active at desk"},
            )
            assert verify_resp.status_code == 200, verify_resp.text
            vdata = verify_resp.json()
            assert vdata["verified"] is True
            assert vdata["verification_status"] == "verified"
            assert vdata["verified_checks_count"] == 1
            assert vdata["missed_checks_count"] == 0

            # Reusing same token fails (404)
            reuse = await client.get(f"/oms/work-records/verify/{link_data['token']}")
            assert reuse.status_code == 404

            # Second ping with failing Kathayati still returns usable link
            def failing_notify(**_kwargs):
                raise kathayati.NotifyError("SMTP down")

            monkeypatch.setattr(work_service_module.kathayati, "notify", failing_notify)
            link2_resp = await client.post(
                f"/oms/work-records/{record_id}/verification-link",
                json={"recipient_email": "asha@example.com", "send_email": True},
            )
            assert link2_resp.status_code == 201
            link2 = link2_resp.json()
            assert link2["email_sent"] is False
            assert link2["email_error"] is not None

            # Force expiry on second ping in DB to test expired link (410) & missed tracking
            async with env["oms_session_factory"]() as oms_db:
                rec = await oms_db.get(WorkRecord, work_service_module.UUID(record_id))
                assert rec is not None
                past = datetime.now(UTC) - timedelta(minutes=2)
                rec.active_verification_expires_at = past
                checks = [dict(c) for c in rec.activity_checks]
                checks[-1]["expires_at"] = past.isoformat()
                rec.activity_checks = checks
                await oms_db.commit()

            expired_resp = await client.get(f"/oms/work-records/verify/{link2['token']}")
            assert expired_resp.status_code == 410

            # Record tracks both verified and missed pings without blocking clock-out
            read_resp = await client.get(f"/oms/work-records/{record_id}")
            assert read_resp.status_code == 200
            rec_json = read_resp.json()
            assert rec_json["verification_status"] == "missed"
            assert rec_json["total_checks_count"] == 2
            assert rec_json["verified_checks_count"] == 1
            assert rec_json["missed_checks_count"] == 1

            # Employee can still clock out freely
            env["active_user"]["id"] = env["employee_id"]
            out_resp = await client.post(f"/oms/work-records/{record_id}/clock-out")
            assert out_resp.status_code == 200
            assert out_resp.json()["status"] == "completed"

            # Sending verification link on completed session fails (409)
            env["active_user"]["id"] = env["manager_id"]
            after_done = await client.post(f"/oms/work-records/{record_id}/verification-link")
            assert after_done.status_code == 409
    finally:
        await env["cleanup"]()


async def test_proof_uploads_server_storage_metadata_and_rbac(tmp_path: Path) -> None:
    env = await _setup_work_recorder_env(tmp_path)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Employee clocks in and clocks out
            r_in = await client.post("/oms/work-records/clock-in", json={"title": "Field audit"})
            assert r_in.status_code == 201
            record_id = r_in.json()["id"]

            photo_bytes = b"\xff\xd8\xff\xe0fake-jpeg-photo-data"
            doc_bytes = b"%PDF-1.4 fake-pdf-report-content"

            # Upload photo + PDF proof files with caption
            up_resp = await client.post(
                f"/oms/work-records/{record_id}/proofs",
                files=[
                    ("files", ("site_photo.jpg", photo_bytes, "image/jpeg")),
                    ("files", ("completion_report.pdf", doc_bytes, "application/pdf")),
                ],
                data={"caption": "End of shift proofs"},
            )
            assert up_resp.status_code == 201, up_resp.text
            data = up_resp.json()
            proofs = data["proof_attachments"]
            assert len(proofs) == 2

            photo_meta = proofs[0]
            doc_meta = proofs[1]
            assert photo_meta["original_filename"] == "site_photo.jpg"
            assert photo_meta["file_category"] == "image"
            assert photo_meta["file_size"] == len(photo_bytes)
            assert photo_meta["sha256"] == hashlib.sha256(photo_bytes).hexdigest()
            assert photo_meta["caption"] == "End of shift proofs"
            assert doc_meta["file_category"] == "document"

            # Confirm files physically exist in server storage
            storage_dir = Path(settings.work_proof_storage_dir) / record_id
            assert (storage_dir / photo_meta["stored_filename"]).is_file()
            assert (storage_dir / doc_meta["stored_filename"]).is_file()

            # Download proof file
            dl_resp = await client.get(photo_meta["download_url"])
            assert dl_resp.status_code == 200
            assert dl_resp.content == photo_bytes

            # Empty file rejected (400)
            empty_resp = await client.post(
                f"/oms/work-records/{record_id}/proofs",
                files=[("files", ("empty.txt", b"", "text/plain"))],
            )
            assert empty_resp.status_code == 400

            # Oversized file rejected (413)
            settings.work_proof_max_file_size_bytes = 16
            big_resp = await client.post(
                f"/oms/work-records/{record_id}/proofs",
                files=[("files", ("big.bin", b"0123456789abcdefX", "application/octet-stream"))],
            )
            assert big_resp.status_code == 413
            settings.work_proof_max_file_size_bytes = 1024 * 1024

            # Delete one proof -> removed from disk & JSON metadata
            del_proof = await client.delete(
                f"/oms/work-records/{record_id}/proofs/{photo_meta['id']}"
            )
            assert del_proof.status_code == 200
            assert len(del_proof.json()["proof_attachments"]) == 1
            assert not (storage_dir / photo_meta["stored_filename"]).exists()

            # RBAC: manager creates a record for themselves; regular employee cannot read it (403)
            env["active_user"]["id"] = env["manager_id"]
            mgr_in = await client.post("/oms/work-records/clock-in", json={"title": "Manager work"})
            assert mgr_in.status_code == 201
            mgr_rec_id = mgr_in.json()["id"]

            env["active_user"]["id"] = env["employee_id"]
            other_read = await client.get(f"/oms/work-records/{mgr_rec_id}")
            assert other_read.status_code == 403

            other_clockin = await client.post(
                "/oms/work-records/clock-in",
                json={"employee_id": str(env["manager_id"])},
            )
            assert other_clockin.status_code == 403

            # Delete employee's record -> cleans up remaining proof directory on server storage
            del_rec = await client.delete(f"/oms/work-records/{record_id}")
            assert del_rec.status_code == 204
            assert not storage_dir.exists()
    finally:
        await env["cleanup"]()


async def test_patch_get_verify_and_permissions_declared(tmp_path: Path) -> None:
    import importlib

    from os_acm.integration import permissions
    import os_oms.integration.acm_permissions as oms_perms

    permissions._declared_permissions.clear()
    importlib.reload(oms_perms)
    declared = {name for name, _ in permissions._declared_permissions}
    for expected in (
        "oms.work_record.create",
        "oms.work_record.list",
        "oms.work_record.list.all",
        "oms.work_record.read",
        "oms.work_record.update",
        "oms.work_record.delete",
        "oms.work_record.verify.send",
    ):
        assert expected in declared

    env = await _setup_work_recorder_env(tmp_path)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_in = await client.post("/oms/work-records/clock-in", json={"title": "Initial"})
            assert r_in.status_code == 201
            record_id = r_in.json()["id"]

            # PATCH title, notes, and DAR link
            patch_resp = await client.patch(
                f"/oms/work-records/{record_id}",
                json={
                    "title": "Updated shift title",
                    "notes": "Linked to task DAR",
                    "dar_entry_id": str(env["dar_id"]),
                },
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["title"] == "Updated shift title"
            assert patch_resp.json()["dar_entry_id"] == str(env["dar_id"])

            # Opening the link only shows a preview; the confirmation is a separate POST
            env["active_user"]["id"] = env["manager_id"]
            link_resp = await client.post(f"/oms/work-records/{record_id}/verification-link")
            assert link_resp.status_code == 201
            token = link_resp.json()["token"]

            get_verify = await client.get(f"/oms/work-records/verify/{token}")
            assert get_verify.status_code == 200
            assert get_verify.json()["verified"] is False
            assert get_verify.json()["confirmation_required"] is True
            confirmed = await client.post(f"/oms/work-records/verify/{token}")
            assert confirmed.status_code == 200
            assert confirmed.json()["verified"] is True
            assert confirmed.json()["verification_status"] == "verified"
    finally:
        await env["cleanup"]()


async def test_global_reminder_settings_and_hourly_scheduler(
    tmp_path: Path, monkeypatch
) -> None:
    env = await _setup_work_recorder_env(tmp_path)
    sent_emails: list[dict[str, object]] = []
    monkeypatch.setattr(
        work_service_module,
        "_lookup_auth_email",
        lambda _emp_id: "employee@example.com",
    )
    monkeypatch.setattr(
        work_service_module,
        "_send_work_verification_email",
        lambda recipient_email, employee_name, verification_url, expires_in_minutes, note=None: sent_emails.append(
            {
                "recipient_email": recipient_email,
                "employee_name": employee_name,
                "verification_url": verification_url,
                "expires_in_minutes": expires_in_minutes,
                "note": note,
            }
        ),
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Employee can read settings but cannot update without oms.work_record.settings.update
            get_resp = await client.get("/oms/work-records/settings")
            assert get_resp.status_code == 200
            assert get_resp.json()["reminder_interval_minutes"] == 60

            forbidden_put = await client.put(
                "/oms/work-records/settings",
                json={"enabled": True, "reminder_interval_minutes": 30},
            )
            assert forbidden_put.status_code == 403

            # Manager updates global settings to 60 min interval, 15 min TTL
            env["active_user"]["id"] = env["manager_id"]
            put_resp = await client.put(
                "/oms/work-records/settings",
                json={
                    "enabled": True,
                    "reminder_interval_minutes": 60,
                    "verification_ttl_minutes": 15,
                },
            )
            assert put_resp.status_code == 200
            assert put_resp.json()["reminder_interval_minutes"] == 60
            assert put_resp.json()["verification_ttl_minutes"] == 15

            # Manager records that the employee started at t0 (60 min ago) with work_mode=wfh
            t0 = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=60)
            clock_in = await client.post(
                "/oms/work-records/clock-in",
                json={
                    "employee_id": str(env["employee_id"]),
                    "clock_in_at": t0.isoformat(),
                    "correction_reason": "Forgot to clock in",
                    "work_mode": "wfh",
                },
            )
            assert clock_in.status_code == 201
            assert clock_in.json()["work_mode"] == "wfh"
            record_id = clock_in.json()["id"]

            async with env["oms_session_factory"]() as oms_db:
                # At +59 min: not due yet
                assert (
                    await work_service_module.process_due_work_record_reminders(
                        oms_db, now=t0 + timedelta(minutes=59)
                    )
                    == 0
                )
                assert len(sent_emails) == 0

                # At +60 min: first hourly verification sent
                assert (
                    await work_service_module.process_due_work_record_reminders(
                        oms_db, now=t0 + timedelta(minutes=60)
                    )
                    == 1
                )
                assert len(sent_emails) == 1

                # At +65 min: previous ping is still pending -> skipped
                assert (
                    await work_service_module.process_due_work_record_reminders(
                        oms_db, now=t0 + timedelta(minutes=65)
                    )
                    == 0
                )
                assert len(sent_emails) == 1

                # At +121 min (2h): previous ping expired (reconciled) & 60 min since last ping -> second ping sent
                assert (
                    await work_service_module.process_due_work_record_reminders(
                        oms_db, now=t0 + timedelta(minutes=121)
                    )
                    == 1
                )
                assert len(sent_emails) == 2

                rec = await oms_db.get(WorkRecord, work_service_module.UUID(record_id))
                assert rec is not None
                assert len(rec.activity_checks) == 2
                assert rec.activity_checks[0]["status"] == "expired"
                assert rec.activity_checks[1]["status"] == "pending"

                # Next day (past work_date) with missed verification: auto-closes session with end_reason
                next_day = t0 + timedelta(days=1, minutes=1)
                assert (
                    await work_service_module.process_due_work_record_reminders(
                        oms_db, now=next_day
                    )
                    == 0
                )
                await oms_db.refresh(rec)
                assert rec.status == work_service_module.WorkRecordStatus.COMPLETED
                assert rec.end_reason == "verification_missed"
                assert rec.clock_out_at is not None
    finally:
        await env["cleanup"]()
