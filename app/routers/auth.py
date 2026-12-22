import logging
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.db import get_db
from app.services import DomainError, auth_service, notification_service

logger = logging.getLogger("automaster")
router = APIRouter()

templates = Jinja2Templates(directory=str(Path(BASE_DIR) / "app" / "templates"))


def role_home(user) -> str:
    role = user.role.name if user and user.role else ""
    if role == "Клиент":
        return "/client"
    if role == "Мастер":
        return "/master"
    if role in ("Администратор", "Руководитель"):
        return "/admin"
    return "/"


def get_current_user(request: Request, db: Session):
    try:
        user_id = request.session.get("user_id")
    except AssertionError:
        return None
    if not user_id:
        return None
    try:
        user = auth_service.load_user(db, int(user_id))
    except (TypeError, ValueError):
        request.session.clear()
        return None
    if not auth_service.is_active_account(user):
        request.session.clear()
        return None
    return user


def render_page(request: Request, template_name: str, user=None, status_code: int = 200, **context):
    context.setdefault("user", user)
    return templates.TemplateResponse(request, template_name, context, status_code=status_code)


def render_error(request: Request, status_code: int, message: str, user=None):
    return render_page(
        request,
        "error.html",
        user=user,
        status_code=status_code,
        error_message=message,
        error_code=status_code,
    )


def redirect_with(url: str, msg: str | None = None, error: str | None = None, **params) -> RedirectResponse:
    query = {key: value for key, value in params.items() if value not in (None, "")}
    if msg:
        query["msg"] = msg
    if error:
        query["error"] = error
    if query:
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}{urlencode(query)}"
    return RedirectResponse(url, status_code=303)


def guard(request: Request, db: Session, roles: tuple[str, ...] | None = None, perms: tuple[str, ...] | None = None):
    user = get_current_user(request, db)
    if user is None:
        target = request.url.path
        if request.url.query:
            target = f"{target}?{request.url.query}"
        return None, RedirectResponse(f"/login?next={quote(target, safe='/?=&')}", status_code=303)
    if roles and user.role.name not in roles:
        return None, render_error(request, 403, "Недостаточно прав для открытия этого раздела.", user)
    if perms and not any(auth_service.has_access(user, action) for action in perms):
        return None, render_error(request, 403, "Недостаточно прав для открытия этого раздела.", user)
    return user, None


def _safe_next(value: str | None) -> str | None:
    if value and value.startswith("/") and not value.startswith("//"):
        return value
    return None


@router.get("/login")
def login_page(request: Request, next: str | None = None, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is not None:
        return RedirectResponse(role_home(user), status_code=303)
    return render_page(
        request,
        "login.html",
        login_value=request.query_params.get("login", ""),
        next_url=_safe_next(next) or "",
    )


@router.post("/login")
def login_submit(
    request: Request,
    login: str = Form(""),
    password: str = Form(""),
    next: str = Form(""),
    db: Session = Depends(get_db),
):
    try:
        user = auth_service.authenticate(db, login, password)
    except DomainError as exc:
        return render_page(
            request,
            "login.html",
            error=str(exc),
            login_value=login,
            next_url=_safe_next(next) or "",
            status_code=400,
        )
    request.session.clear()
    request.session["user_id"] = user.id
    target = _safe_next(next) or role_home(user)
    return RedirectResponse(target, status_code=303)


@router.get("/register")
def register_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is not None:
        return RedirectResponse(role_home(user), status_code=303)
    return render_page(request, "register.html")


@router.post("/register")
def register_submit(
    request: Request,
    phone: str = Form(""),
    email: str = Form(""),
    full_name: str = Form(""),
    password: str = Form(""),
    password2: str = Form(""),
    consent: str | None = Form(None),
    db: Session = Depends(get_db),
):
    values = {"phone": phone, "email": email, "full_name": full_name}
    if not consent:
        return render_page(
            request, "register.html", error="Подтвердите согласие на обработку персональных данных.", values=values, status_code=400
        )
    if password != password2:
        return render_page(request, "register.html", error="Пароли не совпадают.", values=values, status_code=400)
    try:
        # Публичная регистрация всегда создаёт только роль «Клиент».
        user = auth_service.register_client(db, phone, email, password, True, full_name)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return render_page(request, "register.html", error=str(exc), values=values, status_code=400)
    logger.info("Зарегистрирован клиент user_id=%s", user.id)
    return redirect_with(
        "/login",
        msg="Регистрация завершена. Войдите, используя телефон или email.",
        login=phone.strip(),
    )


@router.get("/recovery")
def recovery_page(request: Request):
    return render_page(request, "recovery.html")


@router.post("/recovery")
def recovery_submit(request: Request, email: str = Form(""), db: Session = Depends(get_db)):
    found = auth_service.request_recovery(db, email)
    if found is not None:
        user, token = found
        reset_url = f"{str(request.base_url).rstrip('/')}/reset-password?token={quote(token)}"
        message = (
            f"Восстановление доступа в «АвтоМастер». Для смены пароля перейдите по ссылке: {reset_url}"
        )
        notification_service.notify(db, user, message, ("email",))
        db.commit()
        if not settings.smtp_host:
            logger.warning("SMTP не настроен. Ссылка восстановления для %s: %s", user.email, reset_url)
    return redirect_with(
        "/login",
        msg="Если email зарегистрирован, на него отправлена ссылка для смены пароля.",
    )


@router.get("/reset-password")
def reset_password_page(request: Request, token: str = ""):
    return render_page(request, "reset_password.html", token=token)


@router.post("/reset-password")
def reset_password_submit(
    request: Request,
    token: str = Form(""),
    password: str = Form(""),
    password2: str = Form(""),
    db: Session = Depends(get_db),
):
    if password != password2:
        return render_page(request, "reset_password.html", token=token, error="Пароли не совпадают.", status_code=400)
    try:
        auth_service.confirm_recovery(db, token, password)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return render_page(request, "reset_password.html", token=token, error=str(exc), status_code=400)
    return redirect_with("/login", msg="Пароль изменён. Войдите с новым паролем.")


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return redirect_with("/login", msg="Вы вышли из системы.")


@router.get("/profile")
def profile_page(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db)
    if deny:
        return deny
    return render_page(request, "profile.html", user=user)


@router.post("/profile/password")
def profile_password(
    request: Request,
    old_password: str = Form(""),
    new_password: str = Form(""),
    new_password2: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db)
    if deny:
        return deny
    if new_password != new_password2:
        return render_page(request, "profile.html", user=user, error="Новые пароли не совпадают.", status_code=400)
    try:
        auth_service.change_password(db, user, old_password, new_password)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return render_page(request, "profile.html", user=user, error=str(exc), status_code=400)
    return redirect_with("/profile", msg="Пароль изменён.")


@router.post("/profile/notifications")
def profile_notifications(
    request: Request,
    notify_email: str | None = Form(None),
    notify_lk: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db)
    if deny:
        return deny
    notification_service.update_settings(db, user, bool(notify_email), bool(notify_lk))
    db.commit()
    return redirect_with("/profile", msg="Настройки уведомлений сохранены.")
