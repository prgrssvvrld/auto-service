import secrets
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import Car, Client, Order, OrderWork, SparePart, StatusHistory, UsedPart, User, Work
from app.services import DomainError
from app.services import auth_service, notification_service, schedule_service
from app.timeutils import now_local, today_local

ORDER_TRANSITIONS = {
    "Новый": {"Нераспределён", "Назначен", "Отменён"},
    "Нераспределён": {"Назначен", "Отменён"},
    "Назначен": {"В работе", "Отменён"},
    "В работе": {"Ожидание деталей", "Выполнено", "Отменён"},
    "Ожидание деталей": {"В работе", "Отменён"},
    "Выполнено": {"Закрыт", "Отменён"},
    "Закрыт": set(),
    "Отменён": set(),
}
ACTIVE_STATUSES = {"Новый", "Нераспределён", "Назначен", "В работе", "Ожидание деталей", "Выполнено"}


def norm_plate(value: str) -> str:
    return "".join(value.split()).upper()


def _money(value) -> float:
    return float(value or 0)


def log_status(db: Session, order: Order, old: str | None, new: str, user: User | None) -> None:
    db.add(
        StatusHistory(
            order_id=order.id,
            old_status=old,
            new_status=new,
            changed_at=now_local(),
            changed_by_id=user.id if user else None,
        )
    )
    db.flush()


def refresh_car(db: Session, car: Car) -> None:
    if car.status == "Снят с учёта":
        return
    orders = list(db.scalars(select(Order).where(Order.car_id == car.id)).all())
    if any(item.status in ACTIVE_STATUSES for item in orders):
        car.status = "На обслуживании"
    elif any(item.status == "Закрыт" for item in orders):
        car.status = "Обслужен"
    else:
        car.status = "Зарегистрирован"
    db.flush()


def find_car(db: Session, plate: str) -> Car | None:
    return db.scalar(
        select(Car)
        .options(selectinload(Car.owner).selectinload(Client.user), selectinload(Car.orders))
        .where(Car.state_number == norm_plate(plate))
    )


def _works_from_lines(db: Session, lines: list[tuple[int, int]]) -> tuple[list[tuple[Work, int, float]], float, int]:
    if not lines:
        raise DomainError("Выберите хотя бы одну работу из справочника.")
    chosen = []
    total = 0.0
    minutes = 0
    for work_id, count in lines:
        if count < 1:
            raise DomainError("Количество работ должно быть больше нуля.")
        work = db.get(Work, work_id)
        if work is None:
            raise DomainError("Работа не найдена в справочнике.")
        amount = _money(work.price) * count
        chosen.append((work, count, amount))
        total += amount
        minutes += work.norm_time * count
    return chosen, total, minutes


def create_client_bundle(
    db: Session,
    full_name: str,
    phone: str,
    email: str | None,
    password: str | None,
) -> tuple[Client, str | None]:
    phone = phone.strip()
    email = (email or "").strip().lower() or None
    if not full_name.strip() or not phone:
        raise DomainError("Для нового клиента укажите ФИО и телефон.")
    generated = None
    if not password:
        generated = secrets.token_urlsafe(6)
        password = generated
    user = auth_service.register_client(db, phone, email or f"{phone}@client.local", password, True, full_name)
    if email is None:
        user.email = None
        db.flush()
    client = db.scalar(select(Client).where(Client.user_id == user.id))
    return client, generated


def add_car(db: Session, client: Client, plate: str, brand: str, model: str, mileage: int) -> Car:
    plate = norm_plate(plate)
    if not plate or not brand.strip() or not model.strip():
        raise DomainError("Укажите госномер, марку и модель.")
    if db.scalar(select(Car).where(Car.state_number == plate)):
        raise DomainError("Автомобиль с таким госномером уже есть.")
    car = Car(
        state_number=plate,
        brand=brand.strip(),
        model=model.strip(),
        mileage=max(mileage, 0),
        owner_id=client.id,
        status="Зарегистрирован",
    )
    db.add(car)
    db.flush()
    return car


def update_car(db: Session, car: Car, plate: str, brand: str, model: str, mileage: int) -> Car:
    plate = norm_plate(plate)
    other = db.scalar(select(Car).where(Car.state_number == plate, Car.id != car.id))
    if other:
        raise DomainError("Автомобиль с таким госномером уже есть.")
    car.state_number = plate
    car.brand = brand.strip()
    car.model = model.strip()
    car.mileage = max(mileage, 0)
    db.flush()
    return car


def retire_car(db: Session, car: Car) -> Car:
    if car.status not in ("Зарегистрирован", "Обслужен"):
        raise DomainError("Снять с учёта можно только автомобиль в состоянии «Зарегистрирован» или «Обслужен».")
    car.status = "Снят с учёта"
    db.flush()
    return car


def create_order(
    db: Session,
    actor: User,
    plate: str,
    works: list[tuple[int, int]],
    decision: str,
    planned: date | None,
    brand: str | None = None,
    model: str | None = None,
    mileage: int | None = None,
    full_name: str | None = None,
    phone: str | None = None,
    email: str | None = None,
    password: str | None = None,
    client_id: int | None = None,
) -> tuple[Order, str | None]:
    auth_service.require_access(actor, "orders.create")
    car = find_car(db, plate)
    selected_client = None
    if client_id is not None:
        selected_client = db.get(Client, client_id)
        if selected_client is None:
            raise DomainError("Клиент не найден.")
    generated = None
    if car is None:
        if selected_client is not None:
            client = selected_client
        else:
            client, generated = create_client_bundle(db, full_name or "", phone or "", email, password)
        car = add_car(db, client, plate, brand or "", model or "", mileage or 0)
    else:
        if selected_client is not None and car.owner_id != selected_client.id:
            raise DomainError("Автомобиль принадлежит другому клиенту.")
        if car.status == "Снят с учёта":
            raise DomainError("Автомобиль снят с учёта.")
        if mileage is not None:
            car.mileage = mileage
    chosen, total, minutes = _works_from_lines(db, works)
    order = Order(
        created_date=now_local(),
        planned_date=planned,
        status="Новый",
        is_paid=False,
        client_id=car.owner_id,
        car_id=car.id,
        total_amount=total,
        normal_time=minutes,
    )
    db.add(order)
    db.flush()
    for work, count, amount in chosen:
        db.add(OrderWork(order_id=order.id, work_id=work.id, count=count, amount=amount))
    log_status(db, order, None, "Новый", actor)
    refresh_car(db, car)
    place_new_order(db, order, actor, decision, planned)
    return order, generated


def place_new_order(db: Session, order: Order, actor: User, decision: str, planned: date | None) -> Order:
    if order.status != "Новый":
        raise DomainError("Решение о очереди доступно только для нового заказа.")
    if decision == "queue":
        return change_status(db, order, actor, "Нераспределён")
    if decision == "self":
        return assign_master(db, order, actor, actor, planned or today_local(), check_load=False)
    raise DomainError("Выберите: взять заказ себе или оставить в очереди.")


def assign_master(
    db: Session,
    order: Order,
    master: User,
    actor: User,
    day: date,
    check_load: bool,
) -> Order:
    if master.role.name != "Мастер" or master.lifecycle != "Активен" or not master.is_active:
        raise DomainError("Назначить можно только активного мастера.")
    if order.status not in ("Новый", "Нераспределён", "Назначен"):
        raise DomainError("Назначить мастера можно только до начала работ.")
    if check_load:
        loads = schedule_service.masters_for_day(db, day)
        if not loads or not any(item["free"] for item in loads):
            raise DomainError(
                "Свободных мастеров нет. Заказ остаётся в очереди. Свяжитесь с клиентом для переноса времени визита."
            )
        own = next((item for item in loads if item["user"].id == master.id), None)
        if own and not own["free"]:
            raise DomainError("Выбранный мастер уже занят на эту смену. Выберите свободного мастера.")
    old = order.status
    order.master_id = master.id
    order.status = "Назначен"
    order.planned_date = day
    schedule_service.add_order(db, master.id, order, day)
    log_status(db, order, old, "Назначен", actor)
    notification_service.notify(
        db,
        master,
        f"Вам назначен заказ №{order.id} на {day.strftime('%d.%m.%Y')}.",
        ("email", "ЛК"),
    )
    _notify_client(db, order, f"Заказ №{order.id} назначен мастеру. Статус: Назначен.")
    return order


def take_order(db: Session, order: Order, master: User) -> Order:
    auth_service.require_access(master, "orders.take")
    if order.status != "Нераспределён":
        raise DomainError("Из очереди можно взять только нераспределённый заказ.")
    day = order.planned_date or today_local()
    return assign_master(db, order, master, master, day, check_load=False)


def change_status(db: Session, order: Order, actor: User, new_status: str, reason: str | None = None) -> Order:
    if new_status not in ORDER_TRANSITIONS.get(order.status, set()):
        raise DomainError(f"Переход «{order.status}» → «{new_status}» недопустим.")
    if new_status == "Закрыт" and not order.is_paid:
        raise DomainError("Закрытие возможно только после оплаты.")
    if new_status == "Отменён":
        if not reason or not reason.strip():
            raise DomainError("Укажите причину отмены.")
        if not _can_cancel(actor, order):
            raise DomainError("Недостаточно прав для отмены.", 403)
        order.cancel_reason = reason.strip()
    elif new_status in ("В работе", "Ожидание деталей", "Выполнено"):
        if order.master_id != actor.id and not auth_service.has_access(actor, "orders.view_all"):
            raise DomainError("Вести статус может назначенный мастер.", 403)
    old = order.status
    order.status = new_status
    if new_status == "В работе" and order.started_at is None:
        order.started_at = now_local()
    if new_status == "Выполнено":
        order.completed_at = now_local()
        # Отработанные часы относятся к дате окончания работ, а не к плановой дате.
        if order.master_id is not None:
            schedule_service.add_order(db, order.master_id, order, order.completed_at.date())
    log_status(db, order, old, new_status, actor)
    _after_status(db, order, new_status)
    if new_status in ("Закрыт", "Отменён"):
        refresh_car(db, order.car)
    return order


def _can_cancel(user: User, order: Order) -> bool:
    if auth_service.has_access(user, "orders.cancel"):
        return True
    return user.role.name == "Клиент" and order.client.user_id == user.id


def _client_user(order: Order) -> User:
    return order.client.user


def _notify_client(db: Session, order: Order, message: str) -> None:
    notification_service.notify(db, _client_user(order), message, ("email", "ЛК"))


def _admins(db: Session) -> list[User]:
    return list(
        db.scalars(
            select(User).join(User.role).where(User.role.has(name="Администратор"), User.lifecycle == "Активен")
        ).all()
    )


def _after_status(db: Session, order: Order, new_status: str) -> None:
    if new_status == "Ожидание деталей":
        _notify_client(db, order, f"Заказ №{order.id}: ремонт задерживается, ожидаем запчасти.")
        for admin in _admins(db):
            notification_service.notify(
                db,
                admin,
                f"Заказ №{order.id}: нужны запчасти. Оформите заказ деталей.",
                ("email", "ЛК"),
            )
        return
    texts = {
        "Нераспределён": f"Заказ №{order.id} создан и ожидает распределения.",
        "В работе": f"Заказ №{order.id}: мастер приступил к работам.",
        "Выполнено": f"Заказ №{order.id} выполнен. Можно забирать автомобиль после оплаты.",
        "Закрыт": f"Заказ №{order.id} оплачен и закрыт.",
        "Отменён": f"Заказ №{order.id} отменён. Причина: {order.cancel_reason}",
    }
    if new_status in texts:
        _notify_client(db, order, texts[new_status])


def fix_actual(db: Session, order: Order, actor: User, actual_time: int, parts: list[tuple[int, int]]) -> Order:
    auth_service.require_access(actor, "orders.fix")
    if order.master_id != actor.id:
        raise DomainError("Фактические работы вносит назначенный мастер.", 403)
    if order.status not in ("В работе", "Ожидание деталей", "Выполнено"):
        raise DomainError("Фиксировать работы можно после начала ремонта.")
    if actual_time <= 0:
        raise DomainError("Укажите фактическое время в минутах.")
    merged: dict[int, int] = {}
    for part_id, count in parts:
        if count <= 0:
            continue
        merged[part_id] = merged.get(part_id, 0) + count
    order.used_parts.clear()
    db.flush()
    parts_total = 0.0
    for part_id, count in merged.items():
        part = db.get(SparePart, part_id)
        if part is None:
            raise DomainError("Запчасть не найдена в справочнике.")
        amount = _money(part.price) * count
        parts_total += amount
        db.add(UsedPart(order_id=order.id, part_id=part.id, count=count, amount=amount))
    works_total = sum(_money(item.amount) for item in order.works)
    order.actual_time = actual_time
    order.total_amount = works_total + parts_total
    db.flush()
    return order


def mark_paid(db: Session, order: Order, actor: User) -> Order:
    auth_service.require_access(actor, "orders.close")
    if order.status != "Выполнено":
        raise DomainError("Оплата фиксируется после статуса «Выполнено».")
    if order.actual_time is None:
        raise DomainError("Сначала мастер должен зафиксировать фактические работы.")
    order.is_paid = True
    db.flush()
    return order


def close_order(db: Session, order: Order, actor: User) -> Order:
    auth_service.require_access(actor, "orders.close")
    return change_status(db, order, actor, "Закрыт")


def cancel_order(db: Session, order: Order, actor: User, reason: str) -> Order:
    return change_status(db, order, actor, "Отменён", reason)


def can_view(user: User, order: Order) -> bool:
    if auth_service.has_access(user, "orders.view_all"):
        return True
    if user.role.name == "Клиент":
        return order.client.user_id == user.id
    if user.role.name == "Мастер":
        return order.master_id == user.id or order.status == "Нераспределён"
    return False


def get_order(db: Session, order_id: int, user: User) -> Order:
    order = db.scalar(
        select(Order)
        .options(
            selectinload(Order.works).selectinload(OrderWork.work),
            selectinload(Order.used_parts).selectinload(UsedPart.part),
            selectinload(Order.car),
            selectinload(Order.client).selectinload(Client.user),
            selectinload(Order.master),
            selectinload(Order.history),
        )
        .where(Order.id == order_id)
    )
    if order is None:
        raise DomainError("Заказ не найден.", 404)
    if not can_view(user, order):
        raise DomainError("Недостаточно прав для просмотра заказа.", 403)
    return order


def list_orders(db: Session, user: User, status: str | None = None) -> list[Order]:
    stmt = select(Order).options(
        selectinload(Order.car),
        selectinload(Order.client).selectinload(Client.user),
        selectinload(Order.master),
        selectinload(Order.works).selectinload(OrderWork.work),
        selectinload(Order.used_parts).selectinload(UsedPart.part),
    )
    if user.role.name == "Клиент":
        client = db.scalar(select(Client).where(Client.user_id == user.id))
        stmt = stmt.where(Order.client_id == client.id if client else 0)
    elif user.role.name == "Мастер":
        stmt = stmt.where(or_(Order.master_id == user.id, Order.status == "Нераспределён"))
    elif not auth_service.has_access(user, "orders.view_all"):
        raise DomainError("Недостаточно прав.", 403)
    if status:
        stmt = stmt.where(Order.status == status)
    stmt = stmt.order_by(Order.created_date.desc())
    return list(db.scalars(stmt).all())


def search_clients(db: Session, query: str) -> list[Client]:
    stmt = select(Client).options(selectinload(Client.user), selectinload(Client.cars)).join(Client.user)
    query = query.strip()
    if query:
        plate = f"%{norm_plate(query)}%"
        text = f"%{query}%"
        stmt = stmt.join(Car, isouter=True).where(
            or_(
                User.phone.ilike(text),
                User.full_name.ilike(text),
                User.email.ilike(text),
                Car.state_number.ilike(plate),
            )
        )
    return list(db.scalars(stmt.distinct()).all())


def update_client(db: Session, client: Client, full_name: str, phone: str, email: str | None) -> Client:
    phone = phone.strip()
    email = (email or "").strip().lower() or None
    auth_service._unique_contacts(db, phone, email, client.user.login, exclude_id=client.user.id)
    client.user.full_name = full_name.strip()
    client.user.phone = phone
    client.user.email = email
    db.flush()
    return client


def order_to_dict(order: Order) -> dict:
    return {
        "id": order.id,
        "status": order.status,
        "created_date": order.created_date,
        "planned_date": order.planned_date,
        "started_at": order.started_at,
        "completed_at": order.completed_at,
        "cancel_reason": order.cancel_reason,
        "is_paid": order.is_paid,
        "master_id": order.master_id,
        "client_id": order.client_id,
        "car_id": order.car_id,
        "state_number": order.car.state_number,
        "total_amount": _money(order.total_amount),
        "normal_time": order.normal_time,
        "actual_time": order.actual_time,
        "works": [
            {
                "title": item.work.title,
                "count": item.count,
                "amount": _money(item.amount),
                "price": _money(item.work.price),
            }
            for item in order.works
        ],
        "parts": [
            {
                "article": item.part.article,
                "title": item.part.title,
                "count": item.count,
                "amount": _money(item.amount),
                "price": _money(item.part.price),
            }
            for item in order.used_parts
        ],
    }
