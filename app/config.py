from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (or a .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "DocExtract API"
    database_url: str = "sqlite+aiosqlite:///./docextract.db"

    # Auth
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60

    # Uploads
    upload_dir: str = "./uploads"
    max_upload_mb: int = 10

    # Extraction: "llm" uses any OpenAI-compatible endpoint; "regex" is the offline baseline.
    extractor: Literal["llm", "regex"] = "regex"
    llm_base_url: str | None = None  # e.g. http://localhost:11434/v1 for Ollama
    llm_api_key: str | None = None
    llm_model: str = "gpt-4o-mini"
    llm_max_retries: int = 2
    llm_timeout_seconds: float = 60.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
