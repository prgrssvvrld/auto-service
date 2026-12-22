from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from app.models import Order, Schedule, SparePart, StatusHistory, UsedPart, Work
from app.services import DomainError, auth_service, order_service, schedule_service
from app.timeutils import today_local


def _user(db, login: str):
    user = auth_service.find_user(db, login)
    assert user is not None
    return user


def _works(db):
    return list(db.scalars(select(Work).order_by(Work.id)).all())


def _make_order(db, plate="А123ВС77", decision="queue", works=None, **kwargs):
    master = _user(db, "master@automaster.local")
    works = works or [(db.scalars(select(Work)).first().id, 1)]
    order, generated = order_service.create_order(
        db, master, plate, works, decision, kwargs.pop("planned", today_local()), **kwargs
    )
    db.commit()
    return order, generated, master


def test_order_automaton_full_cycle(db):
    order, _, master = _make_order(db, decision="queue")
    assert order.status == "Нераспределён"
    assert order.car.status == "На обслуживании"
    assert order.normal_time > 0
    assert order.total_amount > 0

    order_service.take_order(db, order, master)
    db.commit()
    assert order.status == "Назначен"
    assert order.master_id == master.id
    assert db.scalar(select(Schedule).where(Schedule.order_id == order.id)) is not None

    order_service.change_status(db, order, master, "В работе")
    db.commit()
    assert order.status == "В работе"
    assert order.started_at is not None

    order_service.change_status(db, order, master, "Ожидание деталей")
    db.commit()
    assert order.status == "Ожидание деталей"
    order_service.change_status(db, order, master, "В работе")
    db.commit()
    assert order.status == "В работе"

    part = db.scalars(select(SparePart).order_by(SparePart.id)).first()
    order_service.fix_actual(db, order, master, 75, [(part.id, 2)])
    db.commit()
    assert order.actual_time == 75
    assert order.total_amount == float(sum(float(w.amount) for w in order.works)) + float(part.price) * 2
    assert len(list(order.used_parts)) >= 0  # связь перечитывается после commit
    assert db.scalar(select(func.count()).select_from(UsedPart).where(UsedPart.order_id == order.id)) == 1

    order_service.change_status(db, order, master, "Выполнено")
    db.commit()
    assert order.status == "Выполнено"
    assert order.completed_at is not None

    # Закрытие без оплаты запрещено
    admin = _user(db, "admin@automaster.local")
    with pytest.raises(DomainError):
        order_service.close_order(db, order, admin)
    assert order.status == "Выполнено"

    order_service.mark_paid(db, order, admin)
    db.commit()
    assert order.is_paid is True
    order_service.close_order(db, order, admin)
    db.commit()
    assert order.status == "Закрыт"
    assert order.car.status == "Обслужен"

    # Из Закрыт переходов нет
    with pytest.raises(DomainError):
        order_service.change_status(db, order, admin, "В работе")
    with pytest.raises(DomainError):
        order_service.change_status(db, order, admin, "Отменён", "причина")
    with pytest.raises(DomainError):
        order_service.cancel_order(db, order, admin, "причина")
    history = list(db.scalars(select(StatusHistory).where(StatusHistory.order_id == order.id)).all())
    assert [h.new_status for h in history][-1] == "Закрыт"


def test_close_from_wrong_status_and_without_actual_forbidden(db):
    admin = _user(db, "admin@automaster.local")
    master = _user(db, "master@automaster.local")
    order, _, _ = _make_order(db, decision="self")
    assert order.status == "Назначен"
    with pytest.raises(DomainError):
        order_service.mark_paid(db, order, admin)
    order_service.change_status(db, order, master, "В работе")
    order_service.change_status(db, order, master, "Выполнено")
    db.commit()
    # Факт не зафиксирован — оплата запрещена
    with pytest.raises(DomainError):
        order_service.mark_paid(db, order, admin)
    # Недопустимый переход: Назначен → Выполнено
    order2, _, _ = _make_order(db, decision="self")
    with pytest.raises(DomainError):
        order_service.change_status(db, order2, master, "Выполнено")
    with pytest.raises(DomainError):
        order_service.change_status(db, order2, master, "Ожидание деталей")
    assert order2.status == "Назначен"


def test_cancel_requires_reason_and_active_status(db):
    admin = _user(db, "admin@automaster.local")
    order, _, _ = _make_order(db, decision="queue")
    with pytest.raises(DomainError):
        order_service.cancel_order(db, order, admin, "   ")
    assert order.status == "Нераспределён"
    order_service.cancel_order(db, order, admin, "Клиент передумал")
    db.commit()
    assert order.status == "Отменён"
    assert order.cancel_reason == "Клиент передумал"
    assert order.car.status == "Зарегистрирован"
    with pytest.raises(DomainError):
        order_service.change_status(db, order, admin, "Назначен")


def test_new_client_and_car_flow_with_generated_password(db):
    master = _user(db, "master@automaster.local")
    work = db.scalars(select(Work)).first()
    order, generated, _ = _make_order(
        db,
        plate="в777ор 77",
        decision="self",
        works=[(work.id, 2)],
        brand="Toyota",
        model="Camry",
        mileage=12000,
        full_name="Новый Клиент",
        phone="+79990000000",
        email="new@example.ru",
        planned=today_local(),
    )
    assert generated and len(generated) >= 6
    assert order.status == "Назначен"
    assert order.master_id == master.id
    assert order.car.state_number == "В777ОР77"
    assert order.car.status == "На обслуживании"
    assert order.normal_time == work.norm_time * 2
    # Клиент может войти по телефону или email
    user = auth_service.authenticate(db, "+79990000000", generated)
    assert user.role.name == "Клиент"
    assert auth_service.authenticate(db, "new@example.ru", generated).id == user.id
    # Повторный поиск находит авто по номеру без пробелов в другом регистре
    found = order_service.find_car(db, "в777ор77")
    assert found is not None and found.id == order.car.id


def test_car_lifecycle_and_retire(db):
    client = auth_service.find_user(db, "+79001234567").client_profile
    car = client.cars[0]
    assert car.status == "Зарегистрирован"
    order, _, master = _make_order(db, plate=car.state_number, decision="self")
    db.refresh(car)
    assert car.status == "На обслуживании"
    with pytest.raises(DomainError):
        order_service.retire_car(db, car)
    admin = _user(db, "admin@automaster.local")
    order_service.cancel_order(db, order, admin, "Отказ")
    db.commit()
    db.refresh(car)
    assert car.status == "Зарегистрирован"
    order_service.retire_car(db, car)
    db.commit()
    assert car.status == "Снят с учёта"
    with pytest.raises(DomainError):
        order_service.create_order(db, master, car.state_number, [(db.scalars(select(Work)).first().id, 1)], "queue", None)
    new_car = order_service.add_car(db, client, "Е001КХ77", "Kia", "Rio", 100)
    assert new_car.status == "Зарегистрирован"
    order_service.retire_car(db, new_car)
    db.commit()
    assert new_car.status == "Снят с учёта"
    with pytest.raises(DomainError):
        order_service.retire_car(db, new_car)


def test_closed_order_actual_time_counts_in_day_load(db):
    admin = _user(db, "admin@automaster.local")
    master = _user(db, "master@automaster.local")
    work = next(w for w in _works(db) if w.norm_time == 60)
    day = today_local()
    order, _, _ = _make_order(db, decision="self", works=[(work.id, 1)], planned=day)
    # Пока факт не зафиксирован, учитывается нормативное время
    assert schedule_service.load_minutes(db, master.id, day) == work.norm_time
    order_service.change_status(db, order, master, "В работе")
    order_service.fix_actual(db, order, master, 47, [])
    db.commit()
    assert schedule_service.load_minutes(db, master.id, day) == 47
    order_service.change_status(db, order, master, "Выполнено")
    order_service.mark_paid(db, order, admin)
    order_service.close_order(db, order, admin)
    db.commit()
    assert order.status == "Закрыт"
    # После закрытия фактические минуты мастера не обнуляются
    assert schedule_service.load_minutes(db, master.id, day) == 47
    own = next(item for item in schedule_service.masters_for_day(db, day) if item["user"].id == master.id)
    assert own["minutes"] == 47
    assert own["free"] is True
    # Закрытый заказ остаётся в расписании дня
    assert [item.id for item in schedule_service.day_schedule(db, master.id, day)] == [order.id]
    # Отменённый заказ загрузку не увеличивает
    order2, _, _ = _make_order(db, decision="self", works=[(work.id, 1)], planned=day)
    order_service.cancel_order(db, order2, admin, "Клиент отказался")
    db.commit()
    assert schedule_service.load_minutes(db, master.id, day) == 47


def test_client_email_sent_on_order_status_change(db, monkeypatch):
    from app.models import Notification
    from app.services import notification_service

    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def starttls(self):
            pass

        def login(self, user, password):
            pass

        def send_message(self, letter):
            sent.append(letter)

    monkeypatch.setattr(notification_service.settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(notification_service.settings, "smtp_user", "")
    monkeypatch.setattr(notification_service.smtplib, "SMTP", FakeSMTP)

    order, _, master = _make_order(db, decision="queue")
    client_user = order.client.user
    assert client_user.email
    # При создании заказа (Нераспределён) клиенту уже уходит письмо
    assert len(sent) == 1
    assert sent[0]["To"] == client_user.email

    # Назначение, начало работ, ожидание деталей, выполнение и закрытие — письма клиенту
    order_service.take_order(db, order, master)
    db.commit()
    order_service.change_status(db, order, master, "В работе")
    db.commit()
    order_service.change_status(db, order, master, "Ожидание деталей")
    db.commit()
    order_service.change_status(db, order, master, "В работе")
    db.commit()
    order_service.fix_actual(db, order, master, 30, [])
    order_service.change_status(db, order, master, "Выполнено")
    db.commit()
    admin = _user(db, "admin@automaster.local")
    order_service.mark_paid(db, order, admin)
    order_service.close_order(db, order, admin)
    db.commit()
    client_sent = [letter for letter in sent if letter["To"] == client_user.email]
    assert len(client_sent) == 7
    email_rows = list(
        db.scalars(
            select(Notification).where(
                Notification.recipient_id == client_user.id,
                Notification.channel == "email",
            )
        ).all()
    )
    assert len(email_rows) == 7
    assert all(row.status == "отправлено" for row in email_rows)
    # В письмах есть номер заказа и новый статус
    texts = [letter.get_content() for letter in client_sent]
    assert any(f"Заказ №{order.id}" in text for text in texts)
    assert any("Статус: Назначен" in text or "назначен мастеру" in text for text in texts)
    assert any("выполнен" in text.lower() for text in texts)

    # При недоступном SMTP запись получает статус «ошибка», заказ при этом сохраняется
    def fail_send(*args, **kwargs):
        raise OSError("SMTP unavailable")

    monkeypatch.setattr(FakeSMTP, "send_message", fail_send)
    order2, _, _ = _make_order(db, decision="queue")
    db.commit()
    row = db.scalar(
        select(Notification)
        .where(Notification.recipient_id == client_user.id, Notification.channel == "email")
        .order_by(Notification.id.desc())
    )
    assert row.status == "ошибка"
    assert order2.status == "Нераспределён"


def test_local_timezone_utc_plus_7(db):
    from datetime import timedelta, timezone

    from app.timeutils import LOCAL_TZ, now_local, today_local

    assert LOCAL_TZ.utcoffset(None) == timedelta(hours=7)
    utc_now = datetime.now(timezone.utc)
    expected_local = (utc_now + timedelta(hours=7)).replace(tzinfo=None)
    assert abs((now_local() - expected_local).total_seconds()) < 5
    assert today_local() == (utc_now + timedelta(hours=7)).date()

    before = now_local()
    order, _, master = _make_order(db, decision="queue")
    after = now_local()
    assert before <= order.created_date <= after
    history = db.scalars(
        select(StatusHistory).where(StatusHistory.order_id == order.id).order_by(StatusHistory.id)
    ).all()
    assert history and before <= history[0].changed_at <= after

    take_before = now_local()
    order_service.take_order(db, order, master)
    db.commit()
    take_after = now_local()
    assert take_before <= order.history[-1].changed_at <= take_after
    start_before = now_local()
    order_service.change_status(db, order, master, "В работе")
    start_after = now_local()
    assert start_before <= order.started_at <= start_after
    order_service.change_status(db, order, master, "Выполнено")
    db.commit()
    complete_before = now_local()
    assert order.completed_at is not None and order.completed_at <= complete_before + timedelta(seconds=1)


def test_completed_order_hours_move_to_completion_date(db, monkeypatch):
    admin = _user(db, "admin@automaster.local")
    master = _user(db, "master@automaster.local")
    work = next(w for w in _works(db) if w.norm_time == 60)
    planned_day = date(2026, 1, 10)
    order, _, _ = _make_order(db, decision="self", works=[(work.id, 1)], planned=planned_day)
    assert schedule_service.load_minutes(db, master.id, planned_day) == 60
    order_service.change_status(db, order, master, "В работе")
    order_service.fix_actual(db, order, master, 47, [])
    db.commit()
    assert schedule_service.load_minutes(db, master.id, planned_day) == 47

    completion = datetime(2026, 1, 12, 18, 30)
    monkeypatch.setattr(order_service, "now_local", lambda: completion)
    order_service.change_status(db, order, master, "Выполнено")
    db.commit()
    assert order.completed_at == completion
    assert order.planned_date == planned_day
    # Отработанные часы учитываются по дате окончания, а не по плановой дате
    assert schedule_service.load_minutes(db, master.id, planned_day) == 0
    assert schedule_service.load_minutes(db, master.id, completion.date()) == 47
    assert schedule_service.day_schedule(db, master.id, planned_day) == []
    assert [item.id for item in schedule_service.day_schedule(db, master.id, completion.date())] == [order.id]

    # Более позднее закрытие заказа не переносит часы с даты окончания работ
    closing = datetime(2026, 1, 15, 10, 0)
    monkeypatch.setattr(order_service, "now_local", lambda: closing)
    order_service.mark_paid(db, order, admin)
    order_service.close_order(db, order, admin)
    db.commit()
    assert order.status == "Закрыт"
    assert schedule_service.load_minutes(db, master.id, completion.date()) == 47
    assert schedule_service.load_minutes(db, master.id, closing.date()) == 0
    assert schedule_service.load_minutes(db, master.id, planned_day) == 0


def test_assign_master_load_check(db):
    admin = _user(db, "admin@automaster.local")
    master = _user(db, "master@automaster.local")
    works = _works(db)
    # Занимаем мастера заказом на 480 минут (8 часов), назначенным на него
    heavy_work = next(w for w in works if w.norm_time == 60)
    day = today_local()
    busy_order, _, _ = _make_order(db, decision="self", works=[(heavy_work.id, 8)], planned=day)
    assert busy_order.status == "Назначен"
    loads = schedule_service.masters_for_day(db, day)
    assert len(loads) == 1 and loads[0]["minutes"] == 480 and loads[0]["free"] is False
    order, _, _ = _make_order(db, decision="queue", planned=day)
    # Назначить занятого мастера нельзя
    with pytest.raises(DomainError):
        order_service.assign_master(db, order, master, admin, day, check_load=True)
    assert order.status == "Нераспределён"
    # На другой день мастер свободен
    other_day = date.fromordinal(day.toordinal() + 1)
    order_service.assign_master(db, order, master, admin, other_day, check_load=True)
    db.commit()
    assert order.status == "Назначен"
    assert order.planned_date == other_day


def test_order_visibility_and_master_ownership(db):
    admin = _user(db, "admin@automaster.local")
    director = _user(db, "director@automaster.local")
    master = _user(db, "master@automaster.local")
    client_user = _user(db, "+79001234567")
    order, _, _ = _make_order(db, decision="self")
    # Администратор и руководитель видят любой заказ
    assert order_service.get_order(db, order.id, admin).id == order.id
    assert order_service.get_order(db, order.id, director).id == order.id
    # Клиент — только свой
    assert order_service.get_order(db, order.id, client_user).id == order.id
    other = auth_service.register_client(db, "+79991112233", "other@example.ru", "Other123", True, "Другой Клиент")
    db.commit()
    with pytest.raises(DomainError) as exc:
        order_service.get_order(db, order.id, other)
    assert exc.value.status_code == 403
    # Другой мастер не видит назначенный чужому заказ
    second_master = auth_service.create_staff(db, "Второй Мастер", "+79005550000", "master2@automaster.local", "Master234", "Мастер")
    db.commit()
    with pytest.raises(DomainError) as exc:
        order_service.get_order(db, order.id, second_master)
    assert exc.value.status_code == 403
    with pytest.raises(DomainError) as exc:
        order_service.change_status(db, order, second_master, "В работе")
    assert exc.value.status_code == 403
    with pytest.raises(DomainError) as exc:
        order_service.fix_actual(db, order, second_master, 10, [])
    assert exc.value.status_code == 403


def test_create_order_validation(db):
    master = _user(db, "master@automaster.local")
    with pytest.raises(DomainError):
        order_service.create_order(db, master, "А123ВС77", [], "queue", None)
    with pytest.raises(DomainError):
        order_service.create_order(db, master, "А123ВС77", [(999999, 1)], "queue", None)
    work = db.scalars(select(Work)).first()
    with pytest.raises(DomainError):
        order_service.create_order(db, master, "А123ВС77", [(work.id, 1)], "unknown", None)
    # Клиент не может создавать заказ
    client_user = _user(db, "+79001234567")
    with pytest.raises(DomainError) as exc:
        order_service.create_order(db, client_user, "А123ВС77", [(work.id, 1)], "queue", None)
    assert exc.value.status_code == 403
