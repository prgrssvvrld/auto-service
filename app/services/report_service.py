import csv
import io
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models import Order, OrderWork, Report, User
from app.services import DomainError


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    if end < start:
        raise DomainError("Конец периода раньше начала.")
    return datetime.combine(start, datetime.min.time()), datetime.combine(end + timedelta(days=1), datetime.min.time())


def build_load_report(db: Session, start: date, end: date) -> Report:
    opening, closing = _bounds(start, end)
    days = (end - start).days + 1
    masters = list(
        db.scalars(
            select(User)
            .join(User.role)
            .where(User.role.has(name="Мастер"))
            .order_by(User.full_name)
        ).all()
    )
    orders = list(
        db.scalars(
            select(Order)
            .options(selectinload(Order.master))
            .where(
                Order.status.in_(("Выполнено", "Закрыт")),
                Order.completed_at.is_not(None),
                Order.completed_at >= opening,
                Order.completed_at < closing,
            )
        ).all()
    )
    capacity = days * settings.shift_minutes
    rows = []
    for master in masters:
        own = [item for item in orders if item.master_id == master.id]
        times = [item.actual_time if item.actual_time is not None else item.normal_time for item in own]
        total_time = sum(times)
        rows.append(
            {
                "master_id": master.id,
                "name": master.full_name,
                "orders_count": len(own),
                "avg_time": round(total_time / len(times), 1) if times else 0,
                "total_time": total_time,
                "load_percent": round(total_time / capacity * 100, 1) if capacity else 0,
            }
        )
    report = Report(
        type="загрузка",
        period_start=start,
        period_end=end,
        data={"days": days, "shift_minutes": settings.shift_minutes, "masters": rows},
    )
    db.add(report)
    db.flush()
    return report


def build_revenue_report(db: Session, start: date, end: date) -> Report:
    opening, closing = _bounds(start, end)
    orders = list(
        db.scalars(
            select(Order)
            .options(selectinload(Order.works).selectinload(OrderWork.work))
            .where(
                Order.status == "Закрыт",
                Order.is_paid.is_(True),
                Order.completed_at.is_not(None),
                Order.completed_at >= opening,
                Order.completed_at < closing,
            )
        ).all()
    )
    revenue = sum(float(item.total_amount or 0) for item in orders)
    services: dict[str, dict] = {}
    for order in orders:
        for line in order.works:
            bucket = services.setdefault(line.work.title, {"title": line.work.title, "count": 0, "amount": 0.0})
            bucket["count"] += line.count
            bucket["amount"] += float(line.amount or 0)
    service_rows = sorted(services.values(), key=lambda item: item["amount"], reverse=True)
    for row in service_rows:
        row["amount"] = round(row["amount"], 2)
        row["share"] = round(row["amount"] / revenue * 100, 1) if revenue else 0
    report = Report(
        type="выручка",
        period_start=start,
        period_end=end,
        data={
            "orders_count": len(orders),
            "revenue": round(revenue, 2),
            "average_check": round(revenue / len(orders), 2) if orders else 0,
            "services": service_rows,
        },
    )
    db.add(report)
    db.flush()
    return report


def to_csv(report: Report) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(["Тип", report.type])
    writer.writerow(["Период", report.period_start.isoformat(), report.period_end.isoformat()])
    data = report.data or {}
    if report.type == "загрузка":
        writer.writerow(["Мастер", "Заказов", "Среднее время, мин", "Суммарное время, мин"])
        for row in data.get("masters", []):
            writer.writerow([row["name"], row["orders_count"], row["avg_time"], row["total_time"]])
    else:
        writer.writerow(["Заказов", data.get("orders_count"), "Выручка", data.get("revenue"), "Средний чек", data.get("average_check")])
        writer.writerow(["Услуга", "Количество", "Сумма"])
        for row in data.get("services", []):
            writer.writerow([row["title"], row["count"], row["amount"]])
    return buffer.getvalue()
