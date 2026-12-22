import hashlib
import hmac
import os
import time

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models import ROLE_PERMISSIONS, Client, Order, Role, Schedule, StatusHistory, User
from app.services import DomainError

ITERATIONS = 120000
STAFF_ROLES = ("Администратор", "Мастер", "Руководитель")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, iterations, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def role_by_name(db: Session, name: str):
    role = db.scalar(select(Role).where(Role.name == name))
    if role is None:
        raise DomainError("Роль не найдена.")
    return role


def find_user(db: Session, login: str) -> User | None:
    value = login.strip()
    return db.scalar(
        select(User)
        .options(selectinload(User.role))
        .where(or_(User.login == value, User.email == value, User.phone == value))
    )


def authenticate(db: Session, login: str, password: str) -> User:
    user = find_user(db, login)
    if user is None or not verify_password(password, user.password_hash):
        raise DomainError("Неверный логин или пароль.")
    if user.lifecycle != "Активен" or not user.is_active:
        raise DomainError("Учётная запись заблокирована или недоступна.")
    return user


def is_active_account(user: User | None) -> bool:
    return bool(user is not None and user.is_active and user.lifecycle == "Активен")


def has_access(user: User, action: str) -> bool:
    if not is_active_account(user):
        return False
    return action in (user.role.permissions or [])


def require_access(user: User | None, action: str) -> User:
    if user is None:
        raise DomainError("Требуется вход в систему.", 401)
    if not has_access(user, action):
        raise DomainError("Недостаточно прав.", 403)
    return user


def _password_ok(password: str) -> None:
    if not password or len(password) < 6:
        raise DomainError("Пароль должен содержать не меньше 6 символов.")


def _unique_contacts(db: Session, phone: str, email: str | None, login: str, exclude_id: int | None = None) -> None:
    conditions = [User.login == login, User.phone == phone]
    if email:
        conditions.append(User.email == email)
    stmt = select(User).where(or_(*conditions))
    if exclude_id:
        stmt = stmt.where(User.id != exclude_id)
    if db.scalar(stmt):
        raise DomainError("Телефон, email или логин уже используются.")


def register_client(db: Session, phone: str, email: str, password: str, consent: bool, full_name: str = "") -> User:
    if not consent:
        raise DomainError("Нужно согласие на обработку персональных данных.")
    phone = phone.strip()
    email = email.strip().lower()
    if not phone or not email:
        raise DomainError("Укажите телефон и email.")
    _password_ok(password)
    _unique_contacts(db, phone, email, phone)
    user = User(
        login=phone,
        password_hash=hash_password(password),
        full_name=full_name.strip(),
        email=email,
        phone=phone,
        role_id=role_by_name(db, "Клиент").id,
        is_active=True,
        lifecycle="Активен",
    )
    db.add(user)
    db.flush()
    db.add(Client(user_id=user.id))
    db.flush()
    return user


def change_password(db: Session, user: User, old_password: str, new_password: str) -> None:
    if not verify_password(old_password, user.password_hash):
        raise DomainError("Текущий пароль указан неверно.")
    _password_ok(new_password)
    user.password_hash = hash_password(new_password)
    db.flush()


def make_reset_token(user_id: int) -> str:
    expires = int(time.time()) + 3600
    payload = f"{user_id}.{expires}"
    signature = hmac.new(settings.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def read_reset_token(token: str) -> int:
    try:
        user_id_text, expires_text, signature = token.split(".")
        payload = f"{user_id_text}.{expires_text}"
        expected = hmac.new(settings.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        if int(expires_text) < int(time.time()):
            raise DomainError("Ссылка восстановления устарела.")
        return int(user_id_text)
    except DomainError:
        raise
    except (ValueError, TypeError):
        raise DomainError("Ссылка восстановления недействительна.")


def request_recovery(db: Session, email: str) -> tuple[User, str] | None:
    email = email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or user.lifecycle != "Активен" or not user.is_active:
        return None
    return user, make_reset_token(user.id)


def confirm_recovery(db: Session, token: str, new_password: str) -> User:
    user = db.get(User, read_reset_token(token))
    if user is None or user.lifecycle != "Активен" or not user.is_active:
        raise DomainError("Учётная запись недоступна.")
    _password_ok(new_password)
    user.password_hash = hash_password(new_password)
    db.flush()
    return user


def list_staff(db: Session) -> list[User]:
    return list(
        db.scalars(
            select(User)
            .join(User.role)
            .options(selectinload(User.role))
            .where(User.role.has(Role.name.in_(STAFF_ROLES)))
            .order_by(User.full_name)
        ).all()
    )


def create_staff(db: Session, full_name: str, phone: str, email: str, password: str, role_name: str) -> User:
    if role_name not in STAFF_ROLES:
        raise DomainError("Сотруднику можно назначить только роль администратора, мастера или руководителя.")
    phone = phone.strip()
    email = email.strip().lower()
    if not full_name.strip() or not phone or not email:
        raise DomainError("Укажите ФИО, телефон и email.")
    _password_ok(password)
    _unique_contacts(db, phone, email, email)
    user = User(
        login=email,
        password_hash=hash_password(password),
        full_name=full_name.strip(),
        email=email,
        phone=phone,
        role_id=role_by_name(db, role_name).id,
        is_active=True,
        lifecycle="Активен",
    )
    db.add(user)
    db.flush()
    return user


def update_staff(db: Session, user: User, full_name: str, phone: str, email: str, role_name: str, password: str | None) -> User:
    if user.role.name == "Клиент":
        raise DomainError("Клиент не редактируется в разделе персонала.")
    if role_name not in STAFF_ROLES:
        raise DomainError("Недопустимая роль сотрудника.")
    phone = phone.strip()
    email = email.strip().lower()
    _unique_contacts(db, phone, email, email, exclude_id=user.id)
    user.full_name = full_name.strip()
    user.phone = phone
    user.email = email
    user.login = email
    user.role = role_by_name(db, role_name)
    if password:
        _password_ok(password)
        user.password_hash = hash_password(password)
    db.flush()
    return user


def block_user(db: Session, user: User) -> User:
    if user.lifecycle == "Удалён":
        raise DomainError("Удалённую учётную запись нельзя заблокировать.")
    user.is_active = False
    user.lifecycle = "Заблокирован"
    db.flush()
    return user


def unblock_user(db: Session, user: User) -> User:
    if user.lifecycle == "Удалён":
        raise DomainError("Удалённую учётную запись нельзя разблокировать.")
    user.is_active = True
    user.lifecycle = "Активен"
    db.flush()
    return user


def delete_user(db: Session, user: User) -> str:
    if user.role.name == "Клиент":
        raise DomainError("Клиентские учётные записи в этом разделе не удаляются.")
    linked = db.scalar(select(func.count()).select_from(Order).where(Order.master_id == user.id)) or 0
    linked += db.scalar(select(func.count()).select_from(StatusHistory).where(StatusHistory.changed_by_id == user.id)) or 0
    linked += db.scalar(select(func.count()).select_from(Schedule).where(Schedule.master_id == user.id)) or 0
    if linked:
        user.is_active = False
        user.lifecycle = "Удалён"
        db.flush()
        return "Учётная запись переведена в состояние «Удалён»: она уже есть в заказах, поэтому строка сохранена, вход закрыт."
    db.delete(user)
    db.flush()
    return "Учётная запись удалена."


def user_out(user: User) -> dict:
    return {
        "id": user.id,
        "login": user.login,
        "full_name": user.full_name,
        "email": user.email,
        "phone": user.phone,
        "role": user.role.name,
        "is_active": user.is_active,
        "lifecycle": user.lifecycle,
    }


def load_user(db: Session, user_id: int | None) -> User | None:
    if not user_id:
        return None
    return db.scalar(select(User).options(selectinload(User.role)).where(User.id == user_id))
