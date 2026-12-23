"""Settings from .env, read once at start-up."""
import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv(os.getenv("WASEL_ENV", ".env"))


@dataclass(frozen=True)
class Settings:
    company_name: str = os.getenv("COMPANY_NAME", "واصل للشحن")
    site_url: str = os.getenv("SITE_URL", "http://localhost:8800").rstrip("/")
    secret_key: str = os.getenv("SECRET_KEY", "dev-secret")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///data/wasel.db")
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    # pasted keys often carry spaces, quotes or the "LLM_API_KEY=" prefix from a .env line
    llm_api_key: str = os.getenv("LLM_API_KEY", "").strip().strip("\"' ").removeprefix("LLM_API_KEY=").strip("\"' ")
    llm_model: str = os.getenv("LLM_MODEL", "openai/gpt-oss-20b")
    email_backend: str = os.getenv("EMAIL_BACKEND", "outbox")
    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    email_from: str = os.getenv("EMAIL_FROM", "")
    auto_scan_minutes: int = int(os.getenv("AUTO_SCAN_MINUTES", "0"))
    status_email_writer: bool = os.getenv("STATUS_EMAIL_WRITER", "0") == "1"
    admin_email: str = os.getenv("ADMIN_EMAIL", "admin@wasel.local")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "change-me")
    # Demo: fill an empty database with sample data, and show a "try the dashboard" button on the login page.
    seed_demo: bool = os.getenv("SEED_DEMO", "0") == "1"
    demo_mode: bool = os.getenv("DEMO_MODE", "0") == "1"

    @property
    def production(self) -> bool:
        return self.site_url.startswith("https://")


settings = Settings()
