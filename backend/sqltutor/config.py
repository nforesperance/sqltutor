"""Runtime configuration, read from environment variables (or a .env file).

Every setting has a safe default so that `uvicorn sqltutor.api.main:app` works
with no configuration at all: SQLite for the application database, the SQLite
practice engine, and the deterministic template renderer (no LLM, no cost).
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(REPO_DIR / ".env", ".env"), env_prefix="SQLTUTOR_", extra="ignore")

    # Application database (learners, events, state). Postgres in production.
    database_url: str = "sqlite:///./sqltutor.db"

    # Course content
    course_dir: Path = PACKAGE_DIR / "content" / "courses" / "intro_sql"
    datasets_dir: Path = PACKAGE_DIR / "content" / "datasets"
    theories_dir: Path = PACKAGE_DIR / "pedagogy" / "theories"

    # Practice engine: "sqlite" (Oracle dialect emulated on SQLite) or "oracle".
    engine: str = "sqlite"
    oracle_dsn: str = ""            # e.g. localhost:1521/FREEPDB1
    oracle_user: str = ""
    oracle_password: str = ""
    allow_learner_oracle: bool = True   # learners may connect their own Oracle instance
    query_timeout_ms: int = 3000
    max_rows: int = 200

    # LLM renderer. provider = "none" uses templates only.
    llm_provider: str = "none"      # none | openai  (any OpenAI-compatible endpoint)
    llm_base_url: str = ""          # empty = api.openai.com; or Gemini/Anthropic/Ollama compat URL
    llm_api_key: str = ""
    llm_model: str = "gpt-4.1-mini"
    llm_max_tokens: int = 400
    llm_timeout_s: float = 20.0
    llm_max_regenerations: int = 2  # up to 2 verification retries after a failed marker check, then template fallback

    # Access control
    teacher_password: str = "change-me"
    open_enrollment: bool = True    # False = participant codes required
    token_ttl_hours: int = 24 * 120

    # Build identifier logged with sessions and exports (e.g. the git commit, set
    # by the Docker build). Empty: read from git at startup when available.
    build: str = ""

    # Serve the built frontend from this directory if it exists
    static_dir: Path = PACKAGE_DIR.parent.parent / "frontend" / "dist"


@lru_cache
def get_settings() -> Settings:
    return Settings()
