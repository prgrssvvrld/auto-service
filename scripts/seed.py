"""Создание таблиц и заполнение справочников/демо-данных.

Использование:
    python scripts/seed.py            # create_all + seed_if_empty (как при старте приложения)
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import SessionLocal, engine, seed_if_empty  # noqa: E402
from app.models import Base  # noqa: E402


def main() -> None:
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        seed_if_empty(db)
    finally:
        db.close()
    print("База данных подготовлена: таблицы созданы, начальные данные загружены (если БД была пуста).")


if __name__ == "__main__":
    main()
