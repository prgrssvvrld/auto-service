import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings:
    database_url = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://automaster:automaster@localhost:5432/AutoMasterDB",
    )
    secret_key = os.getenv("SECRET_KEY", "automaster-dev-secret")
    smtp_host = os.getenv("SMTP_HOST", "")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER", "")
    smtp_password = os.getenv("SMTP_PASSWORD", "")
    smtp_from = os.getenv("SMTP_FROM", "noreply@automaster.local")
    smtp_tls = os.getenv("SMTP_TLS", "true").lower() == "true"
    shift_minutes = int(os.getenv("SHIFT_MINUTES", "480"))


settings = Settings()
