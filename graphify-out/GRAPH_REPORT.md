# Graph Report - oms  (2026-12-18)

## Corpus Check
- 65 files · ~31,489 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 5 file(s) not represented in the graph (top: (none) 2, .example 1, .ini 1)

## Summary
- 712 nodes · 2287 edges · 26 communities (15 shown, 11 thin omitted)
- Extraction: 88% EXTRACTED · 12% INFERRED · 0% AMBIGUOUS · INFERRED: 280 edges (avg confidence: 0.94)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `a7a03563`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- services/work_records.py
- sqlalchemy
- routes/employees.py
- field_queries.py
- routes/dar.py
- routes/expenses.py
- routes/departments.py
- main.py
- test_list_departments_permission_scoping
- test_work_records.py
- services/attendance.py
- os-oms
- test_oms.py
- test_expenses.py
- test_attendance.py
- sqlalchemy_ext_asyncio
- test_dar.py
- config.py
- _setup_field_query_test_env
- uuid

## God Nodes (most connected - your core abstractions)
1. `Base` - 32 edges
2. `Employee` - 27 edges
3. `DarEntry` - 27 edges
4. `WorkRecord` - 25 edges
5. `TimestampMixin` - 20 edges
6. `UUIDPrimaryKeyMixin` - 19 edges
7. `Department` - 19 edges
8. `serialize_work_record()` - 18 edges
9. `FieldQuery` - 17 edges
10. `Expense` - 17 edges

## Surprising Connections (you probably didn't know these)
- `test_derive_attendance_status_all_codes()` --calls--> `derive_attendance_status()`  [EXTRACTED]
  tests/test_attendance.py → os_oms/services/attendance.py
- `test_employee_department_family_models_and_encryption()` --calls--> `FamilyMember`  [EXTRACTED]
  tests/test_oms.py → os_oms/model/family_member.py
- `test_punch_in_out_gps_replay_protection_and_admin_override()` --calls--> `create_face_enrollment_token()`  [EXTRACTED]
  tests/test_attendance.py → os_oms/services/attendance.py
- `test_cross_user_and_cross_department_authorization()` --calls--> `Category`  [EXTRACTED]
  tests/test_dar.py → os_oms/model/category.py
- `_setup_expense_env()` --calls--> `DarEntry`  [EXTRACTED]
  tests/test_expenses.py → os_oms/model/dar.py

## Import Cycles
- None detected.

## Communities (26 total, 11 thin omitted)

### Community 0 - "services/work_records.py"
Cohesion: 0.07
Nodes (57): WorkMode, WorkRecord, WorkRecordStatus, WorkVerificationStatus, clock_in(), clock_out(), download_proof(), get_active_session() (+49 more)

### Community 1 - "sqlalchemy"
Cohesion: 0.06
Nodes (28): upgrade(), downgrade(), upgrade(), downgrade(), upgrade(), upgrade(), downgrade(), upgrade() (+20 more)

### Community 2 - "routes/employees.py"
Cohesion: 0.07
Nodes (29): Employee, FamilyMember, create_employee(), create_family_member(), delete_employee(), delete_family_member(), _ensure_employee_access(), get_my_employee_profile() (+21 more)

### Community 3 - "field_queries.py"
Cohesion: 0.08
Nodes (36): FieldQuery, FieldQueryCategory, FieldQueryHistory, FieldQueryStatus, LookupOption, LookupOptionGroup, create_lookup_option(), expense_decision() (+28 more)

### Community 4 - "routes/dar.py"
Cohesion: 0.10
Nodes (36): Customer, DarEntry, DarType, SalesLeadType, create_customer(), create_dar_sales(), create_dar_task(), delete_customer() (+28 more)

### Community 5 - "routes/expenses.py"
Cohesion: 0.09
Nodes (30): Expense, ExpenseStatus, create_expense_route(), delete_expense_attachment_route(), delete_expense_route(), download_expense_attachment_route(), get_expense_route(), list_expenses_route() (+22 more)

### Community 6 - "routes/departments.py"
Cohesion: 0.12
Nodes (19): Category, Department, create_department(), create_department_category(), delete_department(), delete_department_category(), _ensure_department_access(), list_department_categories() (+11 more)

### Community 7 - "main.py"
Cohesion: 0.21
Nodes (3): create_app(), _lifespan(), _work_reminder_loop()

### Community 8 - "test_list_departments_permission_scoping"
Cohesion: 0.16
Nodes (6): test_create_employee_with_auth_and_acm(), override_acm_db(), override_oms_db(), test_list_departments_permission_scoping(), test_list_employees_and_categories_permission_scoping(), test_soft_delete_and_patch_sync_with_auth()

### Community 9 - "test_work_records.py"
Cohesion: 0.19
Nodes (6): _setup_work_recorder_env(), test_activity_verification_links_and_expiry_tracking(), test_clock_in_out_multiple_sessions_same_day_and_duration(), test_global_reminder_settings_and_hourly_scheduler(), test_patch_get_verify_and_permissions_declared(), test_proof_uploads_server_storage_metadata_and_rbac()

### Community 10 - "services/attendance.py"
Cohesion: 0.07
Nodes (47): AttendanceRecord, AttendanceStatus, AttendanceVerificationMethod, admin_override_route(), create_holiday_route(), delete_holiday_route(), get_attendance_settings_route(), get_today_attendance_route() (+39 more)

### Community 19 - "test_expenses.py"
Cohesion: 0.35
Nodes (4): _setup_expense_env(), _teardown_expense_env(), test_expense_approval_hierarchy_flow(), test_expense_dar_autofill_totals_and_attachments()

### Community 20 - "test_attendance.py"
Cohesion: 0.25
Nodes (4): _make_face_verification_token(), _setup_attendance_env(), test_derive_attendance_status_all_codes(), test_punch_in_out_gps_replay_protection_and_admin_override()

### Community 21 - "sqlalchemy_ext_asyncio"
Cohesion: 0.27
Nodes (3): do_run_migrations(), run_async_migrations(), run_migrations_online()

### Community 22 - "test_dar.py"
Cohesion: 0.29
Nodes (6): _setup_dar_test_env(), override_acm_db(), override_oms_db(), test_cross_user_and_cross_department_authorization(), test_dar_sales_new_and_old_and_customers(), test_dar_task_skeleton_and_lock()

## Knowledge Gaps
- **1 isolated node(s):** `os-oms`
  These have ≤1 connection - possible missing edges. (Counts symbols only; 193 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **11 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Employee` connect `routes/employees.py` to `services/work_records.py`, `sqlalchemy`, `field_queries.py`, `routes/dar.py`, `routes/expenses.py`, `services/attendance.py`?**
  _High betweenness centrality (0.051) - this node is a cross-community bridge._
- **Are the 16 inferred relationships involving `Employee` (e.g. with `EncryptedString` and `create_family_member()`) actually correct?**
  _`Employee` has 16 INFERRED edges - model-reasoned connections that need verification._
- **What connects `os-oms` to the rest of the system?**
  _1 weakly-connected nodes found - possible missing edges._
- **Should `services/work_records.py` be split into smaller, more focused modules?**
  _Cohesion score 0.07090909090909091 - nodes in this community are weakly interconnected._
- **Why does `DarEntry` connect `routes/dar.py` to `services/work_records.py`, `sqlalchemy`, `routes/expenses.py`, `test_work_records.py`, `test_expenses.py`?**
  _High betweenness centrality (0.031) - this node is a cross-community bridge._
- **Are the 12 inferred relationships involving `DarEntry` (e.g. with `create_dar_sales()` and `create_dar_task()`) actually correct?**
  _`DarEntry` has 12 INFERRED edges - model-reasoned connections that need verification._
- **Should `sqlalchemy` be split into smaller, more focused modules?**
  _Cohesion score 0.06134371957156767 - nodes in this community are weakly interconnected._