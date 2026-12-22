import pytest
from sqlalchemy import select

from app.models import Client, User, Work
from app.services import DomainError, auth_service, order_service


def test_demo_users_authenticate(db):
    for login, password, role in [
        ("admin@automaster.local", "Admin123", "Администратор"),
        ("master@automaster.local", "Master123", "Мастер"),
        ("+79001234567", "Client123", "Клиент"),
        ("client@automaster.local", "Client123", "Клиент"),
        ("director@automaster.local", "Director123", "Руководитель"),
    ]:
        user = auth_service.authenticate(db, login, password)
        assert user.role.name == role
        assert user.lifecycle == "Активен"
        assert user.is_active is True
        assert auth_service.is_active_account(user)
    with pytest.raises(DomainError):
        auth_service.authenticate(db, "admin@automaster.local", "wrong")


def test_user_lifecycle_block_unblock_delete(db):
    master = auth_service.find_user(db, "master@automaster.local")
    assert auth_service.has_access(master, "orders.create")

    auth_service.block_user(db, master)
    db.commit()
    assert master.is_active is False
    assert master.lifecycle == "Заблокирован"
    assert not auth_service.has_access(master, "orders.create")
    with pytest.raises(DomainError):
        auth_service.authenticate(db, "master@automaster.local", "Master123")

    auth_service.unblock_user(db, master)
    db.commit()
    assert master.is_active is True
    assert master.lifecycle == "Активен"
    assert auth_service.authenticate(db, "master@automaster.local", "Master123").id == master.id

    # Удаление сотрудника без связей удаляет строку
    temp = auth_service.create_staff(db, "Временный Мастер", "+79007770000", "temp@automaster.local", "Temp123", "Мастер")
    db.commit()
    temp_id = temp.id
    auth_service.delete_user(db, temp)
    db.commit()
    assert db.get(User, temp_id) is None

    # Удаление сотрудника со связанными заказами переводит в «Удалён»
    master = auth_service.find_user(db, "master@automaster.local")
    work = db.scalars(select(Work)).first()
    order, _ = order_service.create_order(db, master, "А123ВС77", [(work.id, 1)], "self", None)
    db.commit()
    message = auth_service.delete_user(db, master)
    db.commit()
    assert "Удалён" in master.lifecycle
    assert master.is_active is False
    assert "Удалён" in message
    with pytest.raises(DomainError):
        auth_service.unblock_user(db, master)
    with pytest.raises(DomainError):
        auth_service.block_user(db, master)
    # Заказ сохранился
    assert order.id is not None and db.get(User, master.id).lifecycle == "Удалён"


def test_register_client_only_and_consent(db):
    with pytest.raises(DomainError):
        auth_service.register_client(db, "+79001110000", "a@example.ru", "Pass123", False, "Без согласия")
    user = auth_service.register_client(db, "+79001110000", "A@Example.RU", "Pass123", True, "Новый Клиент")
    db.commit()
    assert user.role.name == "Клиент"
    assert user.login == "+79001110000"
    assert user.email == "a@example.ru"
    assert user.lifecycle == "Активен"
    profile = db.scalar(select(Client).where(Client.user_id == user.id))
    assert profile is not None
    with pytest.raises(DomainError):
        auth_service.register_client(db, "+79001110000", "b@example.ru", "Pass123", True)
    with pytest.raises(DomainError):
        auth_service.register_client(db, "+79001110001", "a@example.ru", "Pass123", True)
    with pytest.raises(DomainError):
        auth_service.register_client(db, "+79001110002", "c@example.ru", "123", True)


def test_staff_management(db):
    with pytest.raises(DomainError):
        auth_service.create_staff(db, "Нельзя", "+79002220000", "x@example.ru", "Pass123", "Клиент")
    staff = auth_service.create_staff(db, "Новый Мастер", "+79002220000", "m2@example.ru", "Pass123", "Мастер")
    db.commit()
    assert staff.role.name == "Мастер"
    assert staff.login == "m2@example.ru"
    auth_service.update_staff(db, staff, "Мастер Обновлённый", "+79002220001", "m2new@example.ru", "Администратор", "NewPass123")
    db.commit()
    assert staff.role.name == "Администратор"
    assert staff.full_name == "Мастер Обновлённый"
    assert staff.login == "m2new@example.ru"
    assert auth_service.authenticate(db, "m2new@example.ru", "NewPass123").id == staff.id
    # Нельзя дублировать контакты
    with pytest.raises(DomainError):
        auth_service.update_staff(db, staff, "X", "+79001000001", "m2new@example.ru", "Мастер", None)
    # Обновление пароля и роли
    auth_service.update_staff(db, staff, "Мастер Обновлённый", "+79002220001", "m2new@example.ru", "Мастер", "Another123")
    db.commit()
    assert staff.role.name == "Мастер"
    assert auth_service.authenticate(db, "m2new@example.ru", "Another123").id == staff.id
    names = [item.full_name for item in auth_service.list_staff(db)]
    assert "Мастер Обновлённый" in names
    assert all(item.role.name != "Клиент" for item in auth_service.list_staff(db))


def test_password_hashes_are_salted(db):
    u1 = auth_service.register_client(db, "+79003330001", "s1@example.ru", "SamePass1", True)
    u2 = auth_service.register_client(db, "+79003330002", "s2@example.ru", "SamePass1", True)
    db.commit()
    assert u1.password_hash != u2.password_hash
    assert "SamePass1" not in u1.password_hash
    assert auth_service.verify_password("SamePass1", u1.password_hash)
    assert not auth_service.verify_password("SamePass1", u2.password_hash[:-1] + ("0" if u2.password_hash[-1] != "0" else "1"))


def test_recovery_token_lifecycle(db):
    user = auth_service.find_user(db, "+79001234567")
    token = auth_service.make_reset_token(user.id)
    auth_service.confirm_recovery(db, token, "NewClient123")
    db.commit()
    assert auth_service.authenticate(db, "+79001234567", "NewClient123").id == user.id
    with pytest.raises(DomainError):
        auth_service.confirm_recovery(db, "bad.token.value", "Whatever123")
    with pytest.raises(DomainError):
        auth_service.change_password(db, user, "WrongOld", "Whatever123")

def test_sql_init_has_only_allowed_notification_channels():
    import io
    from pathlib import Path

    from app.models import NOTIFY_CHANNELS

    init_sql = io.open(Path(__file__).resolve().parent.parent / "sql" / "init.sql", encoding="utf-8").read()
    assert "notifications_channel_chk CHECK (channel IN ('email', 'ЛК'))" in init_sql
    assert "notify_email BOOLEAN NOT NULL DEFAULT TRUE" in init_sql
    assert "notify_lk BOOLEAN NOT NULL DEFAULT TRUE" in init_sql
    assert set(NOTIFY_CHANNELS) == {"email", "ЛК"}


def test_sql_seed_hashes_match_demo_passwords():
    import io
    import re
    from pathlib import Path

    seed = io.open(Path(__file__).resolve().parent.parent / "sql" / "seed.sql", encoding="utf-8").read()
    rows = re.findall(
        r"\(\s*'([^']+)',\s*'(pbkdf2_sha256\$[^']+)',\s*'[^']*',\s*'[^']*',\s*'[^']*',\s*'([^']+)'\s*\)",
        seed,
    )
    passwords = {
        "admin@automaster.local": "Admin123",
        "master@automaster.local": "Master123",
        "+79001234567": "Client123",
        "director@automaster.local": "Director123",
    }
    found = {login: (h, role) for login, h, role in rows if login in passwords}
    assert set(found) == set(passwords)
    for login, (stored, role) in found.items():
        assert auth_service.verify_password(passwords[login], stored), f"Битый хеш в sql/seed.sql для {login}"
