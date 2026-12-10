"""Application configuration loaded from environment variables and defaults."""

from datetime import date
from pathlib import Path
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = PROJECT_ROOT / "backend" / "medisync.db"


class Settings(BaseSettings):
    """Runtime settings for MediSync."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "MediSync"
    app_env: str = "development"
    simulation_seed: int = 42
    reference_date: date = date(2026, 12, 10)
    default_scenario: str = "full_network"
    database_url: str = f"sqlite:///{DEFAULT_DB_PATH.as_posix()}"
    gemini_api_key: str = ""

    @field_validator("database_url", mode="before")
    @classmethod
    def _default_database_url_if_blank(cls, value: str | None) -> str:
        if not value or not str(value).strip():
            return f"sqlite:///{DEFAULT_DB_PATH.as_posix()}"
        return str(value).strip()


settings = Settings()
