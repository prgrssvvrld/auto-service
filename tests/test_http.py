from sqlalchemy import select

from app.models import Car, Client, Order, Report, Role, SparePart, User, Work
from app.timeutils import today_local
from tests.conftest import login


def _order_id_from(resp) -> int:
    location = resp.headers["location"]
    # /master/orders/12?msg=...
    path = location.split("?")[0]
    return int(path.rstrip("/").split("/")[-1])


def test_public_pages_without_help_functionality(client):
    for path in ["/", "/login", "/register", "/recovery", "/privacy", "/terms", "/health"]:
        resp = client.get(path)
        assert resp.status_code == 200, path
    home = client.get("/")
    assert "АвтоМастер" in home.text
    assert "Политика конфиденциальности" in home.text
    assert "Пользовательское соглашение" in home.text
    assert "©" in home.text
    # Минималистичная главная: только приветственный блок, без разделов о ролях и жизненном цикле
    assert "Что закрывает система" not in home.text
    assert "Один сервис — четыре рабочие зоны" not in home.text
    assert "Жизненный цикл заказа" not in home.text
    assert "Прозрачный путь автомобиля" not in home.text
    assert "Роли" not in home.text
    # Интерактивная справка, FAQ и плавающая кнопка «?» полностью удалены
    assert "/help" not in home.text
    assert "data-help" not in home.text
    assert "help-panel" not in home.text
    assert "help-fab" not in home.text
    assert "Чем помочь?" not in home.text
    assert "Часто задаваемые вопросы" not in home.text
    assert client.get("/help").status_code == 404
    login_page = client.get("/login")
    assert "Доступ по ролям" not in login_page.text
    assert "Заблокированный сотрудник не сможет войти" not in login_page.text
    assert "auth-aside" not in login_page.text
    register_page = client.get("/register")
    assert "Создать учётную запись" in register_page.text
    assert "Кто может зарегистрироваться" not in register_page.text
    assert "Самостоятельная регистрация доступна" not in register_page.text
    assert "Подсказка." not in register_page.text
    assert "auth-aside" not in register_page.text
    assert client.get("/static/app.js").status_code == 200
    assert "HELP_TIPS" not in client.get("/static/app.js").text
    assert client.get("/static/style.css").status_code == 200
    # favicon и статика
    assert client.get("/favicon.ico").status_code == 200
    assert client.get("/static/logo.svg").status_code == 200
    assert client.get("/static/favicon.svg").status_code == 200


def test_login_required_redirects(client):
    resp = client.get("/admin", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/login")
    for path in ["/master", "/client", "/reports", "/staff", "/clients", "/catalog", "/schedule/my", "/profile"]:
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login"), path


def test_login_logout_and_role_homes(client):
    resp = login(client, "admin@automaster.local", "Admin123")
    assert resp.status_code == 303 and resp.headers["location"] == "/admin"
    assert client.get("/admin").status_code == 200
    assert login(client, "master@automaster.local", "Master123").headers["location"] == "/master"
    assert login(client, "client@automaster.local", "Client123").headers["location"] == "/client"
    assert login(client, "director@automaster.local", "Director123").headers["location"] == "/admin"
    bad = login(client, "admin@automaster.local", "wrong")
    assert bad.status_code == 400
    assert "Неверный логин или пароль" in bad.text
    logout = client.post("/logout", follow_redirects=False)
    assert logout.status_code == 303
    assert client.get("/admin", follow_redirects=False).status_code == 303


def test_profile_and_notification_settings(client):
    login(client, "+79001234567", "Client123")
    page = client.get("/profile")
    assert page.status_code == 200
    assert "Настройки уведомлений" in page.text
    assert "notify_lk" in page.text
    assert "notify_" in page.text
    resp = client.post("/profile/notifications", data={"notify_lk": "1"}, follow_redirects=False)
    assert resp.status_code == 303
    page = client.get("/profile")
    assert "notify_lk" in page.text
    notifications = client.get("/client/notifications")
    assert notifications.status_code == 200
    assert "Email" in notifications.text and "Личный кабинет" in notifications.text
    # Смена пароля: неверный старый
    bad = client.post("/profile/password", data={"old_password": "wrong", "new_password": "NewPass1", "new_password2": "NewPass1"})
    assert bad.status_code == 400
    ok = client.post(
        "/profile/password",
        data={"old_password": "Client123", "new_password": "NewPass1", "new_password2": "NewPass1"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    client.post("/logout")
    assert login(client, "+79001234567", "NewPass1").status_code == 303


def test_public_registration_only_creates_client(client, db):
    # Без согласия — ошибка
    bad = client.post(
        "/register",
        data={"phone": "+79160000001", "email": "reg1@example.ru", "password": "Pass123", "password2": "Pass123", "full_name": "Регистров"},
    )
    assert bad.status_code == 400
    assert "согласие" in bad.text.lower()
    # Попытка передать роль сотрудника игнорируется: создаётся только клиент
    resp = client.post(
        "/register",
        data={
            "phone": "+79160000001",
            "email": "reg1@example.ru",
            "password": "Pass123",
            "password2": "Pass123",
            "full_name": "Новый Клиент",
            "consent": "1",
            "role_name": "Администратор",
            "role": "Руководитель",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/login")
    db.expire_all()
    user = db.scalar(select(User).where(User.email == "reg1@example.ru"))
    assert user is not None
    assert user.role.name == "Клиент"
    assert user.lifecycle == "Активен"
    assert db.scalar(select(Client).where(Client.user_id == user.id)) is not None
    # Дубликат телефона/email
    dup = client.post(
        "/register",
        data={"phone": "+79160000001", "email": "reg2@example.ru", "password": "Pass123", "password2": "Pass123", "consent": "1"},
    )
    assert dup.status_code == 400


def test_role_access_matrix(client):
    # Мастер
    login(client, "master@automaster.local", "Master123")
    for path, expected in [
        ("/master", 200), ("/master/orders/new", 200), ("/master/queue", 200), ("/catalog", 200), ("/schedule/my", 200),
        ("/profile", 200), ("/admin", 403), ("/admin/orders", 403), ("/clients", 403), ("/reports", 403), ("/staff", 403),
        ("/client", 403), ("/schedule/overview", 403),
    ]:
        assert client.get(path).status_code == expected, path
    assert client.post("/catalog/works", data={"title": "X", "norm_time": "10", "price": "100"}).status_code == 403

    # Администратор
    login(client, "admin@automaster.local", "Admin123")
    for path, expected in [
        ("/admin", 200), ("/admin/orders", 200), ("/admin/queue", 200), ("/clients", 200), ("/catalog", 200),
        ("/schedule/overview", 200), ("/reports", 403), ("/staff", 403), ("/master", 403), ("/client", 403),
    ]:
        assert client.get(path).status_code == expected, path

    # Руководитель: разделы администратора + отчёты + персонал
    login(client, "director@automaster.local", "Director123")
    for path in ["/admin", "/admin/orders", "/admin/queue", "/clients", "/catalog", "/schedule/overview", "/reports", "/staff", "/profile"]:
        assert client.get(path).status_code == 200, path
    for path in ["/master", "/client"]:
        assert client.get(path).status_code == 403, path

    # Клиент
    login(client, "client@automaster.local", "Client123")
    for path, expected in [
        ("/client", 200), ("/client/notifications", 200), ("/profile", 200),
        ("/admin", 403), ("/master", 403), ("/clients", 403), ("/catalog", 403), ("/reports", 403), ("/staff", 403),
        ("/schedule/my", 403), ("/schedule/overview", 403),
    ]:
        assert client.get(path).status_code == expected, path


def test_master_order_creation_and_validation(client, db):
    login(client, "master@automaster.local", "Master123")
    page = client.get("/master/orders/new?plate=А123ВС77")
    assert page.status_code == 200
    assert "Автомобиль найден" in page.text
    assert "Андрей Клиентов" in page.text
    work = db.scalars(select(Work)).first()
    # Без работ — ошибка валидации
    bad = client.post(
        "/master/orders/new",
        data={"state_number": "А123ВС77", "decision": "queue"},
    )
    assert bad.status_code == 400
    assert "работу" in bad.text
    # Создание в очередь
    resp = client.post(
        "/master/orders/new",
        data={
            "state_number": "А123ВС77",
            "works": [str(work.id)],
            f"count_{work.id}": "2",
            "planned_date": today_local().isoformat(),
            "mileage": "46000",
            "decision": "queue",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    order_id = _order_id_from(resp)
    order = db.get(Order, order_id)
    assert order is not None
    assert order.status == "Нераспределён"
    assert order.normal_time == work.norm_time * 2
    assert float(order.total_amount) == float(work.price) * 2
    # Неизвестный номер авто: попадаем на форму нового клиента и авто
    page_new = client.get("/master/orders/new?plate=Х999ХХ99")
    assert page_new.status_code == 200
    assert "не найден" in page_new.text
    resp_new = client.post(
        "/master/orders/new",
        data={
            "state_number": "Х999ХХ99",
            "full_name": "Пётр Новый",
            "phone": "+79161112233",
            "email": "petr@example.ru",
            "password": "",
            "brand": "Kia",
            "model": "Sportage",
            "mileage": "1500",
            "works": [str(work.id)],
            f"count_{work.id}": "1",
            "decision": "self",
        },
        follow_redirects=False,
    )
    assert resp_new.status_code == 303
    from urllib.parse import unquote_plus

    location = unquote_plus(resp_new.headers["location"])
    assert "Пароль клиента" in location
    new_order_id = _order_id_from(resp_new)
    db.expire_all()
    new_order = db.get(Order, new_order_id)
    assert new_order.status == "Назначен"
    assert new_order.master_id is not None
    assert new_order.car.state_number == "Х999ХХ99"
    assert new_order.client.user.phone == "+79161112233"


def test_master_order_for_existing_client_and_parts_search(client, db):
    from app.services import order_service

    login(client, "master@automaster.local", "Master123")
    work = db.scalars(select(Work)).first()
    part = db.scalars(select(SparePart)).first()
    client_profile = db.scalars(select(Client)).first()

    # Поиск клиента и выбор существующего клиента без ввода госномера
    found = client.get("/master/orders/new?client_q=Андрей")
    assert found.status_code == 200
    assert "Андрей Клиентов" in found.text
    assert f"client_id={client_profile.id}" in found.text
    selected = client.get(f"/master/orders/new?client_id={client_profile.id}")
    assert selected.status_code == 200
    assert "Выбранный клиент" in selected.text
    assert "А123ВС77" in selected.text
    new_car_page = client.get(f"/master/orders/new?client_id={client_profile.id}&new_car=1")
    assert new_car_page.status_code == 200
    assert f'name="client_id" value="{client_profile.id}"' in new_car_page.text

    # Новый автомобиль привязывается к выбранному клиенту
    resp_new_car = client.post(
        "/master/orders/new",
        data={
            "client_id": str(client_profile.id),
            "state_number": "Т777ТТ77",
            "brand": "Nissan",
            "model": "Qashqai",
            "mileage": "12000",
            "works": [str(work.id)],
            f"count_{work.id}": "1",
            "decision": "queue",
        },
        follow_redirects=False,
    )
    assert resp_new_car.status_code == 303
    order_new_id = _order_id_from(resp_new_car)
    db.expire_all()
    order_new = db.get(Order, order_new_id)
    assert order_new.client_id == client_profile.id
    assert order_new.car.owner_id == client_profile.id
    assert order_new.car.state_number == "Т777ТТ77"

    # Заказ на существующий автомобиль выбранного клиента
    client.post("/logout")
    login(client, "master@automaster.local", "Master123")
    resp_existing = client.post(
        "/master/orders/new",
        data={
            "client_id": str(client_profile.id),
            "state_number": "А123ВС77",
            "works": [str(work.id)],
            f"count_{work.id}": "1",
            "decision": "self",
        },
        follow_redirects=False,
    )
    assert resp_existing.status_code == 303
    order_existing_id = _order_id_from(resp_existing)
    db.expire_all()
    assert db.get(Order, order_existing_id).client_id == client_profile.id

    # Нельзя привязать существующий автомобиль к чужому клиенту
    other_client, _ = order_service.create_client_bundle(db, "Другой Клиент", "+79160001111", None, None)
    db.commit()
    wrong = client.post(
        "/master/orders/new",
        data={
            "client_id": str(other_client.id),
            "state_number": "А123ВС77",
            "works": [str(work.id)],
            f"count_{work.id}": "1",
            "decision": "queue",
        },
        follow_redirects=False,
    )
    assert wrong.status_code == 400
    assert "другому клиенту" in wrong.text

    # Поиск по запчастям в форме фиксации фактических работ
    take = client.post(f"/master/orders/{order_new_id}/take", follow_redirects=False)
    assert take.status_code == 303
    client.post(f"/master/orders/{order_new_id}/status", data={"status": "В работе"}, follow_redirects=False)
    order_page = client.get(f"/master/orders/{order_new_id}")
    assert order_page.status_code == 200
    assert "Поиск запчасти" in order_page.text
    assert "data-parts-filter" in order_page.text
    assert "data-part-row" in order_page.text
    assert part.article in order_page.text


def test_full_order_flow_over_http(client, db):
    work = db.scalars(select(Work)).first()
    part = db.scalars(select(SparePart)).first()
    # 1. Мастер создаёт заказ в очередь
    login(client, "master@automaster.local", "Master123")
    resp = client.post(
        "/master/orders/new",
        data={
            "state_number": "А123ВС77",
            "works": [str(work.id)],
            f"count_{work.id}": "1",
            "planned_date": today_local().isoformat(),
            "decision": "queue",
        },
        follow_redirects=False,
    )
    order_id = _order_id_from(resp)
    queue_page = client.get("/master/queue")
    assert f"Заказ №{order_id}" in queue_page.text
    # 2. Администратор назначает мастера из очереди
    login(client, "admin@automaster.local", "Admin123")
    queue_admin = client.get("/admin/queue")
    assert queue_admin.status_code == 200
    master = db.scalar(select(User).where(User.email == "master@automaster.local"))
    assign = client.post(
        f"/admin/orders/{order_id}/assign",
        data={"master_id": str(master.id), "day": today_local().isoformat()},
        follow_redirects=False,
    )
    assert assign.status_code == 303
    assert assign.headers["location"].startswith(f"/admin/orders/{order_id}")
    db.expire_all()
    order = db.get(Order, order_id)
    assert order.status == "Назначен"
    assert order.master_id == master.id
    # 3. Мастер ведёт статусы и фиксирует факт
    login(client, "master@automaster.local", "Master123")
    detail = client.get(f"/master/orders/{order_id}")
    assert detail.status_code == 200
    r = client.post(f"/master/orders/{order_id}/status", data={"status": "В работе"}, follow_redirects=False)
    assert r.status_code == 303 and "error=" not in r.headers["location"]
    r = client.post(
        f"/master/orders/{order_id}/actual",
        data={"actual_time": "70", f"part_{part.id}": "2"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "error=" not in r.headers["location"]
    r = client.post(f"/master/orders/{order_id}/status", data={"status": "Выполнено"}, follow_redirects=False)
    assert r.status_code == 303 and "error=" not in r.headers["location"]
    # Мастер не может оплатить/закрыть — доступ запрещён
    assert client.post(f"/admin/orders/{order_id}/pay", follow_redirects=False).status_code == 403
    assert client.post(f"/admin/orders/{order_id}/close", follow_redirects=False).status_code == 403
    # 4. Администратор: попытка закрыть без оплаты → ошибка
    login(client, "admin@automaster.local", "Admin123")
    order_page = client.get(f"/admin/orders/{order_id}")
    assert order_page.status_code == 200
    assert "Зафиксировать оплату" in order_page.text
    close_early = client.post(f"/admin/orders/{order_id}/close", follow_redirects=False)
    assert close_early.status_code == 303
    assert "error=" in close_early.headers["location"]
    db.expire_all()
    assert db.get(Order, order_id).status == "Выполнено"
    # Оплата и закрытие
    pay = client.post(f"/admin/orders/{order_id}/pay", follow_redirects=False)
    assert pay.status_code == 303 and "error=" not in pay.headers["location"]
    close = client.post(f"/admin/orders/{order_id}/close", follow_redirects=False)
    assert close.status_code == 303 and "error=" not in close.headers["location"]
    db.expire_all()
    order = db.get(Order, order_id)
    assert order.status == "Закрыт"
    assert order.is_paid is True
    assert float(order.total_amount) == float(work.price) + float(part.price) * 2
    assert order.car.status == "Обслужен"
    # Печатная форма
    print_page = client.get(f"/admin/orders/{order_id}/print")
    assert print_page.status_code == 200
    assert "Наряд-заказ" in print_page.text
    assert order.car.state_number in print_page.text
    assert "Итого по заказу" in print_page.text
    # 5. Клиент видит заказ, историю и уведомления
    login(client, "+79001234567", "Client123")
    dash = client.get("/client")
    assert dash.status_code == 200
    assert f"/client/orders/{order_id}" in dash.text
    assert "Закрыт" in dash.text
    c_order = client.get(f"/client/orders/{order_id}")
    assert c_order.status_code == 200
    assert "Закрыт" in c_order.text
    notif = client.get("/client/notifications")
    assert notif.status_code == 200


def test_cancel_order_http(client, db):
    work = db.scalars(select(Work)).first()
    login(client, "master@automaster.local", "Master123")
    resp = client.post(
        "/master/orders/new",
        data={"state_number": "А123ВС77", "works": [str(work.id)], f"count_{work.id}": "1", "decision": "queue"},
        follow_redirects=False,
    )
    order_id = _order_id_from(resp)
    login(client, "admin@automaster.local", "Admin123")
    bad = client.post(f"/admin/orders/{order_id}/cancel", data={"reason": ""}, follow_redirects=False)
    assert bad.status_code == 303 and "error=" in bad.headers["location"]
    ok = client.post(f"/admin/orders/{order_id}/cancel", data={"reason": "Клиент отказался"}, follow_redirects=False)
    assert ok.status_code == 303 and "error=" not in ok.headers["location"]
    db.expire_all()
    order = db.get(Order, order_id)
    assert order.status == "Отменён" and order.cancel_reason == "Клиент отказался"
    # Повторная отмена невозможна
    again = client.post(f"/admin/orders/{order_id}/cancel", data={"reason": "Ещё раз"}, follow_redirects=False)
    assert "error=" in again.headers["location"]


def test_client_cannot_view_other_client_order(client, db):
    work = db.scalars(select(Work)).first()
    login(client, "master@automaster.local", "Master123")
    resp = client.post(
        "/master/orders/new",
        data={"state_number": "А123ВС77", "works": [str(work.id)], f"count_{work.id}": "1", "decision": "queue"},
        follow_redirects=False,
    )
    order_id = _order_id_from(resp)
    # Второй клиент
    client.post("/logout")
    client.post(
        "/register",
        data={"phone": "+79165554433", "email": "second@example.ru", "password": "Pass123", "password2": "Pass123", "consent": "1"},
    )
    login(client, "second@example.ru", "Pass123")
    assert client.get(f"/client/orders/{order_id}").status_code == 403
    dash = client.get("/client")
    assert dash.status_code == 200
    assert f"Заказ №{order_id}" not in dash.text


def test_other_master_cannot_see_or_change_order(client, db):
    work = db.scalars(select(Work)).first()
    login(client, "master@automaster.local", "Master123")
    resp = client.post(
        "/master/orders/new",
        data={"state_number": "А123ВС77", "works": [str(work.id)], f"count_{work.id}": "1", "decision": "self"},
        follow_redirects=False,
    )
    order_id = _order_id_from(resp)
    # Руководитель создаёт второго мастера
    login(client, "director@automaster.local", "Director123")
    created = client.post(
        "/staff",
        data={"full_name": "Второй Мастер", "phone": "+79006660000", "email": "master2@automaster.local", "password": "Master234", "role_name": "Мастер"},
        follow_redirects=False,
    )
    assert created.status_code == 303 and "error=" not in created.headers["location"]
    login(client, "master2@automaster.local", "Master234")
    assert client.get(f"/master/orders/{order_id}").status_code == 403
    r = client.post(f"/master/orders/{order_id}/status", data={"status": "В работе"}, follow_redirects=False)
    assert r.status_code == 403
    r = client.post(f"/master/orders/{order_id}/actual", data={"actual_time": "10"}, follow_redirects=False)
    assert r.status_code == 403
    # Чужой назначенный заказ не виден в списке
    assert f"Заказ №{order_id}" not in client.get("/master").text


def test_staff_management_http(client, db):
    login(client, "director@automaster.local", "Director123")
    page = client.get("/staff")
    assert page.status_code == 200
    assert "Ирина Соколова" in page.text
    assert "is_active =" not in page.text
    # Создание
    r = client.post(
        "/staff",
        data={"full_name": "Новый Админ", "phone": "+79007770001", "email": "admin2@automaster.local", "password": "Admin234", "role_name": "Администратор"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "error=" not in r.headers["location"]
    db.expire_all()
    new_user = db.scalar(select(User).where(User.email == "admin2@automaster.local"))
    assert new_user is not None and new_user.role.name == "Администратор"
    # Нельзя создать сотрудника с ролью Клиент
    bad = client.post(
        "/staff",
        data={"full_name": "Плохой", "phone": "+79007770002", "email": "bad@automaster.local", "password": "Pass123", "role_name": "Клиент"},
        follow_redirects=False,
    )
    assert bad.status_code == 303 and "error=" in bad.headers["location"]
    # Редактирование
    upd = client.post(
        f"/staff/{new_user.id}",
        data={"full_name": "Новый Админ 2", "phone": "+79007770001", "email": "admin2@automaster.local", "role_name": "Руководитель", "password": ""},
        follow_redirects=False,
    )
    assert upd.status_code == 303 and "error=" not in upd.headers["location"]
    db.expire_all()
    assert db.get(User, new_user.id).role.name == "Руководитель"
    # Блокировка
    blk = client.post(f"/staff/{new_user.id}/block", follow_redirects=False)
    assert blk.status_code == 303 and "error=" not in blk.headers["location"]
    db.expire_all()
    assert db.get(User, new_user.id).is_active is False
    client.post("/logout")
    blocked_login = login(client, "admin2@automaster.local", "Admin234")
    assert blocked_login.status_code == 400
    assert "заблокирована" in blocked_login.text.lower()
    # Разблокировка
    login(client, "director@automaster.local", "Director123")
    unb = client.post(f"/staff/{new_user.id}/unblock", follow_redirects=False)
    assert unb.status_code == 303 and "error=" not in unb.headers["location"]
    assert login(client, "admin2@automaster.local", "Admin234").status_code == 303
    # Нельзя заблокировать/удалить себя
    login(client, "director@automaster.local", "Director123")
    director = db.scalar(select(User).where(User.email == "director@automaster.local"))
    self_block = client.post(f"/staff/{director.id}/block", follow_redirects=False)
    assert "error=" in self_block.headers["location"]
    self_del = client.post(f"/staff/{director.id}/delete", follow_redirects=False)
    assert "error=" in self_del.headers["location"]
    db.expire_all()
    assert db.get(User, director.id).is_active is True
    # Удаление несвязанного сотрудника
    login(client, "director@automaster.local", "Director123")
    new_user_id = new_user.id
    assert client.post(f"/staff/{new_user_id}/delete", follow_redirects=False).status_code == 303
    db.expire_all()
    assert db.scalar(select(User).where(User.id == new_user_id)) is None
    # Клиент не может управлять персоналом
    login(client, "client@automaster.local", "Client123")
    assert client.post("/staff", data={"full_name": "X", "phone": "+7900", "email": "x@x.ru", "password": "Pass123", "role_name": "Мастер"}).status_code == 403


def test_clients_and_cars_http(client, db):
    login(client, "admin@automaster.local", "Admin123")
    page = client.get("/clients?q=А123ВС77")
    assert page.status_code == 200
    assert "Андрей Клиентов" in page.text
    # Создание клиента
    created = client.post(
        "/clients",
        data={"full_name": "Сергей Петров", "phone": "+79161234567", "email": "sergey@example.ru", "password": ""},
        follow_redirects=False,
    )
    assert created.status_code == 303
    assert "msg=" in created.headers["location"] or "error=" not in created.headers["location"]
    db.expire_all()
    user = db.scalar(select(User).where(User.phone == "+79161234567"))
    assert user is not None and user.role.name == "Клиент"
    client_row = db.scalar(select(Client).where(Client.user_id == user.id))
    detail = client.get(f"/clients/{client_row.id}")
    assert detail.status_code == 200
    assert "Сергей Петров" in detail.text
    # Автомобиль
    add = client.post(
        f"/clients/{client_row.id}/cars",
        data={"state_number": "М456ОР77", "brand": "Renault", "model": "Logan", "mileage": "30000"},
        follow_redirects=False,
    )
    assert add.status_code == 303 and "error=" not in add.headers["location"]
    db.expire_all()
    car = db.scalar(select(Car).where(Car.state_number == "М456ОР77"))
    assert car is not None and car.owner_id == client_row.id
    # Редактирование
    upd = client.post(
        f"/clients/{client_row.id}/cars/{car.id}",
        data={"state_number": "М456ОР77", "brand": "Renault", "model": "Logan II", "mileage": "31000"},
        follow_redirects=False,
    )
    assert upd.status_code == 303 and "error=" not in upd.headers["location"]
    db.expire_all()
    assert db.get(Car, car.id).model == "Logan II"
    # Снятие с учёта
    ret = client.post(f"/clients/{client_row.id}/cars/{car.id}/retire", follow_redirects=False)
    assert ret.status_code == 303 and "error=" not in ret.headers["location"]
    db.expire_all()
    assert db.get(Car, car.id).status == "Снят с учёта"
    # Изменение данных клиента
    upd_client = client.post(
        f"/clients/{client_row.id}",
        data={"full_name": "Сергей Петров-Иванов", "phone": "+79161234567", "email": "sergey@example.ru"},
        follow_redirects=False,
    )
    assert upd_client.status_code == 303 and "error=" not in upd_client.headers["location"]
    db.expire_all()
    assert db.get(User, user.id).full_name == "Сергей Петров-Иванов"


def test_catalog_http(client, db):
    login(client, "admin@automaster.local", "Admin123")
    page = client.get("/catalog")
    assert page.status_code == 200
    assert "Диагностика" in page.text
    add_work = client.post(
        "/catalog/works",
        data={"title": "Замена свечей", "norm_time": "25", "price": "900"},
        follow_redirects=False,
    )
    assert add_work.status_code == 303 and "error=" not in add_work.headers["location"]
    db.expire_all()
    work = db.scalar(select(Work).where(Work.title == "Замена свечей"))
    assert work is not None and work.norm_time == 25 and float(work.price) == 900.0
    upd = client.post(
        f"/catalog/works/{work.id}",
        data={"title": "Замена свечей зажигания", "norm_time": "30", "price": "1100"},
        follow_redirects=False,
    )
    assert upd.status_code == 303 and "error=" not in upd.headers["location"]
    db.expire_all()
    assert db.get(Work, work.id).title == "Замена свечей зажигания"
    add_part = client.post(
        "/catalog/parts",
        data={"article": "SP-100", "title": "Свечи зажигания", "price": "650"},
        follow_redirects=False,
    )
    assert add_part.status_code == 303 and "error=" not in add_part.headers["location"]
    # Дубликат артикула
    dup = client.post("/catalog/parts", data={"article": "SP-100", "title": "Дубль", "price": "1"}, follow_redirects=False)
    assert "error=" in dup.headers["location"]
    # Некорректные данные
    bad = client.post("/catalog/works", data={"title": "", "norm_time": "0", "price": "-1"}, follow_redirects=False)
    assert "error=" in bad.headers["location"]


def test_reports_and_schedule_http(client, db):
    work = db.scalars(select(Work)).first()
    # Подготовим закрытый оплаченный заказ через сервисы внутри HTTP-потока
    login(client, "master@automaster.local", "Master123")
    resp = client.post(
        "/master/orders/new",
        data={"state_number": "А123ВС77", "works": [str(work.id)], f"count_{work.id}": "1", "decision": "self"},
        follow_redirects=False,
    )
    order_id = _order_id_from(resp)
    client.post(f"/master/orders/{order_id}/status", data={"status": "В работе"}, follow_redirects=False)
    client.post(f"/master/orders/{order_id}/actual", data={"actual_time": "65"}, follow_redirects=False)
    client.post(f"/master/orders/{order_id}/status", data={"status": "Выполнено"}, follow_redirects=False)
    login(client, "admin@automaster.local", "Admin123")
    client.post(f"/admin/orders/{order_id}/pay", follow_redirects=False)
    client.post(f"/admin/orders/{order_id}/close", follow_redirects=False)
    # Расписание и календарь
    login(client, "master@automaster.local", "Master123")
    assert client.get("/schedule/my").status_code == 200
    my_schedule = client.get("/schedule/my")
    assert "65 / 480" in my_schedule.text
    assert "0 / 480" not in my_schedule.text
    assert "смены занято" not in my_schedule.text
    assert client.get("/schedule/my?day=2020-01-01").status_code == 200
    login(client, "admin@automaster.local", "Admin123")
    overview = client.get("/schedule/overview")
    assert overview.status_code == 200
    assert "Павел Орлов" in overview.text
    assert "65 мин" in overview.text
    assert "А3 ·" not in overview.text
    # Отчёты: администратору недоступны, руководителю доступны
    login(client, "director@automaster.local", "Director123")
    today = today_local().isoformat()
    gen_load = client.post(
        "/reports/generate",
        data={"period_start": today, "period_end": today, "report_type": "загрузка"},
        follow_redirects=False,
    )
    assert gen_load.status_code == 303
    assert "/reports/" in gen_load.headers["location"]
    load_id = int(gen_load.headers["location"].split("?")[0].rstrip("/").split("/")[-1])
    load_page = client.get(f"/reports/{load_id}")
    assert load_page.status_code == 200
    assert "Загрузка мастеров за период" in load_page.text
    assert "Павел Орлов" in load_page.text
    assert "Загрузка, %" not in load_page.text
    assert "Р2" not in load_page.text
    gen_rev = client.post(
        "/reports/generate",
        data={"period_start": today, "period_end": today, "report_type": "выручка"},
        follow_redirects=False,
    )
    rev_id = int(gen_rev.headers["location"].split("?")[0].rstrip("/").split("/")[-1])
    rev_page = client.get(f"/reports/{rev_id}")
    assert rev_page.status_code == 200
    assert "Выручка и популярность услуг" in rev_page.text
    assert work.title in rev_page.text
    assert "Доля, %" not in rev_page.text
    # CSV
    csv_resp = client.get(f"/reports/{rev_id}/export")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "Выручка" in csv_resp.text
    assert "%" not in csv_resp.text
    db.expire_all()
    report = db.get(Report, rev_id)
    assert report is not None and report.type == "выручка"
    assert report.data["orders_count"] == 1
    assert report.data["revenue"] == float(work.price)
    # Некорректные даты
    bad = client.post(
        "/reports/generate",
        data={"period_start": "not-a-date", "period_end": today, "report_type": "выручка"},
        follow_redirects=False,
    )
    assert "error=" in bad.headers["location"]
    inverted = client.post(
        "/reports/generate",
        data={"period_start": today, "period_end": "2020-01-01", "report_type": "выручка"},
        follow_redirects=False,
    )
    assert "error=" in inverted.headers["location"]


def test_recovery_flow_http(client, db):
    # Запрос восстановления не раскрывает существование email
    r1 = client.post("/recovery", data={"email": "unknown@example.ru"}, follow_redirects=False)
    assert r1.status_code == 303
    r2 = client.post("/recovery", data={"email": "client@automaster.local"}, follow_redirects=False)
    assert r2.status_code == 303
    assert "msg=" in r2.headers["location"]
    # Ссылка-токен из письма (генерируем тем же сервисом, т.к. SMTP не настроен)
    from app.services import auth_service

    user = db.scalar(select(User).where(User.email == "client@automaster.local"))
    token = auth_service.make_reset_token(user.id)
    page = client.get(f"/reset-password?token={token}")
    assert page.status_code == 200
    mismatch = client.post("/reset-password", data={"token": token, "password": "NewPass1", "password2": "Other123"})
    assert mismatch.status_code == 400
    ok = client.post(
        "/reset-password",
        data={"token": token, "password": "NewPass1", "password2": "NewPass1"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert login(client, "client@automaster.local", "NewPass1").status_code == 303
    bad_token = client.post("/reset-password", data={"token": "bad", "password": "NewPass1", "password2": "NewPass1"})
    assert bad_token.status_code == 400


def test_404_and_unknown_routes(client):
    resp = client.get("/no-such-page")
    assert resp.status_code == 404
    assert "Страница не найдена" in resp.text
    login(client, "admin@automaster.local", "Admin123")
    resp = client.get("/admin/orders/999999")
    assert resp.status_code == 404
    assert "не найден" in resp.text.lower()
