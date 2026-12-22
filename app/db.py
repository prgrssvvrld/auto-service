import logging
import time

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.models import ROLE_PERMISSIONS, Base, Car, Client, Role, SparePart, User, Work

logger = logging.getLogger("automaster")

engine = create_engine(settings.database_url, pool_size=10, max_overflow=20, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

DEMO_USERS = [
    {
        "login": "admin@automaster.local",
        "password_hash": "pbkdf2_sha256$120000$a11ce000000000000000000000000001$81650bcd5da7eaa58d8cf4baada00c6ba69a319d8fb83749270cdfc6c56ab38d",
        "full_name": "Ирина Соколова",
        "email": "admin@automaster.local",
        "phone": "+79001000001",
        "role": "Администратор",
    },
    {
        "login": "master@automaster.local",
        "password_hash": "pbkdf2_sha256$120000$a11ce000000000000000000000000002$41f75d36e7b68c0ee2904907cd643a29782558b168012d846cfefeb16ef8444c",
        "full_name": "Павел Орлов",
        "email": "master@automaster.local",
        "phone": "+79001000002",
        "role": "Мастер",
    },
    {
        "login": "+79001234567",
        "password_hash": "pbkdf2_sha256$120000$a11ce000000000000000000000000003$1df0bbc95a971faec37bef25ad02c78de04cdfad6aa8b4c0872da6848d6c6a7a",
        "full_name": "Андрей Клиентов",
        "email": "client@automaster.local",
        "phone": "+79001234567",
        "role": "Клиент",
    },
    {
        "login": "director@automaster.local",
        "password_hash": "pbkdf2_sha256$120000$a11ce000000000000000000000000004$3d07009b9b35d5e3c7f4e28058fcf00c012302c76d5b47285ae51fb9068134ac",
        "full_name": "Мария Лебедева",
        "email": "director@automaster.local",
        "phone": "+79001000003",
        "role": "Руководитель",
    },
]

DEMO_WORKS = [
    ("Диагностика", 60, 1500),
    ("Замена масла", 30, 800),
    ("Замена тормозных колодок", 90, 2500),
    ("Шиномонтаж", 40, 1200),
    ("Развал-схождение", 60, 2000),
]

DEMO_PARTS = [
    ("OC-5W40", "Масло моторное 5W-40", 700),
    ("OF-001", "Фильтр масляный", 350),
    ("BR-221", "Колодки тормозные передние", 1800),
    ("FL-110", "Фильтр воздушный", 450),
]


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def seed_if_empty(db) -> None:
    if db.scalar(select(func.count()).select_from(Role)):
        return
    roles = {}
    for name, permissions in ROLE_PERMISSIONS.items():
        role = Role(name=name, permissions=permissions)
        db.add(role)
        roles[name] = role
    db.flush()
    users = {}
    for row in DEMO_USERS:
        user = User(
            login=row["login"],
            password_hash=row["password_hash"],
            full_name=row["full_name"],
            email=row["email"],
            phone=row["phone"],
            role_id=roles[row["role"]].id,
            is_active=True,
            lifecycle="Активен",
        )
        db.add(user)
        users[row["role"]] = user
    db.flush()
    client = Client(user_id=users["Клиент"].id)
    db.add(client)
    db.flush()
    db.add(
        Car(
            state_number="А123ВС77",
            brand="Lada",
            model="Vesta",
            mileage=45000,
            owner_id=client.id,
            status="Зарегистрирован",
        )
    )
    for title, norm, price in DEMO_WORKS:
        db.add(Work(title=title, norm_time=norm, price=price))
    for article, title, price in DEMO_PARTS:
        db.add(SparePart(article=article, title=title, price=price))
    db.commit()


def init_db() -> None:
    import os

    if os.getenv("AUTOMASTER_SKIP_DB_INIT") == "1":
        return
    last_error = None
    for _ in range(30):
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            Base.metadata.create_all(engine)
            db = SessionLocal()
            try:
                seed_if_empty(db)
            finally:
                db.close()
            return
        except Exception as exc:
            last_error = exc
            logger.warning("База недоступна, повтор: %s", exc)
            time.sleep(1)
    raise RuntimeError(f"Не удалось подключиться к PostgreSQL: {last_error}")
