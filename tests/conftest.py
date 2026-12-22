import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Тестовая БД — SQLite-файл; при необходимости можно переопределить TEST_DATABASE_URL (например, PostgreSQL).
_TEST_DB = Path(__file__).resolve().parent / ".test_automaster.sqlite3"
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", f"sqlite:///{_TEST_DB.as_posix()}")
os.environ["AUTOMASTER_SKIP_DB_INIT"] = "1"
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["SMTP_HOST"] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import SessionLocal, engine, seed_if_empty  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture()
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    session = SessionLocal()
    try:
        seed_if_empty(session)
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db):
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def login(client: TestClient, login_value: str, password: str):
    return client.post(
        "/login",
        data={"login": login_value, "password": password, "next": ""},
        follow_redirects=False,
    )
