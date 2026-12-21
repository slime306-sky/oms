"""Regression tests for the Auth/ACM/OMS security audit of 18 December 2026."""

import io
import logging
import zipfile
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import kathayati
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import os_oms.services.employees as employee_service
import os_oms.services.work_records as work_service
from os_acm.core.database import get_db as get_acm_db
from os_acm.model import Base as ACMBase
from os_acm.model import Permission, Role, RolePermission, Service, UserRole
from os_acm.services.access import get_current_user
from os_acm.services.roles import ADMIN_ROLE_NAME
from os_auth.core.database import Base as AuthBase
from os_auth.models.users import User as AuthUser
from os_auth.services.auth_services import AuthError, AuthService
from os_oms.core.config import Settings, settings
from os_oms.core.database import get_db as get_oms_db
from os_oms.main import app
from os_oms.model import Base, Category, Department, Employee, Expense, WorkRecord

PASSWORD = "StrongPass1@34"
PDF = b"%PDF-1.4 receipt"


class Env:
    """In-memory Auth, ACM and OMS databases behind the real OMS application."""

    def __init__(self, client, auth, acm, oms, service_id, department_id):
        self.client, self.auth, self.acm, self.oms = client, auth, acm, oms
        self.service_id, self.department_id = service_id, department_id
        self.current = None

    async def role(self, name, level=0, permissions=()):
        async with self.acm() as db:
            role = Role(name=name, description=name, level=level)
            db.add(role)
            await db.flush()
            for permission_name in dict.fromkeys(permissions):
                permission = await db.scalar(
                    select(Permission).where(Permission.name == permission_name)
                )
                if permission is None:
                    permission = Permission(name=permission_name, service_id=self.service_id)
                    db.add(permission)
                    await db.flush()
                db.add(RolePermission(role_id=role.id, permission_id=permission.id))
            await db.commit()
            return role.id

    async def person(self, name, level=0, permissions=(), *, active=True, department=True):
        """Create a login, an employee record and a role of its own."""
        with self.auth() as db:
            user_id = AuthService().register_user(
                db, f"{name}@example.com", name, PASSWORD
            ).user_id
            user = db.query(AuthUser).filter(AuthUser.user_id == user_id).one()
            user.is_verified, user.is_active = True, active
            db.commit()
        role_id = await self.role(name, level, permissions)
        async with self.acm() as db:
            db.add(UserRole(user_id=user_id, role_id=role_id))
            await db.commit()
        async with self.oms() as db:
            departments = [await db.get(Department, self.department_id)] if department else []
            db.add(
                Employee(
                    user_id=user_id,
                    employee_id=name.upper(),
                    first_name=name,
                    last_name="Test",
                    is_active=active,
                    departments=departments,
                )
            )
            await db.commit()
        return user_id

    def login_works(self, name):
        with self.auth() as db:
            try:
                AuthService().authenticate_user(db, f"{name}@example.com", PASSWORD)
            except AuthError:
                return False
            return True

    async def call(self, user_id, method, path, expected, **kwargs):
        self.current = user_id
        response = await self.client.request(method, f"/oms{path}", **kwargs)
        assert response.status_code == expected, response.text
        if response.headers.get("content-type") == "application/json":
            return response.json()
        return response

    async def employee_is_active(self, user_id):
        async with self.oms() as db:
            return (await db.get(Employee, user_id)).is_active


@asynccontextmanager
async def _open_env(tmp_path, monkeypatch):
    auth_engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    acm_engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    oms_engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    AuthBase.metadata.create_all(auth_engine)
    async with acm_engine.begin() as connection:
        await connection.run_sync(ACMBase.metadata.create_all)
    async with oms_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    auth = sessionmaker(bind=auth_engine, autoflush=False)
    acm = async_sessionmaker(acm_engine, expire_on_commit=False)
    oms = async_sessionmaker(oms_engine, expire_on_commit=False)

    monkeypatch.setattr(employee_service, "AuthSessionLocal", auth)
    monkeypatch.setattr(work_service, "AuthSessionLocal", auth)
    monkeypatch.setattr(employee_service, "ACMSessionFactory", acm)
    monkeypatch.setattr(employee_service, "issue_email_otp", lambda *_: None)
    monkeypatch.setattr(kathayati, "notify", lambda **_: None)
    monkeypatch.setattr(settings, "work_proof_storage_dir", str(tmp_path / "proofs"))
    monkeypatch.setattr(settings, "expense_attachment_storage_dir", str(tmp_path / "receipts"))

    async with acm() as db:
        service = Service(identifier="oms", name="OMS", permission_config_path="unused.py")
        db.add(service)
        await db.commit()
    async with oms() as db:
        department = Department(name="Operations", categories=[Category(name="Field")])
        db.add(department)
        await db.commit()

    async def oms_session():
        async with oms() as session:
            yield session

    async def acm_session():
        async with acm() as session:
            yield session

    app.dependency_overrides[get_oms_db] = oms_session
    app.dependency_overrides[get_acm_db] = acm_session
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            env = Env(client, auth, acm, oms, service.id, department.id)
            app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=env.current)
            yield env
    finally:
        app.dependency_overrides.clear()
        await oms_engine.dispose()
        await acm_engine.dispose()
        auth_engine.dispose()


@pytest.fixture
def open_env(tmp_path, monkeypatch):
    return lambda: _open_env(tmp_path, monkeypatch)


def _joiner(role_id, department_id, **overrides):
    return {
        "email": "joiner@example.com",
        "username": "joiner",
        "password": PASSWORD,
        "role_id": str(role_id),
        "interview_date": "2026-12-01T10:00:00Z",
        "first_name": "New",
        "middle_name": "M",
        "last_name": "Joiner",
        "gender": "other",
        "contact_no": "9876543210",
        "alt_contact_no": "9876543211",
        "date_of_birth": "1995-12-10",
        "pan": "ABCDE1234F",
        "aadhar": "123456789012",
        "current_address": "Street 1",
        "permanent_address": "Street 1",
        "bank_name": "Bank",
        "bank_account_no": "1234567890",
        "bank_ifsc": "SBIN0001234",
        "qualifications": ["B.Tech"],
        "passout_year": 2017,
        "experience_years": "5.50",
        "last_salary": "120000.00",
        "skills": ["Python"],
        "designation": "Engineer",
        "location": "Ahmedabad",
        "date_of_joining": "2026-12-08",
        "department_ids": [department_id],
        "family_members": [
            {
                "member_name": "Parent",
                "relation": "Father",
                "date_of_birth": "1965-01-01",
                "age": 60,
                "occupation": "Poet",
            }
        ],
        **overrides,
    }


async def _counts(env):
    with env.auth() as db:
        logins = db.query(AuthUser).count()
    async with env.oms() as db:
        employees = await db.scalar(select(func.count()).select_from(Employee))
    async with env.acm() as db:
        roles = await db.scalar(select(func.count()).select_from(UserRole))
    return logins, employees, roles


# --------------------------------------------------------------------- employee accounts


async def test_hr_can_only_create_employees_with_roles_they_may_grant(open_env):
    async with open_env() as env:
        hr = await env.person("hr", 10, ["oms.employee.create", "oms.dar.create"])
        ordinary = await env.role("Ordinary", 0, ["oms.dar.create"])
        administrator = await env.role(ADMIN_ROLE_NAME, 100)
        powerful = await env.role("Powerful", 0, ["acm.role.assign"])
        senior = await env.role("Senior", 20)

        before = await _counts(env)
        for restricted in (administrator, powerful, senior):
            await env.call(
                hr, "POST", "/employees", 403, json=_joiner(restricted, env.department_id)
            )
        await env.call(hr, "POST", "/employees", 400, json=_joiner(uuid4(), env.department_id))
        assert await _counts(env) == before

        await env.call(hr, "POST", "/employees", 201, json=_joiner(ordinary, env.department_id))
        assert await _counts(env) == tuple(count + 1 for count in before)


async def test_failed_role_assignment_leaves_nothing_behind(open_env, monkeypatch):
    async with open_env() as env:
        hr = await env.person("hr", 10, ["oms.employee.create"])
        ordinary = await env.role("Ordinary")
        before = await _counts(env)

        async def fail(*_args, **_kwargs):
            raise PermissionError("role changed in the meantime")

        monkeypatch.setattr(employee_service, "assign_role", fail)
        await env.call(hr, "POST", "/employees", 400, json=_joiner(ordinary, env.department_id))
        assert await _counts(env) == before


async def test_failed_emails_remove_the_account_and_never_log_the_password(
    open_env, monkeypatch, caplog
):
    secret_seen = []

    def failing_notify(**kwargs):
        secret_seen.append(kwargs["data"]["password"])
        raise kathayati.NotifyError(f"could not queue {kwargs['data']}")

    async with open_env() as env:
        hr = await env.person("hr", 10, ["oms.employee.create"])
        ordinary = await env.role("Ordinary")
        before = await _counts(env)
        payload = _joiner(ordinary, env.department_id, password=None)
        monkeypatch.setattr(kathayati, "notify", failing_notify)
        with caplog.at_level(logging.DEBUG):
            await env.call(hr, "POST", "/employees", 503, json=payload)
        assert await _counts(env) == before
        assert secret_seen and secret_seen[0] not in caplog.text
        assert "NotifyError" in caplog.text

        def failing_otp(*_args):
            raise employee_service.EmailDeliveryError("queue down")

        monkeypatch.setattr(employee_service, "issue_email_otp", failing_otp)
        await env.call(hr, "POST", "/employees", 503, json=payload)
        assert await _counts(env) == before


async def test_employee_created_as_inactive_cannot_sign_in(open_env):
    async with open_env() as env:
        hr = await env.person("hr", 10, ["oms.employee.create"])
        ordinary = await env.role("Ordinary")
        payload = _joiner(ordinary, env.department_id, is_active=False)
        created = await env.call(hr, "POST", "/employees", 201, json=payload)
        assert created["face_enrollment_url"] is None
        with env.auth() as db:
            user = db.query(AuthUser).filter(AuthUser.username == "joiner").one()
            assert user.is_active is False


async def test_junior_staff_cannot_disable_or_restore_senior_accounts(open_env):
    hr_permissions = ["oms.employee.update", "oms.employee.delete", "oms.employee.manage.all"]
    async with open_env() as env:
        hr = await env.person("hr", 10, hr_permissions)
        clerk = await env.person("clerk", 10, ["oms.employee.update", "oms.employee.manage.all"])
        junior = await env.person("junior")
        boss = await env.person("boss", 20)
        retired_boss = await env.person("retired", 20, active=False)

        await env.call(hr, "PATCH", f"/employees/{boss}", 403, json={"is_active": False})
        await env.call(hr, "DELETE", f"/employees/{boss}", 403)
        assert await env.employee_is_active(boss) and env.login_works("boss")
        await env.call(hr, "PATCH", f"/employees/{retired_boss}", 403, json={"is_active": True})
        assert not await env.employee_is_active(retired_boss) and not env.login_works("retired")

        # Editing HR details does not include switching the login on or off.
        path = f"/employees/{junior}"
        await env.call(clerk, "PATCH", path, 200, json={"designation": "Lead"})
        await env.call(clerk, "PATCH", path, 403, json={"is_active": False})
        assert env.login_works("junior")

        await env.call(hr, "PATCH", path, 200, json={"is_active": False})
        assert not await env.employee_is_active(junior) and not env.login_works("junior")


async def test_failed_save_restores_the_login(open_env, monkeypatch):
    permissions = ["oms.employee.delete", "oms.employee.manage.all"]
    async with open_env() as env:
        hr = await env.person("hr", 10, permissions)
        junior = await env.person("junior")

        from sqlalchemy.ext.asyncio import AsyncSession

        async def failing_commit(_self):
            raise RuntimeError("database went away")

        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "commit", failing_commit)
            with pytest.raises(RuntimeError):
                await env.call(hr, "DELETE", f"/employees/{junior}", 500)
        assert await env.employee_is_active(junior) and env.login_works("junior")


async def test_employees_can_only_edit_their_own_contact_details(open_env):
    async with open_env() as env:
        person = await env.person("person", 0, ["oms.employee.update", "oms.employee.list"])
        other = await env.person("other")
        path = f"/employees/{person}"
        await env.call(person, "PATCH", path, 200, json={"contact_no": "12345"})
        for change in (
            {"designation": "CEO"},
            {"last_salary": "1"},
            {"department_ids": []},
            {"is_active": False},
            {"contact_no": "1", "employee_id": "X"},
        ):
            await env.call(person, "PATCH", path, 403, json=change)
        # Being able to list employees no longer allows changing them.
        await env.call(person, "PATCH", f"/employees/{other}", 403, json={"contact_no": "1"})


async def test_departments_outside_a_users_scope_look_missing_and_stay_unchanged(open_env):
    actions = ["read", "update", "delete", "list.all"]
    permissions = [f"oms.department.{a}" for a in actions] + [
        f"oms.category.{a}" for a in [*actions, "create"]
    ]
    async with open_env() as env:
        viewer = await env.person("viewer", 0, permissions, department=False)
        scoped = await env.person("scoped", 0, [p for p in permissions if "all" not in p],
                                  department=False)
        manager = await env.person(
            "manager", 0, [*permissions, "oms.department.manage.all", "oms.category.manage.all"],
            department=False,
        )
        department = f"/departments/{env.department_id}"
        category = f"{department}/categories/1"
        for user in (viewer, scoped):
            for method, path, body in (
                ("PATCH", department, {"name": "X"}),
                ("DELETE", department, None),
                ("POST", f"{department}/categories", {"name": "X"}),
                ("PATCH", category, {"name": "X"}),
                ("DELETE", category, None),
            ):
                await env.call(user, method, path, 404, json=body)
        for existing, missing in (
            (department, "/departments/999"),
            (category, f"{department}/categories/999"),
        ):
            assert await env.call(scoped, "GET", existing, 404) == await env.call(
                scoped, "GET", missing, 404
            )
        await env.call(viewer, "GET", department, 200)
        await env.call(manager, "PATCH", category, 200, json={"name": "Renamed"})


# --------------------------------------------------------------------- expenses


CLAIMANT = ["oms.expense.create", "oms.expense.update", "oms.expense.read"]
REVIEWER = ["oms.expense.approve", "oms.expense.list.all", "oms.expense.read"]


async def _claim(env, user, **extra):
    return await env.call(
        user, "POST", "/expenses", 201, json={"expense_date": "2026-12-10", "bus_fare": 500, **extra}
    )


async def test_creator_cannot_approve_a_claim_entered_for_someone_else(open_env):
    async with open_env() as env:
        employee = await env.person("employee", 0, CLAIMANT)
        manager = await env.person(
            "manager", 10, [*CLAIMANT, *REVIEWER, "oms.expense.manage.all"]
        )
        peer = await env.person("peer", 10, REVIEWER)
        director = await env.person("director", 20, REVIEWER)

        claim = await _claim(env, manager, reporty_id=str(employee))
        assert claim["reporty_id"] == str(employee) and claim["created_by"] == str(manager)
        review = {"decision": "approved", "version": claim["version"]}
        path = f"/expenses/{claim['id']}/review"
        await env.call(manager, "POST", path, 403, json=review)
        await env.call(peer, "POST", path, 403, json=review)  # Not above the creator.
        approved = await env.call(director, "POST", path, 200, json=review)
        assert approved["status"] == "approved"


async def test_only_the_reviewed_version_can_be_approved(open_env):
    async with open_env() as env:
        employee = await env.person("employee", 0, CLAIMANT)
        manager = await env.person("manager", 10, REVIEWER)
        claim = await _claim(env, employee)
        path = f"/expenses/{claim['id']}"
        await env.call(manager, "POST", f"{path}/review", 422, json={"decision": "approved"})

        seen = claim["version"]
        await env.call(employee, "PATCH", path, 200, json={"bus_fare": 5000})
        await env.call(
            manager, "POST", f"{path}/review", 409, json={"decision": "approved", "version": seen}
        )
        # A different receipt counts as a change too.
        seen = (await env.call(manager, "GET", path, 200))["version"]
        await env.call(
            employee, "POST", f"{path}/attachments", 201, files=[("files", ("a.pdf", PDF))]
        )
        await env.call(
            manager, "POST", f"{path}/review", 409, json={"decision": "approved", "version": seen}
        )
        current = await env.call(manager, "GET", path, 200)
        assert current["bus_fare"] == "5000.00"
        await env.call(
            manager,
            "POST",
            f"{path}/review",
            200,
            json={"decision": "approved", "version": current["version"]},
        )


async def test_listing_all_expenses_does_not_allow_changing_them(open_env):
    async with open_env() as env:
        employee = await env.person("employee", 0, CLAIMANT)
        viewer = await env.person(
            "viewer", 20, [*CLAIMANT, "oms.expense.delete", "oms.expense.list.all"]
        )
        claim = await _claim(env, employee)
        path = f"/expenses/{claim['id']}"
        await env.call(viewer, "GET", path, 200)
        await env.call(viewer, "PATCH", path, 403, json={"bus_fare": 1})
        await env.call(viewer, "DELETE", path, 403)
        await env.call(
            viewer, "POST", f"{path}/attachments", 403, files=[("files", ("a.pdf", PDF))]
        )
        await env.call(
            viewer, "POST", "/expenses", 403, json={"reporty_id": str(employee), "bus_fare": 1}
        )


async def test_unrealistic_numbers_are_rejected(open_env):
    async with open_env() as env:
        employee = await env.person("employee", 0, CLAIMANT)
        for amount in ("1e30", "10000000.01", "1.005", "NaN", "Infinity", "-1"):
            await env.call(employee, "POST", "/expenses", 422, json={"bus_fare": amount})
        claim = await _claim(env, employee)
        await env.call(
            employee, "PATCH", f"/expenses/{claim['id']}", 422, json={"bus_fare": None}
        )

        hr = await env.person("hr", 10, ["oms.employee.create"])
        role = await env.role("Ordinary")
        for change in (
            {"passout_year": 12},
            {"experience_years": "900"},
            {"last_salary": "-5"},
            {"last_salary": "99999999999999"},
        ):
            payload = _joiner(role, env.department_id, **change)
            await env.call(hr, "POST", "/employees", 422, json=payload)
        payload = _joiner(role, env.department_id)
        payload["family_members"][0]["age"] = 900
        await env.call(hr, "POST", "/employees", 422, json=payload)


# --------------------------------------------------------------------- uploads


def _office_file(folder):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(f"{folder}/document.xml", "<x/>")
    return buffer.getvalue()


async def test_files_are_checked_by_content_and_served_as_downloads(open_env):
    html = b"<html><script>alert(1)</script></html>"
    async with open_env() as env:
        person = await env.person(
            "person",
            0,
            [*CLAIMANT, "oms.work_record.create", "oms.work_record.update", "oms.work_record.read"],
        )
        claim = await _claim(env, person)
        record = await env.call(person, "POST", "/work-records/clock-in", 201, json={})
        receipts = f"/expenses/{claim['id']}/attachments"
        proofs = f"/work-records/{record['id']}/proofs"

        for path in (receipts, proofs):
            for upload in (
                ("receipt.pdf", html, "application/pdf"),
                ("photo.png", html, "image/png"),
                ("page.html", html, "text/html"),
                ("image.svg", b"<svg onload='x()'/>", "image/svg+xml"),
                ("macro.docx", b"PK\x03\x04not a document", "application/msword"),
            ):
                await env.call(person, "POST", path, 400, files=[("files", upload)])

        uploaded = await env.call(
            person,
            "POST",
            proofs,
            201,
            files=[
                ("files", ("photo.html", b"\x89PNG\r\n\x1a\ndata", "text/html")),
                ("files", ("notes.txt", b"plain notes", "text/html")),
                ("files", ("report.docx", _office_file("word"), "x/y")),
            ],
        )
        types = [item["content_type"] for item in uploaded["proof_attachments"]]
        assert types[:2] == ["image/png", "text/plain"] and "wordprocessingml" in types[2]
        assert uploaded["proof_attachments"][0]["stored_filename"].endswith(".png")

        # A file stored before contents were checked may claim to be a web page.
        async with env.oms() as db:
            stored = await db.get(WorkRecord, UUID(record["id"]))
            items = [dict(item) for item in stored.proof_attachments]
            items[0]["content_type"] = "text/html"
            stored.proof_attachments = items
            await db.commit()
        for item in uploaded["proof_attachments"]:
            response = await env.call(person, "GET", f"{proofs}/{item['id']}", 200)
            assert response.headers["content-disposition"].startswith("attachment")
            assert response.headers["x-content-type-options"] == "nosniff"
            assert "sandbox" in response.headers["content-security-policy"]
            assert not response.headers["content-type"].startswith("text/html")


async def test_upload_limits_leave_no_files_behind(open_env, monkeypatch, tmp_path):
    async with open_env() as env:
        person = await env.person("person", 0, CLAIMANT)
        claim = await _claim(env, person)
        path = f"/expenses/{claim['id']}/attachments"

        def leftover():
            return [item for item in (tmp_path / "receipts").rglob("*") if item.is_file()]

        good = ("files", ("a.pdf", PDF, "application/pdf"))
        await env.call(person, "POST", path, 400, files=[good, ("files", ("b.pdf", b"nope"))])
        await env.call(person, "POST", path, 400, files=[good] * 11)
        monkeypatch.setattr(settings, "upload_max_total_size_bytes", len(PDF) + 1)
        await env.call(person, "POST", path, 413, files=[good, good])
        assert leftover() == []

        monkeypatch.setattr(settings, "upload_max_files_per_record", 1)
        await env.call(person, "POST", path, 201, files=[good])
        await env.call(person, "POST", path, 409, files=[good])
        assert len(leftover()) == 1


async def test_oversized_requests_are_refused(open_env):
    async def chunks():
        for _ in range(3):
            yield b" " * (512 * 1024)

    async with open_env() as env:
        person = await env.person("person", 0, ["oms.dar.create", *CLAIMANT])
        big = {"notes": "x" * (1024 * 1024)}
        await env.call(person, "POST", "/expenses", 413, json=big)
        await env.call(  # No Content-Length header.
            person, "POST", "/expenses", 413, content=chunks(),
            headers={"content-type": "application/json"},
        )

        nested = {}
        for _ in range(10):
            nested = {"a": nested}
        task = {"activity_date": "2026-12-10", "department_id": env.department_id, "title": "T"}
        for form in (nested, {"a": "x" * 30_000}):
            await env.call(person, "POST", "/dar/tasks", 422, json={**task, "activity_form": form})
        await env.call(
            person, "POST", "/dar/tasks", 201, json={**task, "activity_form": {"a": [{"b": 1}]}}
        )


# --------------------------------------------------------------------- field queries


async def test_field_query_ownership_and_independent_approval(open_env):
    basics = ["oms.field_query.create", "oms.field_query.read", "oms.field_query.update",
              "oms.field_query.list", "oms.field_query.expense.create", "oms.field_query.approve"]
    async with open_env() as env:
        owner = await env.person("owner", 10, basics)
        stranger = await env.person("stranger", 10, basics)
        junior = await env.person("junior", 0, basics)
        manager = await env.person("manager", 10, [*basics, "oms.field_query.manage.all"])
        former = await env.person("former", active=False)

        body = {"category": "general", "details": {"issue": "Broken light"}}
        query = await env.call(owner, "POST", "/field-queries", 201, json=body)
        path = f"/field-queries/{query['id']}"
        await env.call(stranger, "PATCH", path, 403, json={"comment": "hi"})
        await env.call(stranger, "PATCH", path, 403, json={"assigned_to": str(stranger)})
        await env.call(owner, "PATCH", path, 200, json={"comment": "Any news?"})
        await env.call(owner, "PATCH", path, 403, json={"status": "in_progress"})
        await env.call(manager, "PATCH", path, 409, json={"assigned_to": str(former)})
        await env.call(manager, "PATCH", path, 200, json={"assigned_to": str(stranger)})
        await env.call(stranger, "GET", path, 200)
        await env.call(stranger, "PATCH", path, 200, json={"status": "in_progress"})
        await env.call(stranger, "PATCH", path, 403, json={"assigned_to": str(owner)})

        body = {
            "category": "expense",
            "details": {"type": "Advance for field work", "exact_reason": "Trip"},
        }
        expense = await env.call(owner, "POST", "/field-queries", 201, json=body)
        decision = f"/field-queries/{expense['id']}/expense-decision"
        await env.call(owner, "POST", decision, 403, json={"decision": "approve"})
        await env.call(junior, "POST", decision, 403, json={"decision": "approve"})
        await env.call(manager, "POST", decision, 200, json={"decision": "approve"})

        page = await env.call(owner, "GET", "/field-queries?limit=1&offset=1", 200)
        assert len(page) == 1
        await env.call(owner, "GET", "/field-queries?limit=201", 422)


# --------------------------------------------------------------------- work records


WORKER = [f"oms.work_record.{a}" for a in ("create", "read", "update", "delete", "list")]
SUPERVISOR = [*WORKER, "oms.work_record.list.all", "oms.work_record.manage.all",
              "oms.work_record.verify.send"]


async def test_employees_cannot_choose_their_own_times(open_env):
    async with open_env() as env:
        worker = await env.person("worker", 0, WORKER)
        viewer = await env.person("viewer", 10, [*WORKER, "oms.work_record.list.all"])
        boss = await env.person("boss", 10, SUPERVISOR)
        started = datetime.now(UTC)
        long_ago = (started - timedelta(hours=9)).isoformat()

        record = await env.call(
            worker, "POST", "/work-records/clock-in", 201,
            json={"clock_in_at": long_ago, "correction_reason": "because"},
        )
        assert datetime.fromisoformat(record["clock_in_at"]) >= started
        path = f"/work-records/{record['id']}"
        await env.call(viewer, "POST", f"{path}/clock-out", 403)
        future = (started + timedelta(hours=9)).isoformat()
        done = await env.call(
            worker, "POST", f"{path}/clock-out", 200, json={"clock_out_at": future}
        )
        assert done["total_minutes"] == 0 and done["time_correction_reason"] is None

        other = {"employee_id": str(worker), "clock_in_at": long_ago}
        await env.call(boss, "POST", "/work-records/clock-in", 422, json=other)
        await env.call(
            boss, "POST", "/work-records/clock-in", 422,
            json={**other, "clock_in_at": future, "correction_reason": "Phone was broken"},
        )
        fixed = await env.call(
            boss, "POST", "/work-records/clock-in", 201,
            json={**other, "correction_reason": "Phone was broken"},
        )
        assert datetime.fromisoformat(fixed["clock_in_at"]) == datetime.fromisoformat(long_ago)
        assert fixed["time_correction_reason"] == "Clock-in: Phone was broken"
        assert fixed["time_corrected_by"] == str(boss)


async def test_inactive_employees_get_no_shifts_links_or_reminders(open_env, monkeypatch):
    permissions = [*SUPERVISOR, "oms.employee.delete", "oms.employee.manage.all"]
    async with open_env() as env:
        worker = await env.person("worker", 0, WORKER)
        former = await env.person("former", 0, WORKER, active=False)
        boss = await env.person("boss", 10, permissions)

        await env.call(former, "POST", "/work-records/clock-in", 403, json={})
        await env.call(
            boss, "POST", "/work-records/clock-in", 403, json={"employee_id": str(former)}
        )

        record = await env.call(worker, "POST", "/work-records/clock-in", 201, json={})
        link_path = f"/work-records/{record['id']}/verification-link"
        link = await env.call(boss, "POST", link_path, 201, json={})
        await env.call(boss, "DELETE", f"/employees/{worker}", 204)
        await env.call(None, "GET", f"/work-records/verify/{link['token']}", 404)
        await env.call(None, "POST", f"/work-records/verify/{link['token']}", 404)
        await env.call(boss, "POST", link_path, 409, json={})

        sent = []
        monkeypatch.setattr(
            work_service, "_send_work_verification_email", lambda *args: sent.append(args)
        )
        async with env.oms() as db:
            stored = await db.get(WorkRecord, UUID(record["id"]))
            due = work_service._as_utc(stored.clock_in_at) + timedelta(minutes=61)
            assert await work_service.process_due_work_record_reminders(db, now=due) == 0
        assert sent == []


async def test_employees_cannot_request_or_redirect_their_own_checks(open_env):
    async with open_env() as env:
        boss = await env.person("boss", 10, SUPERVISOR)
        worker = await env.person("worker", 0, WORKER)
        await env.person("former", active=False)
        own = await env.call(boss, "POST", "/work-records/clock-in", 201, json={})
        await env.call(boss, "POST", f"/work-records/{own['id']}/verification-link", 403, json={})

        record = await env.call(worker, "POST", "/work-records/clock-in", 201, json={})
        path = f"/work-records/{record['id']}"
        for address in ("outsider@evil.example", "former@example.com"):
            await env.call(
                boss, "POST", f"{path}/verification-link", 400, json={"recipient_email": address}
            )
        await env.call(
            boss, "POST", f"{path}/verification-link", 201,
            json={"recipient_email": "Worker@example.com"},
        )
        checks = (await env.call(worker, "GET", path, 200))["activity_checks"]
        assert [check["sent_by"] for check in checks] == [str(boss)]


async def test_opening_a_link_does_not_confirm_work(open_env):
    async with open_env() as env:
        boss = await env.person("boss", 10, SUPERVISOR)
        worker = await env.person("worker", 0, WORKER)
        record = await env.call(worker, "POST", "/work-records/clock-in", 201, json={})
        path = f"/work-records/{record['id']}"
        link = await env.call(boss, "POST", f"{path}/verification-link", 201, json={})
        verify = f"/work-records/verify/{link['token']}"

        browser = {"accept": "text/html"}
        page = await env.call(None, "GET", verify, 200, headers=browser)
        assert '<form method="post">' in page.text
        assert "form-action 'self'" in page.headers["content-security-policy"]
        await env.call(None, "GET", verify, 200)
        assert (await env.call(worker, "GET", path, 200))["verification_status"] == "pending"

        # What a browser sends when the button is pressed.
        form = {**browser, "content-type": "application/x-www-form-urlencoded"}
        page = await env.call(None, "POST", verify, 200, headers=form)
        assert "confirmed" in page.text
        assert (await env.call(worker, "GET", path, 200))["verification_status"] == "verified"
        await env.call(None, "POST", verify, 404)


async def test_completed_work_is_frozen(open_env):
    async with open_env() as env:
        boss = await env.person("boss", 10, SUPERVISOR)
        worker = await env.person("worker", 0, WORKER)
        record = await env.call(worker, "POST", "/work-records/clock-in", 201, json={})
        path = f"/work-records/{record['id']}"
        upload = {"files": [("files", ("a.pdf", PDF))]}
        proof = (await env.call(worker, "POST", f"{path}/proofs", 201, **upload))[
            "proof_attachments"
        ][0]
        await env.call(worker, "POST", f"{path}/clock-out", 200)

        for user in (worker, boss):
            await env.call(user, "PATCH", path, 409, json={"notes": "changed"})
            await env.call(user, "POST", f"{path}/proofs", 409, **upload)
            await env.call(user, "DELETE", f"{path}/proofs/{proof['id']}", 409)
        await env.call(worker, "DELETE", path, 409)
        await env.call(worker, "GET", f"{path}/proofs/{proof['id']}", 200)
        await env.call(boss, "DELETE", path, 204)


async def test_database_allows_one_active_shift_per_employee(open_env):
    async with open_env() as env:
        worker = await env.person("worker", 0, WORKER)
        await env.call(worker, "POST", "/work-records/clock-in", 201, json={})
        await env.call(worker, "POST", "/work-records/clock-in", 409, json={})
        async with env.oms() as db:
            db.add(
                WorkRecord(
                    employee_id=worker,
                    work_date=date(2026, 1, 1),
                    session_no=1,
                    clock_in_at=datetime.now(UTC),
                    activity_checks=[],
                    proof_attachments=[],
                    created_by=worker,
                )
            )
            with pytest.raises(IntegrityError):
                await db.commit()
        await env.call(worker, "GET", "/work-records?limit=201", 422)


# --------------------------------------------------------------------- daily reports


async def test_locked_and_foreign_daily_reports_are_protected(open_env):
    dar = [f"oms.dar.{action}" for action in ("create", "read", "update", "delete", "list.all")]
    async with open_env() as env:
        worker = await env.person("worker", 0, [*WORKER, *dar])
        other = await env.person("other", 0, [*WORKER, *dar])
        task = {"activity_date": "2026-12-10", "department_id": env.department_id, "title": "T"}
        locked = await env.call(
            worker, "POST", "/dar/tasks", 201, json={**task, "lock_in_recorder": True}
        )
        await env.call(worker, "DELETE", f"/dar/{locked['id']}", 409)

        # Seeing every report does not allow changing or linking it.
        open_report = await env.call(worker, "POST", "/dar/tasks", 201, json=task)
        path = f"/dar/{open_report['id']}"
        await env.call(other, "GET", path, 200)
        await env.call(other, "PATCH", path, 403, json={"title": "X"})
        await env.call(other, "DELETE", path, 403)
        linked = {"dar_entry_id": open_report["id"]}
        await env.call(other, "POST", "/work-records/clock-in", 403, json=linked)
        record = await env.call(other, "POST", "/work-records/clock-in", 201, json={})
        await env.call(other, "PATCH", f"/work-records/{record['id']}", 403, json=linked)
        await env.call(other, "POST", f"/work-records/{record['id']}/clock-out", 403, json=linked)
        await env.call(worker, "DELETE", path, 204)


# --------------------------------------------------------------------- configuration


def test_production_refuses_to_start_without_a_usable_encryption_key(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("OMS_DATABASE_URL", "postgresql://user:db-password@localhost/oms")
    for key in ("", "not-a-fernet-key"):
        monkeypatch.setenv("OMS_ENCRYPTION_KEY", key)
        with pytest.raises(ValidationError) as error:
            Settings(_env_file=None)
        assert "OMS_ENCRYPTION_KEY" in str(error.value)
        assert "db-password" not in str(error.value)
    monkeypatch.setenv("OMS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    Settings(_env_file=None)


async def test_legacy_expenses_without_a_creator_can_still_be_reviewed(open_env):
    async with open_env() as env:
        employee = await env.person("employee", 0, CLAIMANT)
        manager = await env.person("manager", 10, REVIEWER)
        claim = await _claim(env, employee)
        async with env.oms() as db:
            stored = await db.get(Expense, UUID(claim["id"]))
            stored.created_by = stored.updated_by = None
            await db.commit()
        await env.call(
            manager, "POST", f"/expenses/{claim['id']}/review", 200,
            json={"decision": "approved", "version": 1},
        )
