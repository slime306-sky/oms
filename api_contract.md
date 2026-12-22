# OMS API Contract

Order Management System (`os-oms`) HTTP API contract.

## Overview

- **Base URL (local)**: `http://127.0.0.1:8002`
- **API Prefix**: `/oms`
- **Authentication**: Bearer JWT issued by `os-auth` (`Authorization: Bearer <access_token>`).
- **Authorization**: RBAC permissions enforced via `os-acm` (`require_permission`).
- **Common Error Responses**:
  - `401 Unauthorized`: Missing, invalid, expired, inactive, or unverified Auth token/identity.
  - `403 Forbidden`: Authenticated user lacks the required ACM permission.
  - `404 Not Found`: Target resource (`employee`, `department`, `category`, `family_member`) does not exist. Departments and categories outside the user's scope give the same reply.
  - `409 Conflict`: Unique constraint violation (duplicate `employee_id`, `department.name`, or `(department_id, category.name)`).
  - `413 Content Too Large`: JSON body over 1 MB, or an upload over its size limit.
  - `422 Unprocessable Entity`: Request validation error.

### Viewing and changing other people's records

`*.list` and `*.list.all` permissions only allow viewing. Creating, changing, or deleting a record that belongs to someone else needs the action's own permission **and** the matching one below:

| Records | Permission |
| --- | --- |
| Employees and family members | `oms.employee.manage.all` |
| Departments the user does not belong to | `oms.department.manage.all` |
| Categories of those departments | `oms.category.manage.all` |
| DAR entries | `oms.dar.manage.all` |
| Work records | `oms.work_record.manage.all` |
| Expenses | `oms.expense.manage.all` |
| Field queries | `oms.field_query.manage.all` |

### Employees

- `POST /oms/employees`: the caller must be allowed to grant `role_id` in ACM (its permissions and level may not exceed their own). Otherwise `403`, and no account is created. With `is_active: false` the login is created disabled and no face enrollment link is sent.
- `PATCH /oms/employees/{user_id}`: without `oms.employee.manage.all`, users can change only their own `contact_no`, `alt_contact_no`, `current_address`, `permanent_address`, `qualifications`, and `skills`.
- Changing `is_active`, and `DELETE /oms/employees/{user_id}`, also need `oms.employee.delete` and enough seniority over the target account. Nobody can change their own status.

### Expenses

- `ExpenseResponse` includes `version`, `created_by`, and `updated_by`. Every edit and every added or removed attachment raises `version`.
- `POST /oms/expenses/{expense_id}/review` **requires** `version`, the version the reviewer saw: `{"decision": "approved", "version": 3, "comment": "OK"}`. If the expense has changed since, the reply is `409`; load it again and review it again.
- A reviewer cannot be the employee who is paid, the person who entered the claim, or its last editor, and needs a higher role level than the first two.
- Amounts are limited to 10,000,000 with two decimals, and kilometres to 100,000.

### Field queries

- The submitter can only comment. The assignee and users with `oms.field_query.manage.all` can change the status; only the latter can assign.
- `POST /oms/field-queries/{query_id}/expense-decision` cannot be used on one's own request or on one from someone with a higher role level.
- `GET /oms/field-queries` accepts `limit` (default and maximum 200) and `offset`.

### DAR entries

- A task DAR with `lock_in_recorder: true` can be neither changed nor deleted (`409`).
- **CRM owns customers and inquiries.** OMS has no customer records and no `/oms/dar/customers` routes; clients search customers with `GET /crm/customers` and read lookup codes from `GET /crm/masters/{group}`.
- `POST /oms/dar/sales` records the DAR in CRM before saving it:
  - `lead_type: "new"` needs `customer` (name required; contact_person, phone, email, area, city, state, country, site_address, customer_type, remark), `source_code` and `application_type_code`. CRM creates the customer and an inquiry in stage `UCC`.
  - `lead_type: "old"` needs `customer_id` (a CRM customer). The activity goes to that customer's latest open inquiry, which must be owned by the reporting employee (or they need `crm.inquiry.manage.all`).
  - Activity fields are CRM codes: `channel` (CALL, WHATSAPP_MSG, EMAIL, VISIT, MEETING), `execution_status` (PLANNED, COMPLETED), `activity_code`, `response_code` (required), and optional `type_code`, `location_code`, `category_code`, `followup_action_code`, `remark`, `followup_due_at`. Only completed calls with a response and a remark count toward CRM's seven-call rule.
  - If CRM refuses, nothing is saved and the reply carries CRM's status (`403`, `404`, `409`, `422`) with `detail: {code, message, field_errors?}` — for example `validation`, `no_open_inquiry`, `not_inquiry_owner`.
  - The response's `sales_detail` holds `customer_id`, `crm_inquiry_id`, `crm_inquiry_no` and `crm_activity_id`.
  - Send an `Idempotency-Key` header (max 100 characters) to make retries safe: the same key from the same employee returns the same DAR.
- `PATCH /oms/dar/{id}` with `sales_detail` may change only the activity fields; `lead_type`, `customer_id` and customer details are fixed (`422`). Each change is recorded in CRM as a correction that supersedes the previous activity.
- Deleting a sales DAR voids its CRM activity. The DAR that created an inquiry cannot be deleted (`409`, `intake_dar_locked`).

### Files

- The server decides the file type from the contents. Expense receipts accept images (JPEG, PNG, GIF, WebP, HEIC) and PDF; work proofs also accept Word, Excel, PowerPoint, `.txt`, and `.csv`. Anything else is refused with `400`.
- One request can hold up to 10 files and 50 MB in total, and one record up to 50 files. If one file is refused, none are saved.
- Files are always sent as downloads, not displayed in the browser.

---

## Route Summary

| Method | Path | Required Permission | Success Status | Description |
|---|---|---|---|---|
| `GET` | `/oms/health` | None | `200` | Service health check |
| `POST` | `/oms/employees` | `oms.employee.create` | `201` | Create Auth user + OMS employee (+ optional ACM role) |
| `GET` | `/oms/employees` | `oms.employee.list` | `200` | List all employees |
| `GET` | `/oms/employees/me` | Authenticated user | `200` | Get current user's Auth identity & OMS employee profile |
| `GET` | `/oms/employees/{user_id}` | `oms.employee.read` | `200` | Read employee detail (with departments & family members) |
| `PATCH` | `/oms/employees/{user_id}` | `oms.employee.update` | `200` | Update employee fields & department memberships |
| `DELETE` | `/oms/employees/{user_id}` | `oms.employee.delete` | `204` | Delete OMS employee record |
| `POST` | `/oms/employees/{user_id}/family-members` | `oms.family_member.create` | `201` | Add a family member to an employee |
| `GET` | `/oms/employees/{user_id}/family-members` | `oms.family_member.list` | `200` | List family members of an employee |
| `PATCH` | `/oms/employees/{user_id}/family-members/{member_id}` | `oms.family_member.update` | `200` | Update an employee's family member |
| `DELETE` | `/oms/employees/{user_id}/family-members/{member_id}` | `oms.family_member.delete` | `204` | Delete an employee's family member |
| `POST` | `/oms/departments` | `oms.department.create` | `201` | Create a department (with optional categories) |
| `GET` | `/oms/departments` | `oms.department.list` **or** `oms.department.list.all` | `200` | List own departments (`list`) or all departments (`list.all`) |
| `GET` | `/oms/departments/{department_id}` | `oms.department.read` | `200` | Read a department and its categories |
| `PATCH` | `/oms/departments/{department_id}` | `oms.department.update` | `200` | Update a department |
| `DELETE` | `/oms/departments/{department_id}` | `oms.department.delete` | `204` | Delete a department (cascades categories) |
| `POST` | `/oms/departments/{department_id}/categories` | `oms.category.create` | `201` | Create a category in a department |
| `GET` | `/oms/departments/{department_id}/categories` | `oms.category.list` **or** `oms.category.list.all` | `200` | List categories in own department (`list`) or any department (`list.all`) |
| `GET` | `/oms/departments/{department_id}/categories/{category_id}` | `oms.category.read` | `200` | Read a category in a department |
| `PATCH` | `/oms/departments/{department_id}/categories/{category_id}` | `oms.category.update` | `200` | Update a category in a department |
| `DELETE` | `/oms/departments/{department_id}/categories/{category_id}` | `oms.category.delete` | `204` | Delete a category in a department |
| `POST` | `/oms/work-records/clock-in` | `oms.work_record.create` | `201` | Clock in to start a work recorder session |
| `GET` | `/oms/work-records/active` | `oms.work_record.list` **or** `oms.work_record.list.all` | `200` | Get current active work session (or `null`) |
| `GET` | `/oms/work-records` | `oms.work_record.list` **or** `oms.work_record.list.all` | `200` | List work records with filters, `limit` (default and maximum 200), and `offset` |
| `GET` | `/oms/work-records/{record_id}` | `oms.work_record.read` | `200` | Read a single work record with activity checks and proof metadata |
| `PATCH` | `/oms/work-records/{record_id}` | `oms.work_record.update` | `200` | Update title, notes, or linked DAR entry |
| `POST` | `/oms/work-records/{record_id}/clock-out` | `oms.work_record.update` | `200` | Clock out and persist hours & minutes worked |
| `POST` | `/oms/work-records/{record_id}/verification-link` | `oms.work_record.verify.send` | `201` | Generate (and optionally email via Kathayati) an active-working check link |
| `GET` | `/oms/work-records/verify/{token}` | None (token-verified) | `200` | Show what the verification link is for; records nothing |
| `POST` | `/oms/work-records/verify/{token}` | None (token-verified) | `200` | Confirm active working with an optional note |
| `POST` | `/oms/work-records/{record_id}/proofs` | `oms.work_record.update` | `201` | Upload one or more proof files/photos to server storage |
| `GET` | `/oms/work-records/{record_id}/proofs/{proof_id}` | `oms.work_record.read` | `200` | Download/view an uploaded proof file |
| `DELETE` | `/oms/work-records/{record_id}/proofs/{proof_id}` | `oms.work_record.update` | `200` | Delete an uploaded proof file from server storage and metadata |
| `DELETE` | `/oms/work-records/{record_id}` | `oms.work_record.delete` | `204` | Delete a work record and its uploaded proof files |

---

## Health

### `GET /oms/health`

- **Auth**: None
- **Response (`200 OK`)**:

```json
{
  "status": "ok",
  "module": "oms"
}
```

---

## Employees

### `POST /oms/employees`

Creates an Auth account in `os-auth`, creates the OMS `Employee` record keyed by Auth's `user_id` UUID, optionally links `department_ids` and `family_members`, and optionally assigns an ACM role (`role_id`). Compensates by deleting the Auth user (and OMS employee) if a downstream step fails.

- **Permission**: `oms.employee.create`
- **Request Payload (`EmployeeCreateRequest`)**:

```json
{
  "email": "ada@example.com",
  "username": "Ada Lovelace",
  "password": "strong-password-123",
  "send_verification_otp": false,
  "role_id": "af36082b-c042-40f4-9f04-2f021932819a",
  "employee_id": "EMP-001",
  "interview_date": "2026-12-01T10:00:00",
  "first_name": "Ada",
  "middle_name": null,
  "last_name": "Lovelace",
  "gender": "female",
  "contact_no": "9876543210",
  "alt_contact_no": null,
  "date_of_birth": "1995-05-10",
  "pan": "ABCDE1234F",
  "aadhar": "123456789012",
  "current_address": "123 Street, City",
  "permanent_address": "123 Street, City",
  "bank_name": "Example Bank",
  "bank_account_no": "000111222333",
  "bank_ifsc": "EXAM0001234",
  "qualifications": ["B.Tech"],
  "passout_year": 2017,
  "experience_years": "5.50",
  "last_salary": "1200000.00",
  "skills": ["Python", "FastAPI"],
  "designation": "Senior Engineer",
  "location": "Remote",
  "date_of_joining": "2026-12-07",
  "date_of_leaving": null,
  "is_active": true,
  "is_tms_user": false,
  "department_ids": [1],
  "family_members": [
    {
      "member_name": "Byron",
      "relation": "Father",
      "date_of_birth": "1965-01-22",
      "age": 61,
      "occupation": "Retired"
    }
  ]
}
```

- **Required fields**: `email` (valid email), `password` (8–128 chars), `first_name` (1–255 chars), `last_name` (1–255 chars).
- **`gender` enum**: `"male"` | `"female"` | `"other"` | `null`.
- **`username`**: optional; defaults to `"{first_name} {last_name}"`.
- **Encrypted at rest**: `pan`, `aadhar`, `bank_name`, `bank_account_no`, `bank_ifsc`.
- **Response (`201 Created` — `EmployeeCreateResponse`)**:

```json
{
  "user_id": "a91afeb0-5d33-4a3d-9161-0209592de0b1",
  "email": "ada@example.com",
  "username": "Ada Lovelace",
  "employee_id": "EMP-001",
  "first_name": "Ada",
  "middle_name": null,
  "last_name": "Lovelace",
  "gender": "female",
  "designation": "Senior Engineer",
  "location": "Remote",
  "is_active": true,
  "is_tms_user": false,
  "role_id": "af36082b-c042-40f4-9f04-2f021932819a",
  "department_ids": [1]
}
```

- **Errors**: `400` (Auth error / invalid ACM `role_id`), `404` (unknown `department_ids`), `409` (duplicate `employee_id`), `503` (OTP email delivery failure when `send_verification_otp=true`).

---

### `GET /oms/employees`

- **Permission**: `oms.employee.list`
- **Response (`200 OK`)**:

```json
{
  "requested_by": "a91afeb0-5d33-4a3d-9161-0209592de0b1",
  "employees": [
    {
      "user_id": "a91afeb0-5d33-4a3d-9161-0209592de0b1",
      "employee_id": "EMP-001",
      "first_name": "Ada",
      "last_name": "Lovelace",
      "designation": "Senior Engineer",
      "is_active": true
    }
  ]
}
```

---

### `GET /oms/employees/me`

- **Auth**: Verified Auth bearer token (no specific ACM permission required).
- **Response (`200 OK`)**:

```json
{
  "user_id": "a91afeb0-5d33-4a3d-9161-0209592de0b1",
  "username": "admin",
  "email": "divyanjaykar@gmail.com",
  "employee": {
    "employee_id": "EMP-001",
    "first_name": "Ada",
    "last_name": "Lovelace",
    "designation": "Senior Engineer",
    "is_active": true
  }
}
```

*(If the Auth user has no OMS employee record, `"employee"` is `null`.)*

---

### `GET /oms/employees/{user_id}`

- **Permission**: `oms.employee.read`
- **Path Parameter**: `user_id` (`UUID`)
- **Response (`200 OK` — `EmployeeDetailResponse`)**:

```json
{
  "user_id": "a91afeb0-5d33-4a3d-9161-0209592de0b1",
  "employee_id": "EMP-001",
  "interview_date": "2026-12-01T10:00:00",
  "first_name": "Ada",
  "middle_name": null,
  "last_name": "Lovelace",
  "gender": "female",
  "contact_no": "9876543210",
  "alt_contact_no": null,
  "date_of_birth": "1995-05-10",
  "current_address": "123 Street, City",
  "permanent_address": "123 Street, City",
  "qualifications": ["B.Tech"],
  "passout_year": 2017,
  "experience_years": "5.50",
  "last_salary": "1200000.00",
  "skills": ["Python", "FastAPI"],
  "designation": "Senior Engineer",
  "location": "Remote",
  "date_of_joining": "2026-12-07",
  "date_of_leaving": null,
  "is_active": true,
  "is_tms_user": false,
  "department_ids": [1],
  "family_members": [
    {
      "id": 1,
      "employee_user_id": "a91afeb0-5d33-4a3d-9161-0209592de0b1",
      "member_name": "Byron",
      "relation": "Father",
      "date_of_birth": "1965-01-22",
      "age": 61,
      "occupation": "Retired"
    }
  ]
}
```

---

### `PATCH /oms/employees/{user_id}`

- **Permission**: `oms.employee.update`
- **Path Parameter**: `user_id` (`UUID`)
- **Request Payload (`EmployeeUpdateRequest`)**: All fields optional (partial update). Passing `department_ids` replaces the employee's department list.

```json
{
  "designation": "Staff Engineer",
  "location": "Hybrid",
  "is_active": true,
  "department_ids": [1, 2]
}
```

- **Response (`200 OK`)**: `EmployeeDetailResponse` (same schema as `GET /oms/employees/{user_id}`).
- **Errors**: `404` (employee or any `department_ids` not found), `409` (duplicate `employee_id`).

---

### `DELETE /oms/employees/{user_id}`

Deletes the OMS employee record (cascades `family_members` and `employee_departments` rows). Does not delete the Auth user.

- **Permission**: `oms.employee.delete`
- **Path Parameter**: `user_id` (`UUID`)
- **Response**: `204 No Content`

---

## Family Members

### `POST /oms/employees/{user_id}/family-members`

- **Permission**: `oms.family_member.create`
- **Path Parameter**: `user_id` (`UUID`)
- **Request Payload (`FamilyMemberCreate`)**:

```json
{
  "member_name": "Byron",
  "relation": "Father",
  "date_of_birth": "1965-01-22",
  "age": 61,
  "occupation": "Retired"
}
```

- **Response (`201 Created` — `FamilyMemberResponse`)**:

```json
{
  "id": 1,
  "employee_user_id": "a91afeb0-5d33-4a3d-9161-0209592de0b1",
  "member_name": "Byron",
  "relation": "Father",
  "date_of_birth": "1965-01-22",
  "age": 61,
  "occupation": "Retired"
}
```

---

### `GET /oms/employees/{user_id}/family-members`

- **Permission**: `oms.family_member.list`
- **Path Parameter**: `user_id` (`UUID`)
- **Response (`200 OK`)**: `list[FamilyMemberResponse]`

---

### `PATCH /oms/employees/{user_id}/family-members/{member_id}`

- **Permission**: `oms.family_member.update`
- **Path Parameters**: `user_id` (`UUID`), `member_id` (`int`)
- **Request Payload (`FamilyMemberUpdate`)**: Any subset of `member_name`, `relation`, `date_of_birth`, `age`, `occupation`.
- **Response (`200 OK`)**: `FamilyMemberResponse`

---

### `DELETE /oms/employees/{user_id}/family-members/{member_id}`

- **Permission**: `oms.family_member.delete`
- **Path Parameters**: `user_id` (`UUID`), `member_id` (`int`)
- **Response**: `204 No Content`

---

## Departments

### `POST /oms/departments`

- **Permission**: `oms.department.create`
- **Request Payload (`DepartmentCreate`)**:

```json
{
  "name": "Engineering",
  "categories": [
    {
      "name": "Backend",
      "description": "APIs and services"
    },
    {
      "name": "Frontend",
      "description": "Web applications"
    }
  ]
}
```

- **Response (`201 Created` — `DepartmentResponse`)**:

```json
{
  "id": 1,
  "name": "Engineering",
  "categories": [
    {
      "id": 1,
      "department_id": 1,
      "name": "Backend",
      "description": "APIs and services"
    },
    {
      "id": 2,
      "department_id": 1,
      "name": "Frontend",
      "description": "Web applications"
    }
  ]
}
```

- **Errors**: `409` (duplicate department name or duplicate category name within the department).

---

### `GET /oms/departments`

- **Permission**: `oms.department.list` **or** `oms.department.list.all` (`ANY`)
  - With `oms.department.list.all`: returns **all** departments.
  - With only `oms.department.list`: returns **only** departments linked to the authenticated user in `employee_departments`.
- **Response (`200 OK`)**:

```json
{
  "requested_by": "a91afeb0-5d33-4a3d-9161-0209592de0b1",
  "departments": [
    {
      "id": 1,
      "name": "Engineering",
      "categories": [
        {
          "id": 1,
          "department_id": 1,
          "name": "Backend",
          "description": "APIs and services"
        }
      ]
    }
  ]
}
```

---

### `GET /oms/departments/{department_id}`

- **Permission**: `oms.department.read`
- **Path Parameter**: `department_id` (`int`)
- **Response (`200 OK`)**: `DepartmentResponse`

---

### `PATCH /oms/departments/{department_id}`

- **Permission**: `oms.department.update`
- **Path Parameter**: `department_id` (`int`)
- **Request Payload (`DepartmentUpdate`)**:

```json
{
  "name": "Platform Engineering"
}
```

- **Response (`200 OK`)**: `DepartmentResponse`
- **Errors**: `404` (department not found), `409` (duplicate department name).

---

### `DELETE /oms/departments/{department_id}`

Deletes the department and cascades its `categories` and `employee_departments` rows.

- **Permission**: `oms.department.delete`
- **Path Parameter**: `department_id` (`int`)
- **Response**: `204 No Content`

---

## Categories

### `POST /oms/departments/{department_id}/categories`

- **Permission**: `oms.category.create`
- **Path Parameter**: `department_id` (`int`)
- **Request Payload (`CategoryCreate`)**:

```json
{
  "name": "DevOps",
  "description": "CI/CD and infrastructure"
}
```

- **Response (`201 Created` — `CategoryResponse`)**:

```json
{
  "id": 3,
  "department_id": 1,
  "name": "DevOps",
  "description": "CI/CD and infrastructure"
}
```

- **Errors**: `404` (department not found), `409` (category name already exists in this department).

---

### `GET /oms/departments/{department_id}/categories`

- **Permission**: `oms.category.list` **or** `oms.category.list.all` (`ANY`)
  - With `oms.category.list.all`: returns categories for any department.
  - With only `oms.category.list`: requires the authenticated user to belong to `department_id` in `employee_departments` (otherwise returns `404 Not Found`).
- **Path Parameter**: `department_id` (`int`)
- **Response (`200 OK`)**: `list[CategoryResponse]`

---

### `GET /oms/departments/{department_id}/categories/{category_id}`

- **Permission**: `oms.category.read`
- **Path Parameters**: `department_id` (`int`), `category_id` (`int`)
- **Response (`200 OK`)**: `CategoryResponse`

---

### `PATCH /oms/departments/{department_id}/categories/{category_id}`

- **Permission**: `oms.category.update`
- **Path Parameters**: `department_id` (`int`), `category_id` (`int`)
- **Request Payload (`CategoryUpdate`)**:

```json
{
  "name": "Platform Ops",
  "description": "Cloud and CI/CD"
}
```

- **Response (`200 OK`)**: `CategoryResponse`
- **Errors**: `404` (category not found in department), `409` (duplicate category name in department).

---

### `DELETE /oms/departments/{department_id}/categories/{category_id}`

- **Permission**: `oms.category.delete`
- **Path Parameters**: `department_id` (`int`), `category_id` (`int`)
- **Response**: `204 No Content`

---

## Work Recorder (Single Table: `work_records`)

All work session data—clock-in/out timestamps, hours & minutes worked, active-working verification ping history, and server-stored proof file metadata—is stored in the single `work_records` table. Multiple sessions per employee per day are supported (`session_no` increments per `work_date`), while overlapping active sessions are rejected with `409 Conflict`.

### `POST /oms/work-records/clock-in`

- **Permission**: `oms.work_record.create` (passing another employee's `employee_id` also requires `oms.work_record.manage.all`)
- **Request Payload (`WorkClockInRequest`, all fields optional)**:

```json
{
  "title": "Site installation & inspection",
  "notes": "Starting morning shift",
  "dar_entry_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6"
}
```

- **Times**: the server's clock is used, and a `clock_in_at` sent for one's own record is ignored. When entering a record for another employee, a manager may send `clock_in_at` (not in the future) together with `correction_reason`. The reason is kept in `time_correction_reason`.
- **Response (`201 Created`)**: `WorkRecordResponse`
- **Errors**: `403` (including an inactive employee or another employee's DAR entry), `404` (employee or DAR entry not found), `409` (employee already has an active session), `422` (correction without a reason or in the future).

### `POST /oms/work-records/{record_id}/clock-out`

- **Permission**: `oms.work_record.update` (own record, or any record with `oms.work_record.manage.all`)
- **Times**: as for clock-in, using `clock_out_at` and `correction_reason`.
- A completed record is frozen: its details and proofs can no longer be changed (`409`), and only another user with `oms.work_record.manage.all` can delete it.
- **Request Payload (`WorkClockOutRequest`, optional)**:

```json
{
  "notes": "Completed morning shift tasks"
}
```

- **Response (`200 OK`)**: `WorkRecordResponse` with persisted `duration_hours`, `duration_minutes`, and `total_minutes`.
- **Errors**: `400` (`clock_out_at` before `clock_in_at`), `403`, `404`, `409` (already clocked out).

### `POST /oms/work-records/{record_id}/verification-link`

- **Permission**: `oms.work_record.verify.send`
- **Request Payload (`WorkVerificationLinkRequest`, optional)**:

```json
{
  "expires_in_minutes": 15,
  "recipient_email": "ada@example.com",
  "send_email": true,
  "note": "Mid-day active check"
}
```

- **Response (`201 Created`)**: `WorkVerificationLinkResponse` containing `check_id`, `token`, `verification_url`, `sent_at`, `expires_at`, `email_sent`, `recipient_email`, and `email_error`.
- `recipient_email`, when given, must be the login email of an active employee. Without it the link goes to the record's own employee.
- **Errors**: `400` (recipient is not an active employee), `403` (requesting a link for one's own work), `404` (record not found), `409` (record already completed, or the employee is inactive).

### `GET` / `POST /oms/work-records/verify/{token}`

- **Auth**: Public single-use expiring token link
- **`GET`** records nothing, because email scanners open links automatically. It returns `WorkVerificationPreviewResponse` (`confirmation_required: true`), or a page with a confirmation button when the client accepts `text/html`.
- **`POST`** confirms that the employee is working.
- **Optional `POST` Payload (`WorkVerificationConfirmRequest`)**: `{"note": "At desk working on task"}`
- **`POST` response (`200 OK`)**: `WorkVerificationConfirmResponse`
- **Errors**: `404` (invalid/used token), `409` (session already clocked out), `410` (link expired — check is marked `expired` / `missed`).

### `POST /oms/work-records/{record_id}/proofs`

- **Permission**: `oms.work_record.update` (own record, or any record with `oms.work_record.manage.all`)
- **Content-Type**: `multipart/form-data` (`files`: one or more files/photos, optional `caption` form field)
- **Response (`201 Created`)**: Updated `WorkRecordResponse` including `proof_attachments` metadata (`id`, `original_filename`, `stored_filename`, `content_type`, `file_size`, `sha256`, `file_category`, `caption`, `uploaded_by`, `uploaded_at`, `download_url`).
- **Errors**: `400` (empty file, file type not allowed, or too many files), `403`, `404`, `409` (record completed or full), `413` (exceeds `OMS_WORK_PROOF_MAX_FILE_SIZE_BYTES` or the total size limit).

### `GET /oms/work-records/{record_id}/proofs/{proof_id}`

- **Permission**: `oms.work_record.read` (own record, or any record with `oms.work_record.list.all`)
- **Response (`200 OK`)**: Binary file download with the detected content type and original filename.

### `DELETE /oms/work-records/{record_id}/proofs/{proof_id}`

- **Permission**: `oms.work_record.update` (own record, or any record with `oms.work_record.manage.all`)
- **Response (`200 OK`)**: Updated `WorkRecordResponse`.
