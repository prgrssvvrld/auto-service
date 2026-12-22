from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.timeutils import now_local

ORDER_STATUSES = (
    "Новый",
    "Нераспределён",
    "Назначен",
    "В работе",
    "Ожидание деталей",
    "Выполнено",
    "Закрыт",
    "Отменён",
)
USER_LIFECYCLES = ("Создан", "Активен", "Заблокирован", "Удалён")
CAR_STATUSES = ("Зарегистрирован", "На обслуживании", "Обслужен", "Снят с учёта")
NOTIFY_CHANNELS = ("email", "ЛК")
NOTIFY_STATUSES = ("в очереди", "отправлено", "ошибка")
REPORT_TYPES = ("загрузка", "выручка")

ROLE_PERMISSIONS = {
    "Администратор": [
        "orders.view_all",
        "orders.assign",
        "orders.close",
        "orders.cancel",
        "clients.manage",
        "catalog.manage",
        "schedule.view_all",
    ],
    "Мастер": [
        "orders.create",
        "orders.view_own",
        "orders.view_queue",
        "orders.take",
        "orders.status",
        "orders.fix",
        "schedule.view_own",
        "catalog.view",
    ],
    "Клиент": [
        "orders.view_own",
        "notifications.view",
        "notifications.settings",
    ],
    "Руководитель": [
        "orders.view_all",
        "orders.assign",
        "orders.close",
        "orders.cancel",
        "clients.manage",
        "catalog.manage",
        "schedule.view_all",
        "reports.load",
        "reports.revenue",
        "users.manage",
    ],
}


def _in(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join("'" + value.replace("'", "''") + "'" for value in values)
    return f"{column} IN ({quoted})"


class Base(DeclarativeBase):
    pass


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    permissions: Mapped[list] = mapped_column(JSON, nullable=False)

    users: Mapped[list["User"]] = relationship(back_populates="role")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    login: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    email: Mapped[str | None] = mapped_column(String(200), unique=True)
    phone: Mapped[str | None] = mapped_column(String(30), unique=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    lifecycle: Mapped[str] = mapped_column(String(20), default="Активен", nullable=False)
    notify_email: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_lk: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    role: Mapped[Role] = relationship(back_populates="users")
    client_profile: Mapped["Client | None"] = relationship(back_populates="user", uselist=False)

    __table_args__ = (CheckConstraint(_in("lifecycle", USER_LIFECYCLES), name="users_lifecycle_chk"),)


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)

    user: Mapped[User] = relationship(back_populates="client_profile")
    cars: Mapped[list["Car"]] = relationship(back_populates="owner", cascade="all, delete-orphan")
    orders: Mapped[list["Order"]] = relationship(back_populates="client")


class Car(Base):
    __tablename__ = "cars"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    state_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    brand: Mapped[str] = mapped_column(String(80), nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    mileage: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    owner_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="Зарегистрирован", nullable=False)

    owner: Mapped[Client] = relationship(back_populates="cars")
    orders: Mapped[list["Order"]] = relationship(back_populates="car")

    __table_args__ = (CheckConstraint(_in("status", CAR_STATUSES), name="cars_status_chk"),)


class Work(Base):
    __tablename__ = "works"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    norm_time: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)


class SparePart(Base):
    __tablename__ = "spare_parts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    article: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    price: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_date: Mapped[datetime] = mapped_column(DateTime, default=now_local, nullable=False)
    planned_date: Mapped[datetime | None] = mapped_column(Date)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(30), default="Новый", nullable=False)
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    is_paid: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    master_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), nullable=False)
    car_id: Mapped[int] = mapped_column(ForeignKey("cars.id"), nullable=False)
    total_amount: Mapped[float] = mapped_column(Numeric(12, 2), default=0, nullable=False)
    normal_time: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    actual_time: Mapped[int | None] = mapped_column(Integer)

    master: Mapped[User | None] = relationship(foreign_keys=[master_id])
    client: Mapped[Client] = relationship(back_populates="orders")
    car: Mapped[Car] = relationship(back_populates="orders")
    works: Mapped[list["OrderWork"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    used_parts: Mapped[list["UsedPart"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    history: Mapped[list["StatusHistory"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    schedule_rows: Mapped[list["Schedule"]] = relationship(back_populates="order", cascade="all, delete-orphan")

    __table_args__ = (CheckConstraint(_in("status", ORDER_STATUSES), name="orders_status_chk"),)


class OrderWork(Base):
    __tablename__ = "order_works"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    work_id: Mapped[int] = mapped_column(ForeignKey("works.id"), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)

    order: Mapped[Order] = relationship(back_populates="works")
    work: Mapped[Work] = relationship()


class UsedPart(Base):
    __tablename__ = "used_parts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    part_id: Mapped[int] = mapped_column(ForeignKey("spare_parts.id"), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)

    order: Mapped[Order] = relationship(back_populates="used_parts")
    part: Mapped[SparePart] = relationship()


class StatusHistory(Base):
    __tablename__ = "status_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    old_status: Mapped[str | None] = mapped_column(String(30))
    new_status: Mapped[str] = mapped_column(String(30), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=now_local, nullable=False)
    changed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    order: Mapped[Order] = relationship(back_populates="history")
    changed_by: Mapped[User | None] = relationship()


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recipient_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    channel: Mapped[str] = mapped_column(String(10), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=now_local, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)

    recipient: Mapped[User] = relationship()

    __table_args__ = (
        CheckConstraint(_in("channel", NOTIFY_CHANNELS), name="notifications_channel_chk"),
        CheckConstraint(_in("status", NOTIFY_STATUSES), name="notifications_status_chk"),
    )


class Schedule(Base):
    __tablename__ = "schedules"
    __table_args__ = (UniqueConstraint("order_id", name="schedules_order_uq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    master_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    date: Mapped[datetime] = mapped_column(Date, nullable=False)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)

    master: Mapped[User] = relationship()
    order: Mapped[Order] = relationship(back_populates="schedule_rows")


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    period_start: Mapped[datetime] = mapped_column(Date, nullable=False)
    period_end: Mapped[datetime] = mapped_column(Date, nullable=False)
    data: Mapped[dict] = mapped_column(JSON, nullable=False)

    __table_args__ = (CheckConstraint(_in("type", REPORT_TYPES), name="reports_type_chk"),)
