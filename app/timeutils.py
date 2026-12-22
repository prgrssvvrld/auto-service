from datetime import date, datetime, timedelta, timezone

# Часовой пояс заказчика (UTC+7): в нём хранятся и отображаются все даты и время.
LOCAL_TZ = timezone(timedelta(hours=7), "UTC+7")


def now_local() -> datetime:
    """Текущее время в часовом поясе заказчика (UTC+7) без tzinfo для хранения в БД."""
    return datetime.now(LOCAL_TZ).replace(tzinfo=None)


def today_local() -> date:
    """Текущая дата в часовом поясе заказчика (UTC+7)."""
    return datetime.now(LOCAL_TZ).date()
