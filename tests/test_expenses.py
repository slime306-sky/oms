from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from os_acm.core.database import get_db as get_acm_db
from os_acm.model import Base as ACMBase
from os_acm.model import Permission, Role, RolePermission, Service, UserRole
from os_acm.services.access import get_current_user
from os_oms.core.config import settings
from os_oms.core.database import get_db as get_oms_db
from os_oms.main import app
from os_oms.model import (
    Base,
    Customer,
    DarEntry,
    DarSalesEntry,
    DarType,
    Department,
    Employee,
    SalesLeadType,
)


async def _setup_expense_env(tmp_path: Path):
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
    peer_approver_id = uuid4()
    manager_id = uuid4()

    async with oms_session_factory() as oms_db:
        sales_dept = Department(name="Sales")
        other_dept = Department(name="Software")
        emp = Employee(
            user_id=employee_id,
            employee_id="EMP01",
            first_name="Asha",
            last_name="Mehta",
            departments=[sales_dept],
        )
        peer = Employee(
            user_id=peer_approver_id,
            employee_id="EMP02",
            first_name="Karan",
            last_name="Shah",
            departments=[sales_dept],
        )
        mgr = Employee(
            user_id=manager_id,
            employee_id="MGR01",
            first_name="Rohan",
            last_name="Verma",
            departments=[sales_dept, other_dept],
        )
        customer = Customer(
            name="Acme Corp",
            contact_person="Ravi Patel",
            area="SG Highway",
            village_city="Ahmedabad",
        )
        oms_db.add_all([sales_dept, other_dept, emp, peer, mgr, customer])
        await oms_db.flush()

        dar = DarEntry(
            custom_id="EMP01101226001",
            sr_no=1,
            activity_date=date(2026, 12, 10),
            reporty_id=employee_id,
            department_id=sales_dept.id,
            dar_type=DarType.SALES,
            title="Client Demo",
            location="Ahmedabad Office",
        )
        oms_db.add(dar)
        await oms_db.flush()

        sales_detail = DarSalesEntry(
            dar_entry_id=dar.id,
            lead_type=SalesLeadType.NEW,
            customer_id=customer.id,
            activity="Product demo & pricing discussion",
        )
        oms_db.add(sales_detail)
        await oms_db.commit()

        sales_dept_id = sales_dept.id
        other_dept_id = other_dept.id
        dar_id = dar.id

    async with acm_session_factory() as acm_db:
        service = Service(
            identifier="oms",
            name="OMS",
            permission_config_path="acm_permissions.py",
        )
        acm_db.add(service)
        await acm_db.flush()

        emp_role = Role(name="sales_exec", description="Sales Exec", level=10)
        peer_role = Role(name="peer_lead", description="Peer Lead", level=10)
        mgr_role = Role(name="sales_manager", description="Sales Manager", level=50)
        acm_db.add_all([emp_role, peer_role, mgr_role])
        await acm_db.flush()

        perm_names = [
            "oms.expense.create",
            "oms.expense.list",
            "oms.expense.list.all",
            "oms.expense.read",
            "oms.expense.update",
            "oms.expense.delete",
            "oms.expense.approve",
        ]
        perms = {}
        for name in perm_names:
            p = Permission(service_id=service.id, name=name, description=name)
            acm_db.add(p)
            perms[name] = p
        await acm_db.flush()

        for p_name in [
            "oms.expense.create",
            "oms.expense.list",
            "oms.expense.read",
            "oms.expense.update",
            "oms.expense.delete",
        ]:
            acm_db.add(RolePermission(role_id=emp_role.id, permission_id=perms[p_name].id))

        for p_name in ["oms.expense.read", "oms.expense.approve"]:
            acm_db.add(RolePermission(role_id=peer_role.id, permission_id=perms[p_name].id))

        for p_name in perm_names:
            acm_db.add(RolePermission(role_id=mgr_role.id, permission_id=perms[p_name].id))

        acm_db.add_all(
            [
                UserRole(user_id=employee_id, role_id=emp_role.id),
                UserRole(user_id=peer_approver_id, role_id=peer_role.id),
                UserRole(user_id=manager_id, role_id=mgr_role.id),
            ]
        )
        await acm_db.commit()

    current_user = {"id": employee_id}
    old_storage_dir = settings.expense_attachment_storage_dir
    settings.expense_attachment_storage_dir = str(tmp_path / "expense_attachments")

    async def override_oms_db():
        async with oms_session_factory() as session:
            yield session

    async def override_acm_db():
        async with acm_session_factory() as session:
            yield session

    async def override_current_user():
        return SimpleNamespace(id=current_user["id"])

    app.dependency_overrides[get_oms_db] = override_oms_db
    app.dependency_overrides[get_acm_db] = override_acm_db
    app.dependency_overrides[get_current_user] = override_current_user

    return {
        "oms_engine": oms_engine,
        "acm_engine": acm_engine,
        "employee_id": employee_id,
        "peer_approver_id": peer_approver_id,
        "manager_id": manager_id,
        "sales_dept_id": sales_dept_id,
        "other_dept_id": other_dept_id,
        "dar_id": dar_id,
        "current_user": current_user,
        "old_storage_dir": old_storage_dir,
    }


async def _teardown_expense_env(env):
    app.dependency_overrides.clear()
    settings.expense_attachment_storage_dir = env["old_storage_dir"]
    await env["oms_engine"].dispose()
    await env["acm_engine"].dispose()


@pytest.mark.asyncio
async def test_expense_dar_autofill_totals_and_attachments(tmp_path: Path):
    env = await _setup_expense_env(tmp_path)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Create DAR-linked expense; call fields auto-fill from DAR + Customer
            res = await client.post(
                "/oms/expenses",
                json={
                    "dar_entry_id": str(env["dar_id"]),
                    "bill_number": "INV-1001",
                    "bill_notes": "Client visit travel",
                    "self_drive_kms": "45.5",
                    "self_drive_fare": "450",
                    "train_fare": "0",
                    "bus_fare": "100",
                    "auto_fare": "80",
                    "taxi_fare": "0",
                    "outside_stay": "1200",
                    "misc_expense": "70",
                    "da_amount": "300",
                    "advance_amount": "500",
                },
            )
            assert res.status_code == 201, res.text
            data = res.json()
            assert data["call_id"] == "EMP01101226001"
            assert data["expense_date"] == "2026-12-10"
            assert data["department_id"] == env["sales_dept_id"]
            assert data["location"] == "Ahmedabad Office"
            assert data["activity"] == "Product demo & pricing discussion"
            assert data["call_name"] == "Acme Corp"
            assert data["area"] == "SG Highway"
            assert data["city"] == "Ahmedabad"
            # total = 450 + 100 + 80 + 1200 + 70 = 1900
            assert float(data["total"]) == 1900.0
            # grand_total = 1900 + 300 = 2200
            assert float(data["grand_total"]) == 2200.0
            # net_payable = 2200 - 500 = 1700
            assert float(data["net_payable"]) == 1700.0
            assert data["status"] == "pending"
            expense_id = data["id"]

            # Cross-department expense blocked
            bad_dept = await client.post(
                "/oms/expenses",
                json={
                    "expense_date": "2026-12-10",
                    "department_id": env["other_dept_id"],
                },
            )
            assert bad_dept.status_code == 403

            # Upload PDF receipt attachment
            up = await client.post(
                f"/oms/expenses/{expense_id}/attachments",
                files=[("files", ("receipt.pdf", b"%PDF-1.4 fake pdf", "application/pdf"))],
            )
            assert up.status_code == 201, up.text
            attachments = up.json()
            assert len(attachments) == 1
            att_id = attachments[0]["id"]

            # Reject disallowed file type
            bad_up = await client.post(
                f"/oms/expenses/{expense_id}/attachments",
                files=[("files", ("script.sh", b"echo hi", "application/x-sh"))],
            )
            assert bad_up.status_code == 400

            # Download attachment
            dl = await client.get(f"/oms/expenses/{expense_id}/attachments/{att_id}")
            assert dl.status_code == 200
            assert dl.content == b"%PDF-1.4 fake pdf"

            # Delete attachment
            rm = await client.delete(f"/oms/expenses/{expense_id}/attachments/{att_id}")
            assert rm.status_code == 204
    finally:
        await _teardown_expense_env(env)


@pytest.mark.asyncio
async def test_expense_approval_hierarchy_flow(tmp_path: Path):
    env = await _setup_expense_env(tmp_path)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Employee creates standalone expense
            res = await client.post(
                "/oms/expenses",
                json={
                    "expense_date": "2026-12-10",
                    "department_id": env["sales_dept_id"],
                    "location": "Surat",
                    "taxi_fare": "600",
                    "da_amount": "200",
                },
            )
            assert res.status_code == 201
            expense_id = res.json()["id"]

            # Peer (same level=10, even with oms.expense.approve) cannot approve
            env["current_user"]["id"] = env["peer_approver_id"]
            peer_rev = await client.post(
                f"/oms/expenses/{expense_id}/review",
                json={"decision": "approved", "comment": "Looks good", "version": 1},
            )
            assert peer_rev.status_code == 403

            # Manager (level=50 > 10) approves
            env["current_user"]["id"] = env["manager_id"]
            mgr_rev = await client.post(
                f"/oms/expenses/{expense_id}/review",
                json={"decision": "approved", "comment": "Approved for payout", "version": 1},
            )
            assert mgr_rev.status_code == 200, mgr_rev.text
            reviewed = mgr_rev.json()
            assert reviewed["status"] == "approved"
            assert reviewed["reviewed_by"] == str(env["manager_id"])
            assert reviewed["review_comment"] == "Approved for payout"

            # Manager cannot self-approve their own expense
            own_res = await client.post(
                "/oms/expenses",
                json={"expense_date": "2026-12-10", "taxi_fare": "100"},
            )
            assert own_res.status_code == 201
            own_id = own_res.json()["id"]
            self_rev = await client.post(
                f"/oms/expenses/{own_id}/review",
                json={"decision": "approved", "version": 1},
            )
            assert self_rev.status_code == 403

            # Employee cannot edit or delete already-approved expense
            env["current_user"]["id"] = env["employee_id"]
            edit_res = await client.patch(
                f"/oms/expenses/{expense_id}",
                json={"taxi_fare": "999"},
            )
            assert edit_res.status_code == 409

            del_res = await client.delete(f"/oms/expenses/{expense_id}")
            assert del_res.status_code == 409
    finally:
        await _teardown_expense_env(env)
