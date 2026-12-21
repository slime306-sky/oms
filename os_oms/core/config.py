import os

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str
    database_url: str = Field(validation_alias="OMS_DATABASE_URL")
    encryption_key: SecretStr | None = Field(
        default=None,
        validation_alias="OMS_ENCRYPTION_KEY",
    )
    work_proof_storage_dir: str = Field(
        default="./uploads/work_proofs",
        validation_alias="OMS_WORK_PROOF_STORAGE_DIR",
    )
    work_proof_max_file_size_bytes: int = Field(
        default=10 * 1024 * 1024,
        ge=1,
        validation_alias="OMS_WORK_PROOF_MAX_FILE_SIZE_BYTES",
    )
    expense_attachment_storage_dir: str = Field(
        default="./uploads/expense_attachments",
        validation_alias="OMS_EXPENSE_ATTACHMENT_STORAGE_DIR",
    )
    expense_attachment_max_file_size_bytes: int = Field(
        default=10 * 1024 * 1024,
        ge=1,
        validation_alias="OMS_EXPENSE_ATTACHMENT_MAX_FILE_SIZE_BYTES",
    )
    upload_max_files_per_request: int = Field(
        default=10, ge=1, validation_alias="OMS_UPLOAD_MAX_FILES_PER_REQUEST"
    )
    upload_max_files_per_record: int = Field(
        default=50, ge=1, validation_alias="OMS_UPLOAD_MAX_FILES_PER_RECORD"
    )
    upload_max_total_size_bytes: int = Field(
        default=50 * 1024 * 1024, ge=1, validation_alias="OMS_UPLOAD_MAX_TOTAL_SIZE_BYTES"
    )
    work_verification_base_url: str = Field(
        default="/oms/work-records/verify",
        validation_alias="OMS_WORK_VERIFICATION_BASE_URL",
    )
    work_verification_default_ttl_minutes: int = Field(
        default=15,
        ge=1,
        le=240,
        validation_alias="OMS_WORK_VERIFICATION_DEFAULT_TTL_MINUTES",
    )
    work_verification_default_interval_minutes: int = Field(
        default=60,
        ge=0,
        le=1440,
        validation_alias="OMS_WORK_VERIFICATION_DEFAULT_INTERVAL_MINUTES",
    )
    work_verification_scheduler_poll_seconds: int = Field(
        default=60,
        ge=5,
        le=3600,
        validation_alias="OMS_WORK_VERIFICATION_SCHEDULER_POLL_SECONDS",
    )
    face_verification_secret: SecretStr | None = Field(
        default=None,
        validation_alias="FACE_VERIFICATION_SECRET",
    )
    face_enrollment_base_url: str = Field(
        default="/face-enroll",
        validation_alias="OMS_FACE_ENROLLMENT_BASE_URL",
    )
    face_enrollment_ttl_hours: int = Field(
        default=72,
        ge=1,
        le=720,
        validation_alias="OMS_FACE_ENROLLMENT_TTL_HOURS",
    )
    attendance_default_full_day_hours: float = Field(
        default=8.0,
        gt=0.0,
        le=24.0,
        validation_alias="OMS_ATTENDANCE_FULL_DAY_HOURS",
    )
    attendance_default_half_day_hours: float = Field(
        default=4.0,
        gt=0.0,
        le=24.0,
        validation_alias="OMS_ATTENDANCE_HALF_DAY_HOURS",
    )
    attendance_default_timezone: str = Field(
        default="Asia/Kolkata",
        validation_alias="OMS_ATTENDANCE_TIMEZONE",
    )

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        extra="ignore",
        validate_default=True,
        # A failed startup must not print the configured secrets.
        hide_input_in_errors=True,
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

    @model_validator(mode="after")
    def validate_encryption_key(self) -> "Settings":
        key = self.encryption_key.get_secret_value() if self.encryption_key else ""
        if key:
            try:
                Fernet(key)
            except ValueError:
                raise ValueError("OMS_ENCRYPTION_KEY is not a valid Fernet key.") from None
        elif self.app_env == "production":
            raise ValueError("OMS_ENCRYPTION_KEY must be configured in production.")
        return self


settings = Settings()
