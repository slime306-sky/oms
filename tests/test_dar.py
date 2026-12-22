from datetime import date
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from os_acm.core.database import get_db as get_acm_db
from os_acm.model import Base as ACMBase
from os_acm.model import Permission, Role, RolePermission, Service, UserRole
from os_acm.services.access import get_current_user
from os_oms.core.database import get_db as get_oms_db
from os_oms.main import app
from os_oms.model import Base, Department, Employee
from tests.crm_support import Activity, CRMTestDB, Customer, Inquiry


async def _setup_dar_test_env():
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

    user_id = uuid4()

    async with oms_session_factory() as oms_db:
        dept = Department(name="Sales")
        emp = Employee(
            user_id=user_id,
            employee_id="EMP01",
            first_name="Raj",
            last_name="Patel",
            departments=[dept],
        )
        oms_db.add_all([dept, emp])
        await oms_db.commit()
        await oms_db.refresh(dept)
        dept_id = dept.id

    async with acm_session_factory() as acm_db:
        service = Service(identifier="oms", name="OMS", permission_config_path="acm_permissions.py")
        acm_db.add(service)
        await acm_db.flush()

        role = Role(name="dar_admin", description="DAR Admin")
        acm_db.add(role)
        await acm_db.flush()

        perm_names = [
            "oms.dar.create",
            "oms.dar.list",
            "oms.dar.list.all",
            "oms.dar.read",
            "oms.dar.update",
            "oms.dar.delete",
        ]
        for perm_name in perm_names:
            perm = Permission(name=perm_name, service_id=service.id)
            acm_db.add(perm)
            await acm_db.flush()
            acm_db.add(RolePermission(role_id=role.id, permission_id=perm.id))

        acm_db.add(UserRole(user_id=user_id, role_id=role.id))
        await acm_db.commit()

    async def override_oms_db():
        async with oms_session_factory() as session:
            yield session

    async def override_acm_db():
        async with acm_session_factory() as session:
            yield session

    async def override_current_user():
        return SimpleNamespace(id=user_id)

    app.dependency_overrides[get_oms_db] = override_oms_db
    app.dependency_overrides[get_acm_db] = override_acm_db
    app.dependency_overrides[get_current_user] = override_current_user

    return user_id, dept_id, oms_engine, acm_engine


def _sales_body(dept_id: int, **overrides) -> dict:
    body = {
        "activity_date": "2026-12-08",
        "department_id": dept_id,
        "title": "Initial site visit",
        "description": "Met client at site",
        "location": "Ahmedabad",
        "activity_time": "10:30:00",
        "lead_type": "new",
        "channel": "VISIT",
        "execution_status": "COMPLETED",
        "type_code": "NEW",
        "location_code": "LOCAL",
        "category_code": "SALES",
        "activity_code": "DEMO",
        "followup_action_code": "EMAIL",
        "response_code": "HOT",
        "source_code": "REFERENCED-SELF",
        "application_type_code": "COMMERCIAL",
        "remark": "Hot lead",
        "requirement": "10kW rooftop",
        "customer": {
            "name": "Acme Industries",
            "contact_person": "Vikram Shah",
            "area": "GIDC",
            "city": "Ahmedabad",
            "phone": "+91-9876543210",
            "site_address": "Plot 42, GIDC Estate",
        },
    }
    body.update(overrides)
    return body


def _old_body(dept_id: int, customer_id: str, **overrides) -> dict:
    body = {
        "activity_date": "2026-12-08",
        "department_id": dept_id,
        "title": "Follow-up call",
        "activity_time": "15:00:00",
        "lead_type": "old",
        "customer_id": customer_id,
        "channel": "CALL",
        "execution_status": "COMPLETED",
        "activity_code": "OTHER",
        "response_code": "WARM",
        "remark": "Discussed pricing",
    }
    body.update(overrides)
    return body


async def test_dar_sales_goes_through_crm() -> None:
    user_id, dept_id, oms_engine, acm_engine = await _setup_dar_test_env()
    crm = await CRMTestDB().start()
    try:
        client = TestClient(app)

        # 1. NEW lead: CRM creates the customer and the inquiry; OMS keeps only the ids.
        new_resp = client.post("/oms/dar/sales", json=_sales_body(dept_id))
        assert new_resp.status_code == 201, new_resp.text
        new_data = new_resp.json()
        today_code = date.today().strftime("%d%m%y")
        assert new_data["sr_no"] == 1
        assert new_data["custom_id"] == f"EMP01{today_code}001"
        detail = new_data["sales_detail"]
        assert detail["lead_type"] == "new"
        assert detail["crm_inquiry_no"].startswith("INQ-")
        assert "customer" not in detail
        customer_id = detail["customer_id"]
        async with crm.factory() as crm_db:
            customer = await crm_db.get(Customer, UUID(customer_id))
            assert customer.name == "Acme Industries" and customer.origin == "DAR"
            inquiry = await crm_db.get(Inquiry, UUID(detail["crm_inquiry_id"]))
            assert (inquiry.stage, inquiry.owner_id) == ("UCC", user_id)
            assert inquiry.source_dar_entry_id == UUID(new_data["id"])

        # 2. OLD lead: activity on the same open inquiry.
        old_resp = client.post("/oms/dar/sales", json=_old_body(dept_id, customer_id))
        assert old_resp.status_code == 201, old_resp.text
        old_data = old_resp.json()
        assert old_data["sr_no"] == 2
        assert old_data["sales_detail"]["crm_inquiry_id"] == detail["crm_inquiry_id"]
        assert await crm.count(Activity) == 2

        # 3. Shape validation stays in OMS.
        bad_new = _sales_body(dept_id)
        del bad_new["customer"]
        assert client.post("/oms/dar/sales", json=bad_new).status_code == 422
        bad_old = _old_body(dept_id, customer_id)
        del bad_old["customer_id"]
        assert client.post("/oms/dar/sales", json=bad_old).status_code == 422

        # 4. CRM rejections reach the client and nothing is saved.
        rejected = client.post("/oms/dar/sales", json=_sales_body(dept_id, response_code="MEH"))
        assert rejected.status_code == 422
        assert rejected.json()["detail"]["code"] == "validation"
        assert "response_code" in rejected.json()["detail"]["field_errors"]
        unknown = client.post("/oms/dar/sales", json=_old_body(dept_id, str(uuid4())))
        assert unknown.status_code == 404
        assert len(client.get("/oms/dar", params={"dar_type": "sales"}).json()) == 2
        assert await crm.count(Inquiry) == 1

        # 5. Idempotency-Key makes retries safe.
        headers = {"Idempotency-Key": "retry-1"}
        first = client.post(
            "/oms/dar/sales", json=_old_body(dept_id, customer_id), headers=headers
        )
        again = client.post(
            "/oms/dar/sales", json=_old_body(dept_id, customer_id), headers=headers
        )
        assert first.status_code == 201 and again.status_code == 201
        assert first.json()["id"] == again.json()["id"]
        assert await crm.count(Activity) == 3

        # 6. Edits: lead type and customer are fixed; activity edits become CRM corrections.
        old_id = old_data["id"]
        locked = client.patch(f"/oms/dar/{old_id}", json={"sales_detail": {"lead_type": "new"}})
        assert locked.status_code == 422
        locked = client.patch(
            f"/oms/dar/{old_id}", json={"sales_detail": {"customer_id": str(uuid4())}}
        )
        assert locked.status_code == 422
        corrected = client.patch(
            f"/oms/dar/{old_id}", json={"sales_detail": {"response_code": "HOT"}}
        )
        assert corrected.status_code == 200, corrected.text
        new_activity = corrected.json()["sales_detail"]["crm_activity_id"]
        assert new_activity != old_data["sales_detail"]["crm_activity_id"]
        by_id = {str(a.id): a for a in await crm.activities()}
        assert by_id[new_activity].response_code == "HOT"
        assert by_id[old_data["sales_detail"]["crm_activity_id"]].superseded_by_id is not None
        bad_code = client.patch(
            f"/oms/dar/{old_id}", json={"sales_detail": {"response_code": "MEH"}}
        )
        assert bad_code.status_code == 422
        unchanged = client.get(f"/oms/dar/{old_id}").json()["sales_detail"]
        assert unchanged["response_code"] == "HOT"

        # 7. Deleting a follow-up DAR voids its CRM activity; the intake DAR is locked.
        assert client.delete(f"/oms/dar/{old_id}").status_code == 204
        assert by_id[new_activity].id in {a.id for a in await crm.activities() if a.is_voided}
        intake = client.delete(f"/oms/dar/{new_data['id']}")
        assert intake.status_code == 409
        assert intake.json()["detail"]["code"] == "intake_dar_locked"

        # 8. OMS no longer serves customers.
        assert client.get("/oms/dar/customers").status_code == 422

        dar_list = client.get("/oms/dar", params={"dar_type": "sales", "customer_id": customer_id})
        assert {row["id"] for row in dar_list.json()} >= {new_data["id"]}
    finally:
        app.dependency_overrides.clear()
        await crm.stop()
        await oms_engine.dispose()
        await acm_engine.dispose()


async def test_dar_task_skeleton_and_lock() -> None:
    _user_id, dept_id, oms_engine, acm_engine = await _setup_dar_test_env()
    try:
        client = TestClient(app)

        task_resp = client.post(
            "/oms/dar/tasks",
            json={
                "activity_date": "2026-12-08",
                "department_id": dept_id,
                "title": "Complete Q4 audit",
                "description": "Linked to future todo",
                "location": "HQ",
                "activity_time": "11:00:00",
                "task_id": "TODO-123",
                "activity_form": {"status": "in_progress", "hours": 2},
                "lock_in_recorder": False,
            },
        )
        assert task_resp.status_code == 201, task_resp.text
        task_data = task_resp.json()
        today_code = date.today().strftime("%d%m%y")
        assert task_data["dar_type"] == "task"
        assert task_data["custom_id"] == f"EMP01{today_code}001"
        assert task_data["task_detail"]["task_id"] == "TODO-123"
        assert task_data["task_detail"]["lock_in_recorder"] is False
        dar_id = task_data["id"]

        # Update and lock in recorder
        patch_resp = client.patch(
            f"/oms/dar/{dar_id}",
            json={"task_detail": {"lock_in_recorder": True}},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["task_detail"]["lock_in_recorder"] is True

        # Subsequent update should be rejected with 409 Conflict
        locked_resp = client.patch(
            f"/oms/dar/{dar_id}",
            json={"title": "Attempted edit"},
        )
        assert locked_resp.status_code == 409
    finally:
        app.dependency_overrides.clear()
        await oms_engine.dispose()
        await acm_engine.dispose()


async def test_cross_user_and_cross_department_authorization() -> None:
    from os_oms.model.category import Category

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

    marketing_uid = uuid4()
    software_uid = uuid4()

    async with oms_session_factory() as oms_db:
        marketing_dept = Department(name="Marketing")
        software_dept = Department(name="Software")
        oms_db.add_all([marketing_dept, software_dept])
        await oms_db.flush()

        sw_cat = Category(department_id=software_dept.id, name="Backend", description="API")
        oms_db.add(sw_cat)
        await oms_db.flush()

        mkt_emp = Employee(
            user_id=marketing_uid,
            employee_id="LAMKT01",
            first_name="Mkt",
            last_name="User",
            departments=[marketing_dept],
        )
        sw_emp = Employee(
            user_id=software_uid,
            employee_id="LASFT01",
            first_name="Sw",
            last_name="User",
            departments=[software_dept],
        )
        oms_db.add_all([mkt_emp, sw_emp])
        await oms_db.commit()
        mkt_dept_id = marketing_dept.id
        sw_dept_id = software_dept.id
        sw_cat_id = sw_cat.id

    async with acm_session_factory() as acm_db:
        service = Service(identifier="oms", name="OMS", permission_config_path="acm_permissions.py")
        acm_db.add(service)
        await acm_db.flush()

        role = Role(name="regular_employee", description="Regular Employee")
        acm_db.add(role)
        await acm_db.flush()

        for perm_name in (
            "oms.dar.create",
            "oms.dar.list",
            "oms.dar.read",
            "oms.dar.update",
            "oms.dar.delete",
            "oms.department.read",
            "oms.category.read",
            "oms.employee.read",
            "oms.employee.update",
            "oms.family_member.list",
        ):
            perm = Permission(name=perm_name, service_id=service.id)
            acm_db.add(perm)
            await acm_db.flush()
            acm_db.add(RolePermission(role_id=role.id, permission_id=perm.id))

        acm_db.add(UserRole(user_id=marketing_uid, role_id=role.id))
        acm_db.add(UserRole(user_id=software_uid, role_id=role.id))
        await acm_db.commit()

    current_uid = {"id": software_uid}

    async def override_oms_db():
        async with oms_session_factory() as session:
            yield session

    async def override_acm_db():
        async with acm_session_factory() as session:
            yield session

    app.dependency_overrides[get_oms_db] = override_oms_db
    app.dependency_overrides[get_acm_db] = override_acm_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=current_uid["id"])

    try:
        client = TestClient(app)

        # Software employee creates a DAR in Software department
        sw_dar = client.post(
            "/oms/dar/tasks",
            json={
                "activity_date": "2026-12-10",
                "department_id": sw_dept_id,
                "title": "Fix API",
                "description": "Done",
                "location": "Office",
                "activity_time": "10:00:00",
                "task_id": "T-1",
            },
        )
        assert sw_dar.status_code == 201, sw_dar.text
        sw_dar_id = sw_dar.json()["id"]

        # Switch to Marketing employee
        current_uid["id"] = marketing_uid

        # 1. Cannot submit DAR for Software department
        cross_dept = client.post(
            "/oms/dar/tasks",
            json={
                "activity_date": "2026-12-10",
                "department_id": sw_dept_id,
                "title": "Wrong dept",
                "description": "Nope",
                "location": "Office",
                "activity_time": "11:00:00",
                "task_id": "T-2",
            },
        )
        assert cross_dept.status_code == 403

        # 2. Cannot impersonate Software employee via reporty_id
        impersonate = client.post(
            "/oms/dar/tasks",
            json={
                "activity_date": "2026-12-10",
                "reporty_id": str(software_uid),
                "department_id": sw_dept_id,
                "title": "Impersonate",
                "description": "Nope",
                "location": "Office",
                "activity_time": "11:00:00",
                "task_id": "T-3",
            },
        )
        assert impersonate.status_code == 403

        # 3. Can create own DAR in Marketing, but cannot PATCH it to Software department
        own_dar = client.post(
            "/oms/dar/tasks",
            json={
                "activity_date": "2026-12-10",
                "department_id": mkt_dept_id,
                "title": "Marketing task",
                "description": "Valid",
                "location": "Office",
                "activity_time": "12:00:00",
                "task_id": "T-4",
            },
        )
        assert own_dar.status_code == 201, own_dar.text
        own_dar_id = own_dar.json()["id"]
        patched = client.patch(f"/oms/dar/{own_dar_id}", json={"department_id": sw_dept_id})
        assert patched.status_code == 200
        assert patched.json()["department_id"] == mkt_dept_id

        # 4. Cannot read, update, or delete Software employee's DAR
        assert client.get(f"/oms/dar/{sw_dar_id}").status_code == 403
        assert client.patch(f"/oms/dar/{sw_dar_id}", json={"title": "Hacked"}).status_code == 403
        assert client.delete(f"/oms/dar/{sw_dar_id}").status_code == 403

        # 5. Cannot read Software department or category
        assert client.get(f"/oms/departments/{mkt_dept_id}").status_code == 200
        assert client.get(f"/oms/departments/{sw_dept_id}").status_code == 404
        assert client.get(f"/oms/departments/{sw_dept_id}/categories/{sw_cat_id}").status_code == 404

        # 6. Can read own employee profile, but cannot read/update Software employee or family members
        assert client.get(f"/oms/employees/{marketing_uid}").status_code == 200
        assert client.get(f"/oms/employees/{software_uid}").status_code == 403
        assert client.patch(f"/oms/employees/{software_uid}", json={"location": "Hack"}).status_code == 403
        assert client.get(f"/oms/employees/{software_uid}/family-members").status_code == 403
    finally:
        app.dependency_overrides.clear()
        await oms_engine.dispose()
        await acm_engine.dispose()
