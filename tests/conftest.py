import os

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("AUTH_DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("ACM_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("OMS_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("CRM_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
