# Order Management System (OMS)

OMS module (`os_oms`) integrated with `os-auth` and `os-acm`.

## Local development setup

From the shared workspace root (`c:\Users\ADMIN\Desktop\modules`), with `auth`, `access_control`, and `oms` as sibling directories:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install --no-deps -e .\auth
python -m pip install --no-deps -e .\access_control
python -m pip install --no-deps -e .\oms
```

## Permissions

OMS permissions are declared in [`os_oms/integration/acm_permissions.py`](./os_oms/integration/acm_permissions.py).
Register and synchronize the `oms` service in ACM using that file path (within `PERMISSION_CONFIG_ROOT`).

## Run tests

```powershell
cd oms
$env:APP_ENV="test"
$env:ACM_DATABASE_URL="sqlite+aiosqlite:///:memory:"
..\.venv\Scripts\pytest.exe -q
```

## Deploying the December 2026 security changes

1. Deploy Auth, then ACM, then OMS. OMS uses functions that were added to the other two.
2. Synchronize the `oms` service in ACM and grant the new `*.manage.all` permissions to the roles that maintain other people's records. Without them those users can still view records but not change them.
3. Starting OMS runs migration `0014`. If an employee has several active work records, it keeps the latest and ends each earlier one when the next began (`end_reason` is `duplicate_active_session`).
4. Update clients to send `version` when reviewing an expense, and to confirm verification links with `POST`.

Production does not start without a valid `OMS_ENCRYPTION_KEY`. Keep using the existing key: data encrypted with another one can no longer be read.

Build the image with `docker build --secret id=gh_token,env=GH_TOKEN .`. `.env` is never copied into the image; supply settings through the environment or mount the file at `/app/.env`. `FORWARDED_ALLOW_IPS` lists the proxies whose `X-Forwarded-For` header is believed.
