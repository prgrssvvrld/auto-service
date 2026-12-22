from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, Form, Request
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.db import get_db
from app.models import (
    ORDER_STATUSES,
    Car,
    Client,
    Order,
    SparePart,
    User,
    Work,
)
from app.routers.auth import guard, redirect_with, render_error, render_page
from app.schemas import CatalogPartIn, CatalogWorkIn
from app.services import DomainError, auth_service, notification_service, order_service, schedule_service
from app.timeutils import today_local

router = APIRouter()

MASTER_STATUSES = ("В работе", "Ожидание деталей", "Выполнено")
ADMIN_ROLES = ("Администратор", "Руководитель")
MASTER_ROLES = ("Мастер",)
CLIENT_ROLES = ("Клиент",)


def _parse_day(value: str | None, default: date | None = None) -> date:
    if value:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return default or today_local()


def _order_or_error(db: Session, order_id: int, user, request: Request):
    try:
        return order_service.get_order(db, order_id, user), None
    except DomainError as exc:
        return None, render_error(request, exc.status_code, str(exc), user)


def _get_client(db: Session, client_id: int) -> Client | None:
    return db.scalar(
        select(Client)
        .options(selectinload(Client.user), selectinload(Client.cars))
        .where(Client.id == client_id)
    )


def _new_order_context(
    db: Session,
    plate: str,
    values: dict[str, Any] | None = None,
    client_q: str = "",
    client_id: int | None = None,
    new_car: bool = False,
) -> dict[str, Any]:
    works = list(db.scalars(select(Work).order_by(Work.title)).all())
    plate = plate.strip()
    car = order_service.find_car(db, plate) if plate else None
    client_q = client_q.strip()
    clients = order_service.search_clients(db, client_q) if client_q else []
    selected_client = _get_client(db, client_id) if client_id else None
    history = []
    if car is not None:
        history = list(
            db.scalars(select(Order).where(Order.car_id == car.id).order_by(Order.created_date.desc()).limit(5)).all()
        )
    return {
        "works": works,
        "plate": plate,
        "lookup_done": bool(plate),
        "new_car_mode": bool(new_car) and selected_client is not None and not plate,
        "car": car,
        "client": car.owner if car else selected_client,
        "owner_user": car.owner.user if car else (selected_client.user if selected_client else None),
        "selected_client": selected_client,
        "client_q": client_q,
        "clients": clients,
        "history": history,
        "values": values or {},
    }


# ---------------------------------------------------------------------------
# Мастер: М2–М6
# ---------------------------------------------------------------------------


@router.get("/master")
def master_dashboard(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=MASTER_ROLES)
    if deny:
        return deny
    orders = order_service.list_orders(db, user)
    own_active = [o for o in orders if o.master_id == user.id and o.status not in ("Закрыт", "Отменён")]
    queue = [o for o in orders if o.status == "Нераспределён"]
    today = today_local()
    today_orders = schedule_service.day_schedule(db, user.id, today)
    load = schedule_service.load_minutes(db, user.id, today)
    return render_page(
        request,
        "master/dashboard.html",
        user=user,
        own_active=own_active,
        queue=queue,
        today=today,
        today_orders=today_orders,
        load=load,
        shift_minutes=settings.shift_minutes,
    )


@router.get("/master/orders/new")
def master_new_order_page(
    request: Request,
    plate: str = "",
    client_q: str = "",
    client_id: int | None = None,
    new_car: str = "",
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=MASTER_ROLES)
    if deny:
        return deny
    context = _new_order_context(
        db,
        plate,
        client_q=client_q,
        client_id=client_id,
        new_car=bool(new_car),
    )
    return render_page(request, "master/new_order.html", user=user, **context)


@router.post("/master/orders/new")
async def master_new_order_submit(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=MASTER_ROLES)
    if deny:
        return deny
    form = await request.form()
    plate = str(form.get("state_number") or "").strip()
    works_lines: list[tuple[int, int]] = []
    try:
        client_id_raw = str(form.get("client_id") or "").strip()
        client_id = int(client_id_raw) if client_id_raw else None
        for raw_work_id in form.getlist("works"):
            work_id = int(str(raw_work_id))
            raw_count = str(form.get(f"count_{work_id}") or "1").strip() or "1"
            count = int(raw_count)
            if count < 1:
                raise ValueError
            works_lines.append((work_id, count))
        planned_raw = str(form.get("planned_date") or "").strip()
        planned = date.fromisoformat(planned_raw) if planned_raw else None
        mileage_raw = str(form.get("mileage") or "").strip()
        mileage = int(mileage_raw) if mileage_raw else None
    except ValueError:
        context = _new_order_context(db, plate, dict(form))
        return render_page(
            request,
            "master/new_order.html",
            user=user,
            error="Проверьте количество работ, дату и пробег: нужны целые числа.",
            **context,
            status_code=400,
        )
    values = {key: str(form.get(key) or "") for key in ("brand", "model", "mileage", "full_name", "phone", "email", "planned_date")}
    decision = str(form.get("decision") or "queue")
    try:
        order, generated = order_service.create_order(
            db,
            user,
            plate,
            works_lines,
            decision,
            planned,
            brand=str(form.get("brand") or "").strip() or None,
            model=str(form.get("model") or "").strip() or None,
            mileage=mileage,
            full_name=str(form.get("full_name") or "").strip() or None,
            phone=str(form.get("phone") or "").strip() or None,
            email=str(form.get("email") or "").strip() or None,
            password=str(form.get("password") or "") or None,
            client_id=client_id,
        )
        db.commit()
    except DomainError as exc:
        db.rollback()
        context = _new_order_context(db, plate, values, client_id=client_id)
        return render_page(request, "master/new_order.html", user=user, error=str(exc), **context, status_code=400)
    message = f"Заказ №{order.id} создан ({order.status})."
    if generated:
        message += f" Пароль клиента для входа: {generated}"
    return redirect_with(f"/master/orders/{order.id}", msg=message)


@router.get("/master/queue")
def master_queue(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=MASTER_ROLES)
    if deny:
        return deny
    orders = order_service.list_orders(db, user)
    queue = [o for o in orders if o.status == "Нераспределён"]
    queue.sort(key=lambda item: item.created_date)
    return render_page(request, "master/queue.html", user=user, queue=queue)


@router.get("/master/orders/{order_id}")
def master_order_page(order_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=MASTER_ROLES)
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    parts = list(db.scalars(select(SparePart).order_by(SparePart.title)).all())
    part_counts = {item.part_id: item.count for item in order.used_parts}
    next_statuses = [s for s in MASTER_STATUSES if s in order_service.ORDER_TRANSITIONS.get(order.status, set())]
    can_edit_actual = order.master_id == user.id and order.status in MASTER_STATUSES
    return render_page(
        request,
        "master/order.html",
        user=user,
        order=order,
        parts=parts,
        part_counts=part_counts,
        next_statuses=next_statuses,
        can_edit_actual=can_edit_actual,
        can_take=order.status == "Нераспределён",
    )


@router.post("/master/orders/{order_id}/take")
def master_take_order(order_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=MASTER_ROLES)
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    try:
        order_service.take_order(db, order, user)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with("/master/queue", error=str(exc))
    return redirect_with(f"/master/orders/{order.id}", msg="Заказ назначен вам и добавлен в расписание.")


@router.post("/master/orders/{order_id}/status")
def master_change_status(
    order_id: int,
    request: Request,
    status: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=MASTER_ROLES)
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    if status not in MASTER_STATUSES:
        return redirect_with(f"/master/orders/{order.id}", error="Мастер может установить только статус «В работе», «Ожидание деталей» или «Выполнено».")
    try:
        order_service.change_status(db, order, user, status)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with(f"/master/orders/{order.id}", error=str(exc))
    return redirect_with(f"/master/orders/{order.id}", msg=f"Статус заказа: «{status}».")


@router.post("/master/orders/{order_id}/actual")
async def master_fix_actual(order_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=MASTER_ROLES)
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    form = await request.form()
    try:
        actual_time = int(str(form.get("actual_time") or ""))
        parts: list[tuple[int, int]] = []
        for key, value in form.items():
            if key.startswith("part_") and str(value).strip():
                count = int(str(value))
                if count > 0:
                    parts.append((int(key[5:]), count))
    except ValueError:
        return redirect_with(f"/master/orders/{order.id}", error="Фактическое время и количество запчастей должны быть целыми числами.")
    try:
        order_service.fix_actual(db, order, user, actual_time, parts)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with(f"/master/orders/{order.id}", error=str(exc))
    return redirect_with(f"/master/orders/{order.id}", msg="Фактические работы и стоимость пересчитаны.")


# ---------------------------------------------------------------------------
# Администратор / Руководитель: А2–А5
# ---------------------------------------------------------------------------


@router.get("/admin")
def admin_dashboard(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("orders.view_all",))
    if deny:
        return deny
    counts = dict(db.execute(select(Order.status, func.count()).group_by(Order.status)).all())
    orders = order_service.list_orders(db, user)
    queue_count = counts.get("Новый", 0) + counts.get("Нераспределён", 0)
    day = today_local()
    masters = schedule_service.masters_for_day(db, day)
    return render_page(
        request,
        "admin/dashboard.html",
        user=user,
        counts=counts,
        total_orders=sum(counts.values()),
        queue_count=queue_count,
        masters=masters,
        day=day,
        recent_orders=orders[:6],
        statuses=ORDER_STATUSES,
        shift_minutes=settings.shift_minutes,
    )


@router.get("/admin/orders")
def admin_orders(request: Request, status: str = "", db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("orders.view_all",))
    if deny:
        return deny
    orders = order_service.list_orders(db, user, status or None)
    return render_page(
        request,
        "admin/orders.html",
        user=user,
        orders=orders,
        current_status=status,
        statuses=ORDER_STATUSES,
        query_error=None,
    )


@router.get("/admin/queue")
def admin_queue(request: Request, day: str = "", db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("orders.assign",))
    if deny:
        return deny
    selected_day = _parse_day(day)
    masters = schedule_service.masters_for_day(db, selected_day)
    free_exists = any(item["free"] for item in masters)
    orders = order_service.list_orders(db, user)
    queue = [o for o in orders if o.status in ("Новый", "Нераспределён")]
    queue.sort(key=lambda item: item.created_date)
    return render_page(
        request,
        "admin/queue.html",
        user=user,
        queue=queue,
        masters=masters,
        day=selected_day,
        free_exists=free_exists,
        shift_minutes=settings.shift_minutes,
    )


@router.post("/admin/orders/{order_id}/assign")
def admin_assign_order(
    order_id: int,
    request: Request,
    master_id: str = Form(""),
    day: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("orders.assign",))
    if deny:
        return deny
    selected_day = _parse_day(day)
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    try:
        master = auth_service.load_user(db, int(master_id))
        if master is None:
            raise DomainError("Мастер не найден.")
        order_service.assign_master(db, order, master, user, selected_day, check_load=True)
        db.commit()
    except (ValueError, DomainError) as exc:
        db.rollback()
        message = str(exc) if isinstance(exc, DomainError) else "Выберите мастера."
        return redirect_with("/admin/queue", error=message, day=selected_day.isoformat())
    return redirect_with(
        f"/admin/orders/{order.id}",
        msg=f"Заказ №{order.id} назначен мастеру {order.master.full_name if order.master else ''} на {selected_day.strftime('%d.%m.%Y')}.",
    )


@router.get("/admin/orders/{order_id}")
def admin_order_page(order_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("orders.view_all",))
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    active = order.status not in ("Закрыт", "Отменён")
    return render_page(
        request,
        "admin/order.html",
        user=user,
        order=order,
        active=active,
        can_close=auth_service.has_access(user, "orders.close"),
        can_cancel=auth_service.has_access(user, "orders.cancel"),
        can_assign=auth_service.has_access(user, "orders.assign"),
    )


@router.post("/admin/orders/{order_id}/pay")
def admin_pay_order(order_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("orders.close",))
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    try:
        order_service.mark_paid(db, order, user)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with(f"/admin/orders/{order.id}", error=str(exc))
    return redirect_with(f"/admin/orders/{order.id}", msg="Оплата зафиксирована. Заказ можно закрыть.")


@router.post("/admin/orders/{order_id}/close")
def admin_close_order(order_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("orders.close",))
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    try:
        order_service.close_order(db, order, user)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with(f"/admin/orders/{order.id}", error=str(exc))
    return redirect_with(f"/admin/orders/{order.id}", msg="Заказ закрыт.")


@router.post("/admin/orders/{order_id}/cancel")
def admin_cancel_order(order_id: int, request: Request, reason: str = Form(""), db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("orders.cancel",))
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    try:
        order_service.cancel_order(db, order, user, reason)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with(f"/admin/orders/{order.id}", error=str(exc))
    return redirect_with(f"/admin/orders/{order.id}", msg="Заказ отменён.")


@router.get("/admin/orders/{order_id}/print")
def admin_print_order(order_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("orders.view_all",))
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    return render_page(request, "admin/print_order.html", user=user, order=order)


# ---------------------------------------------------------------------------
# Клиент: К2–К5
# ---------------------------------------------------------------------------


@router.get("/client")
def client_dashboard(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=CLIENT_ROLES)
    if deny:
        return deny
    orders = order_service.list_orders(db, user)
    active = [o for o in orders if o.status not in ("Закрыт", "Отменён")]
    history = [o for o in orders if o.status in ("Закрыт", "Отменён")]
    return render_page(request, "client/dashboard.html", user=user, active=active, history=history)


@router.get("/client/orders/{order_id}")
def client_order_page(order_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=CLIENT_ROLES)
    if deny:
        return deny
    order, error_response = _order_or_error(db, order_id, user, request)
    if error_response:
        return error_response
    return render_page(request, "client/order.html", user=user, order=order)


@router.get("/client/notifications")
def client_notifications(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=CLIENT_ROLES)
    if deny:
        return deny
    notifications = notification_service.list_for_user(db, user.id)
    return render_page(request, "client/notifications.html", user=user, notifications=notifications)


@router.post("/client/notifications")
def client_notifications_update(
    request: Request,
    notify_email: str | None = Form(None),
    notify_lk: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=CLIENT_ROLES)
    if deny:
        return deny
    notification_service.update_settings(db, user, bool(notify_email), bool(notify_lk))
    db.commit()
    return redirect_with("/client/notifications", msg="Настройки уведомлений сохранены.")


# ---------------------------------------------------------------------------
# Справочники работ и запчастей (просмотр мастером, правка администратором)
# ---------------------------------------------------------------------------


@router.get("/catalog")
def catalog_page(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(
        request,
        db,
        roles=("Мастер", "Администратор", "Руководитель"),
        perms=("catalog.view", "catalog.manage"),
    )
    if deny:
        return deny
    works = list(db.scalars(select(Work).order_by(Work.title)).all())
    parts = list(db.scalars(select(SparePart).order_by(SparePart.title)).all())
    can_manage = auth_service.has_access(user, "catalog.manage")
    return render_page(request, "catalog.html", user=user, works=works, parts=parts, can_manage=can_manage)


def _catalog_work_form(title: str, norm_time: str, price: str) -> CatalogWorkIn:
    return CatalogWorkIn(title=title.strip(), norm_time=norm_time, price=price)


def _catalog_part_form(article: str, title: str, price: str) -> CatalogPartIn:
    return CatalogPartIn(article=article.strip(), title=title.strip(), price=price)


@router.post("/catalog/works")
def catalog_add_work(
    request: Request,
    title: str = Form(""),
    norm_time: str = Form(""),
    price: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("catalog.manage",))
    if deny:
        return deny
    try:
        data = _catalog_work_form(title, norm_time, price)
        if not data.title:
            raise ValueError
        db.add(Work(title=data.title, norm_time=data.norm_time, price=data.price))
        db.commit()
    except (ValidationError, ValueError):
        db.rollback()
        return redirect_with("/catalog", error="Укажите название работы, норматив (целое число > 0) и цену (>= 0).")
    return redirect_with("/catalog", msg="Работа добавлена в справочник.")


@router.post("/catalog/works/{work_id}")
def catalog_update_work(
    work_id: int,
    request: Request,
    title: str = Form(""),
    norm_time: str = Form(""),
    price: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("catalog.manage",))
    if deny:
        return deny
    work = db.get(Work, work_id)
    if work is None:
        return redirect_with("/catalog", error="Работа не найдена.")
    try:
        data = _catalog_work_form(title, norm_time, price)
        if not data.title:
            raise ValueError
        work.title = data.title
        work.norm_time = data.norm_time
        work.price = data.price
        db.commit()
    except (ValidationError, ValueError):
        db.rollback()
        return redirect_with("/catalog", error="Укажите название работы, норматив (целое число > 0) и цену (>= 0).")
    return redirect_with("/catalog", msg="Работа обновлена.")


@router.post("/catalog/parts")
def catalog_add_part(
    request: Request,
    article: str = Form(""),
    title: str = Form(""),
    price: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("catalog.manage",))
    if deny:
        return deny
    try:
        data = _catalog_part_form(article, title, price)
        if not data.article or not data.title:
            raise ValueError
        if db.scalar(select(SparePart).where(SparePart.article == data.article)):
            raise DomainError("Запчасть с таким артикулом уже есть в справочнике.")
        db.add(SparePart(article=data.article, title=data.title, price=data.price))
        db.commit()
    except (ValidationError, ValueError):
        db.rollback()
        return redirect_with("/catalog", error="Укажите артикул, название и цену (>= 0).")
    except DomainError as exc:
        db.rollback()
        return redirect_with("/catalog", error=str(exc))
    return redirect_with("/catalog", msg="Запчасть добавлена в справочник.")


@router.post("/catalog/parts/{part_id}")
def catalog_update_part(
    part_id: int,
    request: Request,
    article: str = Form(""),
    title: str = Form(""),
    price: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("catalog.manage",))
    if deny:
        return deny
    part = db.get(SparePart, part_id)
    if part is None:
        return redirect_with("/catalog", error="Запчасть не найдена.")
    try:
        data = _catalog_part_form(article, title, price)
        if not data.article or not data.title:
            raise ValueError
        duplicate = db.scalar(select(SparePart).where(SparePart.article == data.article, SparePart.id != part.id))
        if duplicate:
            raise DomainError("Запчасть с таким артикулом уже есть в справочнике.")
        part.article = data.article
        part.title = data.title
        part.price = data.price
        db.commit()
    except (ValidationError, ValueError):
        db.rollback()
        return redirect_with("/catalog", error="Укажите артикул, название и цену (>= 0).")
    except DomainError as exc:
        db.rollback()
        return redirect_with("/catalog", error=str(exc))
    return redirect_with("/catalog", msg="Запчасть обновлена.")
