import os

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str
    database_url: str = Field(validation_alias="OMS_DATABASE_URL")
    encryption_key: SecretStr | None = Field(
        default=None,
        validation_alias="OMS_ENCRYPTION_KEY",
    )

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        extra="ignore",
        validate_default=True,
    )

    @field_validator("app_env")
    @classmethod
    def validate_app_env(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"development", "test", "production"}:
            raise ValueError("APP_ENV must be development, test, or production.")
        return normalized

    @field_validator("database_url", mode="before")
    @classmethod
    def validate_oms_database_url(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("OMS_DATABASE_URL must be configured; no fallback database is used.")
        value = value.strip()
        if os.getenv("APP_ENV", "").strip().lower() == "production" and value.startswith("sqlite"):
            raise ValueError("Production requires a configured remote database, not SQLite.")
        if value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql+asyncpg://", 1)
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+asyncpg://", 1)
        if value.startswith("sqlite://") and not value.startswith("sqlite+aiosqlite://"):
            return "sqlite+aiosqlite://" + value[len("sqlite://") :]
        return value


settings = Settings()
