from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models import Order, OrderWork, Schedule, User


def add_order(db: Session, master_id: int, order: Order, day: date) -> Schedule:
    row = db.scalar(select(Schedule).where(Schedule.order_id == order.id))
    if row is None:
        row = Schedule(master_id=master_id, date=day, order_id=order.id)
        db.add(row)
    else:
        row.master_id = master_id
        row.date = day
    db.flush()
    return row


def day_schedule(db: Session, master_id: int, day: date) -> list[Order]:
    rows = db.scalars(
        select(Schedule)
        .options(
            selectinload(Schedule.order).selectinload(Order.car),
            selectinload(Schedule.order).selectinload(Order.works).selectinload(OrderWork.work),
        )
        .where(Schedule.master_id == master_id, Schedule.date == day)
        .order_by(Schedule.id)
    ).all()
    active = {"Назначен", "В работе", "Ожидание деталей", "Выполнено", "Закрыт"}
    return [row.order for row in rows if row.order.status in active]


def order_minutes(order: Order) -> int:
    """Фактическое время заказа, если мастер его зафиксировал, иначе нормативное."""
    if order.actual_time is not None:
        return order.actual_time
    return order.normal_time or 0


def load_minutes(db: Session, master_id: int, day: date) -> int:
    rows = db.scalars(
        select(Schedule)
        .options(selectinload(Schedule.order))
        .where(Schedule.master_id == master_id, Schedule.date == day)
    ).all()
    total = 0
    for row in rows:
        if row.order.status == "Отменён":
            continue
        total += order_minutes(row.order)
    return total


def masters_for_day(db: Session, day: date) -> list[dict]:
    masters = list(
        db.scalars(
            select(User)
            .join(User.role)
            .where(User.role.has(name="Мастер"), User.is_active.is_(True), User.lifecycle == "Активен")
            .order_by(User.full_name)
        ).all()
    )
    result = []
    for master in masters:
        minutes = load_minutes(db, master.id, day)
        result.append(
            {
                "user": master,
                "minutes": minutes,
                "free": minutes < settings.shift_minutes,
            }
        )
    return result


def calendar(db: Session, start: date, days: int = 7) -> list[dict]:
    dates = [start + timedelta(days=offset) for offset in range(days)]
    rows = []
    for item in masters_for_day(db, start):
        per_day = []
        for day in dates:
            minutes = load_minutes(db, item["user"].id, day)
            per_day.append({"date": day, "minutes": minutes, "free": minutes < settings.shift_minutes})
        rows.append({"user": item["user"], "days": per_day})
    return rows
