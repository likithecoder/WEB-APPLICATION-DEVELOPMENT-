"""Environment-driven application configuration."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    """Centralized settings loaded strictly from environment variables."""

    SECRET_KEY: str = os.getenv("SECRET_KEY", "dev-only-change-in-production")
    HOST: str = os.getenv("HOST", "127.0.0.1")
    PORT: int = int(os.getenv("PORT", "5000"))
    DEBUG: bool = os.getenv("FLASK_DEBUG", "false").strip().lower() in ("1", "true", "yes")

    # Database settings ("auto" tries MySQL first, then falls back cleanly to SQLite)
    DB_ENGINE: str = os.getenv("DB_ENGINE", "auto").strip().lower()
    MYSQL_HOST: str = os.getenv("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT: int = int(os.getenv("MYSQL_PORT", "3306"))
    MYSQL_USER: str = os.getenv("MYSQL_USER", "root")
    MYSQL_PASSWORD: str = os.getenv("MYSQL_PASSWORD", "")
    MYSQL_DATABASE: str = os.getenv("MYSQL_DATABASE", "sql_query_generator")

    SQLITE_DB_PATH: Path = Path(
        os.getenv("SQLITE_DB_PATH", str(BASE_DIR / "data" / "sandbox.db"))
    )

    # AI / LLM settings
    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "auto").strip().lower()
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip()
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "").strip()
    OPENAI_BASE_URL: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()

    # Query execution safety limits
    MAX_QUERY_ROWS: int = max(1, min(int(os.getenv("MAX_QUERY_ROWS", "250")), 1000))
    QUERY_TIMEOUT_SECONDS: int = max(1, min(int(os.getenv("QUERY_TIMEOUT_SECONDS", "5")), 15))

    @classmethod
    def llm_status(cls) -> dict:
        """Return safe, non-secret status information about the active AI provider."""
        provider = cls.LLM_PROVIDER
        gemini_ready = bool(cls.GEMINI_API_KEY and not cls.GEMINI_API_KEY.startswith("your_"))
        openai_ready = bool(cls.OPENAI_API_KEY and not cls.OPENAI_API_KEY.startswith("your_"))

        if provider == "gemini" and gemini_ready:
            return {"active": "gemini", "label": f"Gemini AI ({cls.GEMINI_MODEL})", "external": True}
        if provider == "openai" and openai_ready:
            return {"active": "openai", "label": f"OpenAI Compatible ({cls.OPENAI_MODEL})", "external": True}
        if provider == "auto":
            if gemini_ready:
                return {"active": "gemini", "label": f"Gemini AI ({cls.GEMINI_MODEL})", "external": True}
            if openai_ready:
                return {"active": "openai", "label": f"OpenAI Compatible ({cls.OPENAI_MODEL})", "external": True}
        return {"active": "local", "label": "Smart Local SQL Engine", "external": False}
