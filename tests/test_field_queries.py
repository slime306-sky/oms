import asyncio
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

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


async def _setup_field_query_test_env():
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

    field_user_id = uuid4()
    sales_user_id = uuid4()
    ops_user_id = uuid4()
    admin_user_id = uuid4()

    async with oms_session_factory() as oms_db:
        field_dept = Department(name="Field")
        sales_dept = Department(name="Sales")
        ops_dept = Department(name="Operations")
        oms_db.add_all(
            [
                field_dept,
                sales_dept,
                ops_dept,
                Employee(
                    user_id=field_user_id,
                    employee_id="EMP-F1",
                    first_name="Field",
                    last_name="User",
                    departments=[field_dept],
                ),
                Employee(
                    user_id=sales_user_id,
                    employee_id="EMP-S1",
                    first_name="Sales",
                    last_name="User",
                    departments=[sales_dept],
                ),
                Employee(
                    user_id=ops_user_id,
                    employee_id="EMP-O1",
                    first_name="Ops",
                    last_name="User",
                    departments=[ops_dept],
                ),
                Employee(
                    user_id=admin_user_id,
                    employee_id="EMP-A1",
                    first_name="Admin",
                    last_name="User",
                    departments=[ops_dept],
                ),
            ]
        )
        await oms_db.commit()

    async with acm_session_factory() as acm_db:
        service = Service(identifier="oms", name="OMS", permission_config_path="acm_permissions.py")
        acm_db.add(service)
        await acm_db.flush()

        all_perms = [
            "oms.field_query.create",
            "oms.field_query.expense.create",
            "oms.field_query.list",
            "oms.field_query.list.all",
            "oms.field_query.read",
            "oms.field_query.update",
            "oms.field_query.manage.all",
            "oms.field_query.approve",
            "oms.lookup_option.manage",
        ]
        perm_map: dict[str, Permission] = {}
        for perm_name in all_perms:
            perm = Permission(name=perm_name, service_id=service.id)
            acm_db.add(perm)
            await acm_db.flush()
            perm_map[perm_name] = perm

        role_defs = {
            "field_employee": ["oms.field_query.create", "oms.field_query.list", "oms.field_query.read"],
            "sales_employee": [
                "oms.field_query.create",
                "oms.field_query.expense.create",
                "oms.field_query.list",
                "oms.field_query.read",
            ],
            "back_office_ops": [
                "oms.field_query.list",
                "oms.field_query.list.all",
                "oms.field_query.read",
                "oms.field_query.update",
                "oms.field_query.manage.all",
                "oms.field_query.approve",
            ],
            "field_admin": ["oms.lookup_option.manage", "oms.field_query.list.all"],
        }
        user_role_map = {
            "field_employee": field_user_id,
            "sales_employee": sales_user_id,
            "back_office_ops": ops_user_id,
            "field_admin": admin_user_id,
        }
        for role_name, perm_names in role_defs.items():
            role = Role(name=role_name, description=role_name)
            acm_db.add(role)
            await acm_db.flush()
            for perm_name in perm_names:
                acm_db.add(RolePermission(role_id=role.id, permission_id=perm_map[perm_name].id))
            acm_db.add(UserRole(user_id=user_role_map[role_name], role_id=role.id))

        await acm_db.commit()

    current_user = {"id": field_user_id}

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

    return (
        {
            "field": field_user_id,
            "sales": sales_user_id,
            "ops": ops_user_id,
            "admin": admin_user_id,
        },
        current_user,
        oms_engine,
        acm_engine,
    )


def test_field_query_forms_workflow_and_acceptance_criteria():
    users, current_user, oms_engine, acm_engine = asyncio.run(_setup_field_query_test_env())

    try:
        with TestClient(app) as client:
            # 1. Non-sales employee does not see expense in form-config and cannot submit expense
            current_user["id"] = users["field"]
            cfg_res = client.get("/oms/field-queries/form-config")
            assert cfg_res.status_code == 200
            assert "expense" not in cfg_res.json()["categories"]
            assert cfg_res.json()["modes"] == ["Public transport", "Company transport"]

            blocked_expense = client.post(
                "/oms/field-queries",
                json={
                    "category": "expense",
                    "details": {
                        "type": "Pending reimbursement",
                        "exact_reason": "Travel bill",
                    },
                },
            )
            assert blocked_expense.status_code == 403

            # 2. Category-specific field validation & missing mandatory fields
            bad_extra = client.post(
                "/oms/field-queries",
                json={
                    "category": "general",
                    "details": {"issue": "AC not working", "mode": "Public transport"},
                },
            )
            assert bad_extra.status_code == 422

            missing_mandatory = client.post(
                "/oms/field-queries",
                json={"category": "equipment", "details": {"equipment_name": "Scanner"}},
            )
            assert missing_mandatory.status_code == 422

            # 3. Valid submissions across Transportation, General, Equipment (note optional)
            t_res = client.post(
                "/oms/field-queries",
                json={
                    "category": "transportation",
                    "details": {"mode": "Public transport", "issue": "Bus delayed 2 hours"},
                },
            )
            assert t_res.status_code == 201
            t_data = t_res.json()
            assert t_data["query_number"].startswith("FQ-")
            assert t_data["status"] == "in_review"
            assert t_data["user_id"] == str(users["field"])
            assert len(t_data["history"]) == 1
            assert t_data["history"][0]["new_status"] == "in_review"

            e_res = client.post(
                "/oms/field-queries",
                json={
                    "category": "equipment",
                    "details": {
                        "equipment_name": "Handheld POS",
                        "issue_in_equipment": "Battery drains in 30 mins",
                    },
                },
            )
            assert e_res.status_code == 201
            assert e_res.json()["details"]["note"] is None

            # 4. Sales employee sees expense and can submit it
            current_user["id"] = users["sales"]
            sales_cfg = client.get("/oms/field-queries/form-config")
            assert sales_cfg.status_code == 200
            assert "expense" in sales_cfg.json()["categories"]

            exp_res = client.post(
                "/oms/field-queries",
                json={
                    "category": "expense",
                    "details": {
                        "type": "Advance for field work",
                        "exact_reason": "3-day rural client visit",
                    },
                },
            )
            assert exp_res.status_code == 201
            exp_id = exp_res.json()["id"]

            exp_reject_res = client.post(
                "/oms/field-queries",
                json={
                    "category": "expense",
                    "details": {
                        "type": "Daily allowance increase",
                        "exact_reason": "Hotel rate hike",
                    },
                },
            )
            assert exp_reject_res.status_code == 201
            exp_reject_id = exp_reject_res.json()["id"]

            # 5. Employees see only their own queries
            current_user["id"] = users["field"]
            my_list = client.get("/oms/field-queries")
            assert my_list.status_code == 200
            assert all(item["user_id"] == str(users["field"]) for item in my_list.json())
            assert len(my_list.json()) == 2

            forbidden_read = client.get(f"/oms/field-queries/{exp_id}")
            assert forbidden_read.status_code == 403

            # 6. Back office queue sees all queries and can filter
            current_user["id"] = users["ops"]
            today_str = date.today().isoformat()
            ops_all = client.get(f"/oms/field-queries?date_from={today_str}&date_to={today_str}")
            assert ops_all.status_code == 200
            assert len(ops_all.json()) == 4

            ops_expense = client.get("/oms/field-queries?category=expense&status=in_review")
            assert ops_expense.status_code == 200
            assert len(ops_expense.json()) == 2

            # 7. Expense cannot move to in_progress without back office approval
            bypass_attempt = client.patch(
                f"/oms/field-queries/{exp_id}",
                json={"status": "in_progress"},
            )
            assert bypass_attempt.status_code == 400

            # 8. Rejecting expense requires a reason
            reject_no_reason = client.post(
                f"/oms/field-queries/{exp_reject_id}/expense-decision",
                json={"decision": "reject"},
            )
            assert reject_no_reason.status_code == 422

            reject_ok = client.post(
                f"/oms/field-queries/{exp_reject_id}/expense-decision",
                json={"decision": "reject", "rejection_reason": "Exceeds policy cap"},
            )
            assert reject_ok.status_code == 200
            assert reject_ok.json()["status"] == "rejected"
            assert reject_ok.json()["rejection_reason"] == "Exceeds policy cap"

            # Rejected query cannot be reopened
            reopen_rejected = client.patch(
                f"/oms/field-queries/{exp_reject_id}",
                json={"status": "in_progress"},
            )
            assert reopen_rejected.status_code == 400

            # 9. Approving expense moves it to in_progress
            approve_ok = client.post(
                f"/oms/field-queries/{exp_id}/expense-decision",
                json={"decision": "approve", "comment": "Approved by finance ops"},
            )
            assert approve_ok.status_code == 200
            assert approve_ok.json()["status"] == "in_progress"
            assert approve_ok.json()["approved_by"] == str(users["ops"])

            # 10. Resolving requires resolution_note; backward transition blocked; resolved cannot reopen
            resolve_no_note = client.patch(
                f"/oms/field-queries/{exp_id}",
                json={"status": "resolved"},
            )
            assert resolve_no_note.status_code == 400

            backward = client.patch(
                f"/oms/field-queries/{exp_id}",
                json={"status": "in_review"},
            )
            assert backward.status_code == 400

            resolve_ok = client.patch(
                f"/oms/field-queries/{exp_id}",
                json={
                    "assigned_to": str(users["ops"]),
                    "status": "resolved",
                    "resolution_note": "Advance disbursed via payroll",
                },
            )
            assert resolve_ok.status_code == 200
            resolved_data = resolve_ok.json()
            assert resolved_data["status"] == "resolved"
            assert resolved_data["resolution_note"] == "Advance disbursed via payroll"
            assert resolved_data["resolved_at"] is not None
            assert len(resolved_data["history"]) == 3

            reopen_resolved = client.patch(
                f"/oms/field-queries/{exp_id}",
                json={"status": "in_progress"},
            )
            assert reopen_resolved.status_code == 400

            # 11. Admin manages lookup options
            current_user["id"] = users["admin"]
            opt_res = client.post(
                "/oms/field-queries/lookup-options",
                json={"group": "mode", "label": "Two-wheeler", "active": True},
            )
            assert opt_res.status_code == 201
            opt_id = opt_res.json()["id"]

            opt_disable = client.patch(
                f"/oms/field-queries/lookup-options/{opt_id}",
                json={"active": False},
            )
            assert opt_disable.status_code == 200
            assert opt_disable.json()["active"] is False

            current_user["id"] = users["field"]
            disabled_mode_submit = client.post(
                "/oms/field-queries",
                json={
                    "category": "transportation",
                    "details": {"mode": "Two-wheeler", "issue": "Fuel reimbursement"},
                },
            )
            assert disabled_mode_submit.status_code == 400
    finally:
        app.dependency_overrides.clear()
        asyncio.run(oms_engine.dispose())
        asyncio.run(acm_engine.dispose())
