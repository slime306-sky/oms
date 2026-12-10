from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from os_acm.core.database import get_db as get_acm_db
from os_acm.integration import permissions
from os_acm.model import Base as ACMBase
from os_acm.model import Permission, Role, RolePermission, Service, UserRole
from os_acm.services.access import get_current_user
from os_auth.core.database import Base as AuthBase
from os_oms.core.database import get_db as get_oms_db
from os_oms.main import app
from os_oms.model import Base, Category, Department, Employee, FamilyMember, Gender
import os_oms.services.employees as employee_service_module


def test_oms_health() -> None:
    client = TestClient(app)
    response = client.get("/oms/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "module": "oms"}


def test_oms_protected_routes_require_auth() -> None:
    client = TestClient(app)
    for path in ("/oms/employees", "/oms/employees/me", "/oms/departments"):
        response = client.get(path)
        assert response.status_code in {401, 403}


def test_oms_permissions_declared() -> None:
    permissions._declared_permissions.clear()
    import importlib
    import os_oms.integration.acm_permissions as oms_perms

    importlib.reload(oms_perms)
    names = [name for name, _ in permissions._declared_permissions]
    assert not any(name.startswith("oms.order.") for name in names)
    for expected in (
        "oms.employee.create",
        "oms.employee.list",
        "oms.department.create",
        "oms.department.list",
        "oms.department.list.all",
        "oms.category.create",
        "oms.category.list",
        "oms.category.list.all",
        "oms.family_member.create",
        "oms.family_member.list",
    ):
        assert expected in names


async def test_employee_department_family_models_and_encryption() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    auth_user_id = uuid4()

    async with session_factory() as session:
        dept = Department(name="Engineering")
        emp = Employee(
            user_id=auth_user_id,
            employee_id="EMP-001",
            first_name="Ada",
            last_name="Lovelace",
            gender=Gender.FEMALE,
            pan="ABCDE1234F",
            qualifications=["B.Tech"],
            skills=["Python", "FastAPI"],
            departments=[dept],
            family_members=[
                FamilyMember(member_name="Byron", relation="Father"),
            ],
        )
        session.add(emp)
        await session.commit()

    async with session_factory() as session:
        loaded = await session.get(Employee, auth_user_id)
        assert loaded is not None
        assert loaded.user_id == auth_user_id
        assert loaded.pan == "ABCDE1234F"
        assert loaded.qualifications == ["B.Tech"]
        assert loaded.skills == ["Python", "FastAPI"]

    await engine.dispose()


async def test_create_employee_with_auth_and_acm(monkeypatch) -> None:
    # Isolated in-memory Auth DB (sync)
    auth_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AuthBase.metadata.create_all(auth_engine)
    auth_session_factory = sessionmaker(bind=auth_engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(employee_service_module, "AuthSessionLocal", auth_session_factory)

    # Isolated in-memory OMS DB (async)
    oms_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with oms_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    oms_session_factory = async_sessionmaker(oms_engine, expire_on_commit=False)

    # Isolated in-memory ACM DB (async)
    acm_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with acm_engine.begin() as conn:
        await conn.run_sync(ACMBase.metadata.create_all)
    acm_session_factory = async_sessionmaker(acm_engine, expire_on_commit=False)
    monkeypatch.setattr(employee_service_module, "ACMSessionFactory", acm_session_factory)

    # Seed ACM service, permission, role, and caller user_role
    caller_user_id = uuid4()
    async with acm_session_factory() as acm_db:
        svc = Service(identifier="oms", name="OMS", permission_config_path="acm_permissions.py")
        acm_db.add(svc)
        await acm_db.flush()

        perm = Permission(service_id=svc.id, name="oms.employee.create", description="Create")
        role = Role(name="OMS Admin", description="Admin")
        employee_role = Role(name="OMS Employee", description="Employee")
        acm_db.add_all([perm, role, employee_role])
        await acm_db.flush()

        acm_db.add(RolePermission(role_id=role.id, permission_id=perm.id))
        acm_db.add(UserRole(user_id=caller_user_id, role_id=role.id))
        await acm_db.commit()
        target_role_id = employee_role.id

    async with oms_session_factory() as oms_db:
        dept = Department(name="Operations")
        oms_db.add(dept)
        await oms_db.commit()
        dept_id = dept.id

    class _FakeUser:
        def __init__(self, user_id):
            self.id = user_id
            self.user_id = user_id

    async def override_oms_db():
        async with oms_session_factory() as session:
            yield session

    async def override_acm_db():
        async with acm_session_factory() as session:
            yield session

    app.dependency_overrides[get_oms_db] = override_oms_db
    app.dependency_overrides[get_acm_db] = override_acm_db
    app.dependency_overrides[get_current_user] = lambda: _FakeUser(caller_user_id)

    sent_emails: list[dict] = []
    sent_otps: list[str] = []

    monkeypatch.setattr(
        employee_service_module,
        "_send_employee_credentials_email",
        lambda email, username, password, employee_id: sent_emails.append(
            {
                "email": email,
                "username": username,
                "password": password,
                "employee_id": employee_id,
            }
        ),
    )
    monkeypatch.setattr(
        employee_service_module,
        "issue_email_otp",
        lambda _auth_db, user_id: sent_otps.append(str(user_id)),
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/oms/employees",
            json={
                "email": "ada@example.com",
                "username": "Ada Lovelace",
                "role_id": str(target_role_id),
                "interview_date": "2026-12-01T10:00:00Z",
                "first_name": "Ada",
                "middle_name": "Augusta",
                "last_name": "Lovelace",
                "gender": "female",
                "contact_no": "9876543210",
                "alt_contact_no": "9876543211",
                "date_of_birth": "1995-12-10",
                "pan": "ABCDE1234F",
                "aadhar": "123456789012",
                "current_address": "10 Downing Street",
                "permanent_address": "10 Downing Street",
                "bank_name": "State Bank",
                "bank_account_no": "1234567890",
                "bank_ifsc": "SBIN0001234",
                "qualifications": ["B.Tech"],
                "passout_year": 2017,
                "experience_years": "5.50",
                "last_salary": "120000.00",
                "skills": ["Python", "FastAPI"],
                "designation": "Engineer",
                "location": "Ahmedabad",
                "date_of_joining": "2026-12-08",
                "department_ids": [dept_id],
                "family_members": [
                    {
                        "member_name": "Byron",
                        "relation": "Father",
                        "date_of_birth": "1965-01-01",
                        "age": 60,
                        "occupation": "Poet",
                    },
                ],
            },
        )
        assert response.status_code == 201, response.text
        data = response.json()
        assert data["email"] == "ada@example.com"
        assert data["username"] == "Ada Lovelace"
        expected_tail = str(data["user_id"]).replace("-", "")[-4:].upper()
        assert data["employee_id"] == f"LAOPE1226{expected_tail}"
        assert data["role_id"] == str(target_role_id)
        assert data["department_ids"] == [dept_id]
        assert len(sent_otps) == 1
        assert len(sent_emails) == 1
        assert sent_emails[0]["email"] == "ada@example.com"
        assert sent_emails[0]["employee_id"] == data["employee_id"]
        assert len(sent_emails[0]["password"]) >= 12

        # Missing required fields -> 422
        missing_fields_resp = client.post(
            "/oms/employees",
            json={
                "email": "incomplete@example.com",
                "password": "strong-password-123",
                "first_name": "No",
                "last_name": "Details",
                "department_ids": [],
            },
        )
        assert missing_fields_resp.status_code == 422
    finally:
        app.dependency_overrides.clear()
        await oms_engine.dispose()
        await acm_engine.dispose()
        auth_engine.dispose()


async def test_department_multiple_categories() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        dept = Department(
            name="IT",
            categories=[
                Category(name="Hardware", description="Laptops and peripherals"),
                Category(name="Software", description="Licenses and tools"),
            ],
        )
        session.add(dept)
        await session.commit()
        dept_id = dept.id

    async with session_factory() as session:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        result = await session.execute(
            select(Department)
            .options(selectinload(Department.categories))
            .where(Department.id == dept_id)
        )
        loaded = result.scalar_one()
        assert {c.name for c in loaded.categories} == {"Hardware", "Software"}

    await engine.dispose()


async def test_list_departments_permission_scoping() -> None:
    oms_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with oms_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    oms_session_factory = async_sessionmaker(oms_engine, expire_on_commit=False)

    acm_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with acm_engine.begin() as conn:
        await conn.run_sync(ACMBase.metadata.create_all)
    acm_session_factory = async_sessionmaker(acm_engine, expire_on_commit=False)

    regular_user_id = uuid4()
    admin_user_id = uuid4()
    no_perm_user_id = uuid4()

    async with oms_session_factory() as oms_db:
        dept_eng = Department(name="Engineering")
        dept_hr = Department(name="HR")
        emp = Employee(
            user_id=regular_user_id,
            first_name="Regular",
            last_name="User",
            departments=[dept_eng],
        )
        oms_db.add_all([dept_eng, dept_hr, emp])
        await oms_db.commit()

    async with acm_session_factory() as acm_db:
        svc = Service(identifier="oms", name="OMS", permission_config_path="acm_permissions.py")
        acm_db.add(svc)
        await acm_db.flush()

        perm_list = Permission(service_id=svc.id, name="oms.department.list", description="Own")
        perm_list_all = Permission(
            service_id=svc.id, name="oms.department.list.all", description="All"
        )
        role_user = Role(name="Employee", description="Regular user")
        role_admin = Role(name="Admin", description="Higher authority")
        acm_db.add_all([perm_list, perm_list_all, role_user, role_admin])
        await acm_db.flush()

        acm_db.add(RolePermission(role_id=role_user.id, permission_id=perm_list.id))
        acm_db.add(RolePermission(role_id=role_admin.id, permission_id=perm_list_all.id))
        acm_db.add(UserRole(user_id=regular_user_id, role_id=role_user.id))
        acm_db.add(UserRole(user_id=admin_user_id, role_id=role_admin.id))
        await acm_db.commit()

    class _FakeUser:
        def __init__(self, user_id):
            self.id = user_id
            self.user_id = user_id

    current_uid = {"id": regular_user_id}

    async def override_oms_db():
        async with oms_session_factory() as session:
            yield session

    async def override_acm_db():
        async with acm_session_factory() as session:
            yield session

    app.dependency_overrides[get_oms_db] = override_oms_db
    app.dependency_overrides[get_acm_db] = override_acm_db
    app.dependency_overrides[get_current_user] = lambda: _FakeUser(current_uid["id"])

    try:
        client = TestClient(app)

        # Regular user with oms.department.list sees only Engineering
        res_user = client.get("/oms/departments")
        assert res_user.status_code == 200, res_user.text
        assert [d["name"] for d in res_user.json()["departments"]] == ["Engineering"]

        # Higher authority with oms.department.list.all sees both Engineering and HR
        current_uid["id"] = admin_user_id
        res_admin = client.get("/oms/departments")
        assert res_admin.status_code == 200, res_admin.text
        assert {d["name"] for d in res_admin.json()["departments"]} == {"Engineering", "HR"}

        # User with neither permission gets 403
        current_uid["id"] = no_perm_user_id
        res_none = client.get("/oms/departments")
        assert res_none.status_code == 403
    finally:
        app.dependency_overrides.clear()
        await oms_engine.dispose()
        await acm_engine.dispose()


async def test_list_employees_and_categories_permission_scoping() -> None:
    oms_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with oms_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    oms_session_factory = async_sessionmaker(oms_engine, expire_on_commit=False)

    acm_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with acm_engine.begin() as conn:
        await conn.run_sync(ACMBase.metadata.create_all)
    acm_session_factory = async_sessionmaker(acm_engine, expire_on_commit=False)

    regular_user_id = uuid4()
    other_user_id = uuid4()
    admin_user_id = uuid4()

    async with oms_session_factory() as oms_db:
        dept_eng = Department(name="Engineering", categories=[Category(name="Backend")])
        dept_hr = Department(name="HR", categories=[Category(name="Payroll")])
        emp_regular = Employee(
            user_id=regular_user_id,
            first_name="Regular",
            last_name="User",
            departments=[dept_eng],
        )
        emp_other = Employee(
            user_id=other_user_id,
            first_name="Other",
            last_name="User",
            departments=[dept_hr],
        )
        oms_db.add_all([dept_eng, dept_hr, emp_regular, emp_other])
        await oms_db.commit()
        eng_id = dept_eng.id
        hr_id = dept_hr.id

    async with acm_session_factory() as acm_db:
        svc = Service(identifier="oms", name="OMS", permission_config_path="acm_permissions.py")
        acm_db.add(svc)
        await acm_db.flush()

        p_cat = Permission(service_id=svc.id, name="oms.category.list", description="Own")
        p_cat_all = Permission(service_id=svc.id, name="oms.category.list.all", description="All")
        role_user = Role(name="Employee", description="Regular user")
        role_admin = Role(name="Admin", description="Higher authority")
        acm_db.add_all([p_cat, p_cat_all, role_user, role_admin])
        await acm_db.flush()

        acm_db.add_all(
            [
                RolePermission(role_id=role_user.id, permission_id=p_cat.id),
                RolePermission(role_id=role_admin.id, permission_id=p_cat_all.id),
                UserRole(user_id=regular_user_id, role_id=role_user.id),
                UserRole(user_id=admin_user_id, role_id=role_admin.id),
            ]
        )
        await acm_db.commit()

    class _FakeUser:
        def __init__(self, user_id):
            self.id = user_id
            self.user_id = user_id

    current_uid = {"id": regular_user_id}

    async def override_oms_db():
        async with oms_session_factory() as session:
            yield session

    async def override_acm_db():
        async with acm_session_factory() as session:
            yield session

    app.dependency_overrides[get_oms_db] = override_oms_db
    app.dependency_overrides[get_acm_db] = override_acm_db
    app.dependency_overrides[get_current_user] = lambda: _FakeUser(current_uid["id"])

    try:
        client = TestClient(app)

        # Regular user sees only own department categories
        assert client.get(f"/oms/departments/{eng_id}/categories").status_code == 200
        assert client.get(f"/oms/departments/{hr_id}/categories").status_code == 403

        # Higher authority sees any department's categories
        current_uid["id"] = admin_user_id
        assert client.get(f"/oms/departments/{hr_id}/categories").status_code == 200
    finally:
        app.dependency_overrides.clear()
        await oms_engine.dispose()
        await acm_engine.dispose()


async def test_soft_delete_and_patch_sync_with_auth(monkeypatch) -> None:
    import pytest
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from os_acm.core.database import Base as ACMBase, get_db as get_acm_db
    from os_acm.services.access import get_current_user
    from os_auth.core.database import Base as AuthBase
    from os_auth.models.users import User as AuthUser
    from os_auth.services.auth_services import AccountDisabled, AuthService
    from os_oms.core.database import get_db as get_oms_db
    from os_oms.main import app
    from os_oms.services import employees as emp_services

    oms_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with oms_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    oms_session_factory = async_sessionmaker(oms_engine, expire_on_commit=False)

    acm_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with acm_engine.begin() as conn:
        await conn.run_sync(ACMBase.metadata.create_all)
    acm_session_factory = async_sessionmaker(acm_engine, expire_on_commit=False)

    auth_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AuthBase.metadata.create_all(bind=auth_engine)
    auth_session_factory = sessionmaker(bind=auth_engine, autocommit=False, autoflush=False)
    monkeypatch.setattr(emp_services, "AuthSessionLocal", auth_session_factory)

    admin_id = uuid4()

    with auth_session_factory() as auth_db:
        identity = AuthService().register_user(
            auth_db,
            "sync.emp@example.com",
            "syncemp",
            "StrongPass1@34",
        )
        user = auth_db.query(AuthUser).filter(AuthUser.user_id == identity.user_id).one()
        user.is_verified = True
        auth_db.commit()
        emp_id = identity.user_id

    async with acm_session_factory() as acm_db:
        svc = Service(identifier="oms", name="OMS", permission_config_path="acm_permissions.py")
        acm_db.add(svc)
        await acm_db.flush()
        role = Role(name="oms_admin", description="OMS admin")
        acm_db.add(role)
        await acm_db.flush()
        for code in ("oms.employee.list", "oms.employee.read", "oms.employee.update", "oms.employee.delete"):
            perm = Permission(service_id=svc.id, name=code, description=code)
            acm_db.add(perm)
            await acm_db.flush()
            acm_db.add(RolePermission(role_id=role.id, permission_id=perm.id))
        acm_db.add(UserRole(user_id=admin_id, role_id=role.id))
        await acm_db.commit()

    async with oms_session_factory() as oms_db:
        oms_db.add(
            Employee(
                user_id=emp_id,
                employee_id="LAENG1226SYNC",
                first_name="Sync",
                middle_name="M",
                last_name="Emp",
                gender=Gender.OTHER,
                is_active=True,
                is_tms_user=False,
            )
        )
        await oms_db.commit()

    class _FakeUser:
        id = admin_id
        user_id = admin_id

    async def override_oms_db():
        async with oms_session_factory() as session:
            yield session

    async def override_acm_db():
        async with acm_session_factory() as session:
            yield session

    app.dependency_overrides[get_oms_db] = override_oms_db
    app.dependency_overrides[get_acm_db] = override_acm_db
    app.dependency_overrides[get_current_user] = lambda: _FakeUser()

    try:
        client = TestClient(app)

        del_resp = client.delete(f"/oms/employees/{emp_id}")
        assert del_resp.status_code == 204, del_resp.text

        detail = client.get(f"/oms/employees/{emp_id}").json()
        assert detail["is_active"] is False
        assert detail["date_of_leaving"] is not None

        with auth_session_factory() as auth_db:
            with pytest.raises(AccountDisabled):
                AuthService().authenticate_user(auth_db, "sync.emp@example.com", "StrongPass1@34")

        patch_on = client.patch(f"/oms/employees/{emp_id}", json={"is_active": True})
        assert patch_on.status_code == 200, patch_on.text
        assert patch_on.json()["is_active"] is True

        with auth_session_factory() as auth_db:
            tokens = AuthService().authenticate_user(auth_db, "sync.emp@example.com", "StrongPass1@34")
            assert tokens.access_token

        patch_off = client.patch(f"/oms/employees/{emp_id}", json={"is_active": False})
        assert patch_off.status_code == 200, patch_off.text

        with auth_session_factory() as auth_db:
            with pytest.raises(AccountDisabled):
                AuthService().authenticate_user(auth_db, "sync.emp@example.com", "StrongPass1@34")
    finally:
        app.dependency_overrides.clear()
        await oms_engine.dispose()
        await acm_engine.dispose()
        auth_engine.dispose()

