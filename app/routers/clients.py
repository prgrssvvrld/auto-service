from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db import get_db
from app.models import Car, Client, Order
from app.routers.auth import guard, redirect_with, render_error, render_page
from app.services import DomainError, order_service

router = APIRouter()
ADMIN_ROLES = ("Администратор", "Руководитель")


def _client_or_error(db: Session, client_id: int, request: Request, user):
    client = db.scalar(
        select(Client)
        .options(
            selectinload(Client.user),
            selectinload(Client.cars),
            selectinload(Client.orders).selectinload(Order.car),
            selectinload(Client.orders).selectinload(Order.master),
        )
        .where(Client.id == client_id)
    )
    if client is None:
        return None, render_error(request, 404, "Клиент не найден.", user)
    return client, None


def _client_simple(db: Session, client_id: int) -> Client | None:
    return db.scalar(select(Client).options(selectinload(Client.user)).where(Client.id == client_id))


@router.get("/clients")
def clients_list(request: Request, q: str = "", db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("clients.manage",))
    if deny:
        return deny
    clients = order_service.search_clients(db, q)
    clients.sort(key=lambda item: (item.user.full_name or item.user.login).lower())
    return render_page(request, "clients/list.html", user=user, clients=clients, q=q)


@router.post("/clients")
def clients_create(
    request: Request,
    full_name: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("clients.manage",))
    if deny:
        return deny
    try:
        client, generated = order_service.create_client_bundle(
            db, full_name, phone, email.strip() or None, password.strip() or None
        )
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with("/clients", error=str(exc))
    message = "Клиент создан."
    if generated:
        message += f" Пароль для входа: {generated}"
    return redirect_with(f"/clients/{client.id}", msg=message)


@router.get("/clients/{client_id}")
def client_detail(client_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("clients.manage",))
    if deny:
        return deny
    client, error_response = _client_or_error(db, client_id, request, user)
    if error_response:
        return error_response
    orders = sorted(client.orders, key=lambda item: item.created_date, reverse=True)
    return render_page(request, "clients/detail.html", user=user, client=client, orders=orders)


@router.post("/clients/{client_id}")
def client_update(
    client_id: int,
    request: Request,
    full_name: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("clients.manage",))
    if deny:
        return deny
    client = _client_simple(db, client_id)
    if client is None:
        return render_error(request, 404, "Клиент не найден.", user)
    try:
        order_service.update_client(db, client, full_name, phone, email)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with(f"/clients/{client_id}", error=str(exc))
    return redirect_with(f"/clients/{client_id}", msg="Данные клиента сохранены.")


@router.post("/clients/{client_id}/cars")
def client_add_car(
    client_id: int,
    request: Request,
    state_number: str = Form(""),
    brand: str = Form(""),
    model: str = Form(""),
    mileage: str = Form("0"),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("clients.manage",))
    if deny:
        return deny
    client = _client_simple(db, client_id)
    if client is None:
        return render_error(request, 404, "Клиент не найден.", user)
    try:
        mileage_value = int(mileage or 0)
        order_service.add_car(db, client, state_number, brand, model, mileage_value)
        db.commit()
    except ValueError:
        db.rollback()
        return redirect_with(f"/clients/{client_id}", error="Пробег должен быть целым числом.")
    except DomainError as exc:
        db.rollback()
        return redirect_with(f"/clients/{client_id}", error=str(exc))
    return redirect_with(f"/clients/{client_id}", msg="Автомобиль добавлен.")


@router.post("/clients/{client_id}/cars/{car_id}")
def client_update_car(
    client_id: int,
    car_id: int,
    request: Request,
    state_number: str = Form(""),
    brand: str = Form(""),
    model: str = Form(""),
    mileage: str = Form("0"),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("clients.manage",))
    if deny:
        return deny
    car = db.get(Car, car_id)
    if car is None or car.owner_id != client_id:
        return render_error(request, 404, "Автомобиль клиента не найден.", user)
    try:
        mileage_value = int(mileage or 0)
        order_service.update_car(db, car, state_number, brand, model, mileage_value)
        db.commit()
    except ValueError:
        db.rollback()
        return redirect_with(f"/clients/{client_id}", error="Пробег должен быть целым числом.")
    except DomainError as exc:
        db.rollback()
        return redirect_with(f"/clients/{client_id}", error=str(exc))
    return redirect_with(f"/clients/{client_id}", msg="Данные автомобиля сохранены.")


@router.post("/clients/{client_id}/cars/{car_id}/retire")
def client_retire_car(client_id: int, car_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=ADMIN_ROLES, perms=("clients.manage",))
    if deny:
        return deny
    car = db.get(Car, car_id)
    if car is None or car.owner_id != client_id:
        return render_error(request, 404, "Автомобиль клиента не найден.", user)
    try:
        order_service.retire_car(db, car)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with(f"/clients/{client_id}", error=str(exc))
    return redirect_with(f"/clients/{client_id}", msg="Автомобиль снят с учёта.")
