from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.routers.auth import get_current_user, guard, render_page
from app.services import schedule_service
from app.timeutils import today_local

router = APIRouter()


def _parse_day(value: str | None, default: date | None = None) -> date:
    if value:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return default or today_local()


@router.get("/schedule")
def schedule_index(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is None:
        from app.routers.auth import redirect_with

        return redirect_with("/login", error="Требуется вход в систему.")
    if user.role.name == "Мастер":
        return RedirectResponse("/schedule/my", status_code=303)
    if user.role.name in ("Администратор", "Руководитель"):
        return RedirectResponse("/schedule/overview", status_code=303)
    return RedirectResponse("/client", status_code=303)


@router.get("/schedule/my")
def schedule_my(request: Request, day: str = "", db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=("Мастер",))
    if deny:
        return deny
    selected_day = _parse_day(day)
    orders = schedule_service.day_schedule(db, user.id, selected_day)
    load = schedule_service.load_minutes(db, user.id, selected_day)
    shift = settings.shift_minutes
    percent = min(100, round(load / shift * 100)) if shift else 0
    return render_page(
        request,
        "schedule/my.html",
        user=user,
        day=selected_day,
        prev_day=selected_day - timedelta(days=1),
        next_day=selected_day + timedelta(days=1),
        today=today_local(),
        orders=orders,
        load=load,
        percent=percent,
        shift_minutes=shift,
    )


@router.get("/schedule/overview")
def schedule_overview(request: Request, start: str = "", db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=("Администратор", "Руководитель"), perms=("schedule.view_all",))
    if deny:
        return deny
    start_day = _parse_day(start)
    rows = schedule_service.calendar(db, start_day, 7)
    shift = settings.shift_minutes
    for row in rows:
        for item in row["days"]:
            item["percent"] = min(100, round(item["minutes"] / shift * 100)) if shift else 0
    return render_page(
        request,
        "schedule/overview.html",
        user=user,
        start=start_day,
        end=start_day + timedelta(days=6),
        week_days=[start_day + timedelta(days=offset) for offset in range(7)],
        prev_week=start_day - timedelta(days=7),
        next_week=start_day + timedelta(days=7),
        today=today_local(),
        rows=rows,
        shift_minutes=shift,
    )
