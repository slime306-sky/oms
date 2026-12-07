from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import String
from sqlalchemy.types import TypeDecorator

from os_oms.core.config import settings

# Ephemeral fallback key for local development/test when OMS_ENCRYPTION_KEY is unset.
_DEV_FALLBACK_KEY = Fernet.generate_key()


def _get_fernet() -> Fernet:
    raw_key = settings.encryption_key.get_secret_value() if settings.encryption_key else None
    if raw_key:
        return Fernet(raw_key.encode("utf-8"))
    if settings.app_env == "production":
        raise ValueError("OMS_ENCRYPTION_KEY must be configured in production.")
    return Fernet(_DEV_FALLBACK_KEY)


class EncryptedString(TypeDecorator):
    """SQLAlchemy column type that transparently encrypts/decrypts string values."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect) -> str | None:
        if value is None:
            return None
        return _get_fernet().encrypt(value.encode("utf-8")).decode("utf-8")

    def process_result_value(self, value: str | None, dialect) -> str | None:
        if value is None:
            return None
        try:
            return _get_fernet().decrypt(value.encode("utf-8")).decode("utf-8")
        except InvalidToken:
            return value
