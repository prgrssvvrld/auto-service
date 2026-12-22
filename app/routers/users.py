from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.routers.auth import guard, redirect_with, render_page
from app.services import DomainError, auth_service

router = APIRouter()
DIRECTOR_ROLES = ("Руководитель",)


def _staff_target(db: Session, user_id: int):
    target = auth_service.load_user(db, user_id)
    if target is None or target.role.name not in auth_service.STAFF_ROLES:
        return None
    return target


@router.get("/staff")
def staff_page(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("users.manage",))
    if deny:
        return deny
    staff = auth_service.list_staff(db)
    return render_page(request, "staff.html", user=user, staff=staff, staff_roles=auth_service.STAFF_ROLES)


@router.post("/staff")
def staff_create(
    request: Request,
    full_name: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    role_name: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("users.manage",))
    if deny:
        return deny
    try:
        created = auth_service.create_staff(db, full_name, phone, email, password, role_name)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with("/staff", error=str(exc))
    return redirect_with("/staff", msg=f"Сотрудник {created.full_name} создан с ролью «{created.role.name}».")


@router.post("/staff/{user_id}")
def staff_update(
    user_id: int,
    request: Request,
    full_name: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    role_name: str = Form(""),
    password: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("users.manage",))
    if deny:
        return deny
    target = _staff_target(db, user_id)
    if target is None:
        return redirect_with("/staff", error="Сотрудник не найден.")
    try:
        auth_service.update_staff(
            db, target, full_name, phone, email, role_name, password.strip() or None
        )
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with("/staff", error=str(exc))
    return redirect_with("/staff", msg="Данные сотрудника сохранены.")


@router.post("/staff/{user_id}/block")
def staff_block(user_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("users.manage",))
    if deny:
        return deny
    if user_id == user.id:
        return redirect_with("/staff", error="Нельзя заблокировать собственную учётную запись.")
    target = _staff_target(db, user_id)
    if target is None:
        return redirect_with("/staff", error="Сотрудник не найден.")
    try:
        auth_service.block_user(db, target)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with("/staff", error=str(exc))
    return redirect_with("/staff", msg=f"Учётная запись {target.full_name} заблокирована.")


@router.post("/staff/{user_id}/unblock")
def staff_unblock(user_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("users.manage",))
    if deny:
        return deny
    target = _staff_target(db, user_id)
    if target is None:
        return redirect_with("/staff", error="Сотрудник не найден.")
    try:
        auth_service.unblock_user(db, target)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with("/staff", error=str(exc))
    return redirect_with("/staff", msg=f"Учётная запись {target.full_name} разблокирована.")


@router.post("/staff/{user_id}/delete")
def staff_delete(user_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("users.manage",))
    if deny:
        return deny
    if user_id == user.id:
        return redirect_with("/staff", error="Нельзя удалить собственную учётную запись.")
    target = _staff_target(db, user_id)
    if target is None:
        return redirect_with("/staff", error="Сотрудник не найден.")
    try:
        message = auth_service.delete_user(db, target)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return redirect_with("/staff", error=str(exc))
    return redirect_with("/staff", msg=message)
