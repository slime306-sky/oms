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
