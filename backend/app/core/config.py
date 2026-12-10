"""Application configuration loaded from environment variables and defaults."""

from datetime import date
import json
from pathlib import Path

from pydantic import Field, field_validator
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
    app_version: str = "0.1.0"
    app_env: str = "development"
    simulation_seed: int = Field(default=42, ge=0, le=2_147_483_647)
    reference_date: date = date(2026, 12, 10)
    default_scenario: str = "full_network"
    database_url: str = f"sqlite:///{DEFAULT_DB_PATH.as_posix()}"

    # LLM settings (Gemini with offline deterministic fallback)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    # CORS configuration (comma-separated origins or JSON array)
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:8000,http://127.0.0.1:8000"
    )
    cors_allow_credentials: bool = False

    # Sliding-window rate limit for LLM-backed endpoints (/api/explain/*, /api/ask)
    llm_rate_limit_enabled: bool = True
    llm_rate_limit_requests: int = Field(default=30, ge=1, le=10_000)
    llm_rate_limit_window_seconds: int = Field(default=60, ge=1, le=86_400)

    @field_validator("database_url", mode="before")
    @classmethod
    def _default_database_url_if_blank(cls, value: str | None) -> str:
        if not value or not str(value).strip():
            return f"sqlite:///{DEFAULT_DB_PATH.as_posix()}"
        return str(value).strip()

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _normalize_cors_origins(cls, value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, list):
            return ",".join(str(item).strip() for item in value if str(item).strip())
        return str(value).strip()

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse configured CORS origins cleanly."""
        raw = self.cors_origins.strip()
        if not raw:
            return []
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            except json.JSONDecodeError:
                pass
        return [item.strip() for item in raw.split(",") if item.strip()]


settings = Settings()
