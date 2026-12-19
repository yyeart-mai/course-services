import functools
from pathlib import Path
from typing import final

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    title: str = "Course service title"
    description: str = "Course service description"
    summary: str = "Course service summary"
    version: str = "0.1.0"
    debug: bool = False


@final
class Settings(BaseSettings):
    app: AppSettings
    database_url: str
    redis_url: str = "redis://127.0.0.1:6379/0"
    broker_url: str = "redis://127.0.0.1:6379/0"
    cache_enabled: bool = True
    rate_limit: int = Field(default=60, gt=0)
    jwt_secret: SecretStr
    checker_url: AnyHttpUrl
    checker_timeout_seconds: float = Field(default=5.0, gt=0)
    checker_max_concurrency: int = Field(default=5, ge=1)
    worker_poll_interval_seconds: int = Field(default=1, ge=1)
    worker_lease_seconds: float = Field(default=30.0, gt=0)
    checker_max_attempts: int = Field(default=3, ge=1)
    webhook_secret: SecretStr = Field(min_length=1)
    webhook_url: AnyHttpUrl
    webhook_retry_interval_seconds: float = Field(default=5.0, gt=0)
    checker_cb_failure_threshold: int = Field(default=5, ge=1)
    checker_cb_recovery_seconds: float = Field(default=30.0, gt=0)
    mock_checker_db_path: Path = Path("mock_checker.db")

    @field_validator("webhook_secret")
    @classmethod
    def check_webhook_secret(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("webhook_secret must not be blank")
        return value

    @model_validator(mode="after")
    def check_worker_lease(self) -> Settings:
        margin_seconds = 5.0
        if self.worker_lease_seconds <= self.checker_timeout_seconds + margin_seconds:
            raise ValueError(
                "worker_lease_seconds must exceed checker_timeout_seconds "
                f"by at least {margin_seconds} seconds"
            )
        return self

    model_config = SettingsConfigDict(
        extra="allow",
        env_file=Path(__file__).resolve().parents[3] / ".env",
        env_nested_delimiter="__",
        env_file_encoding="utf-8",
    )


@functools.lru_cache
def get_settings() -> Settings:
    return Settings()
