from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Report
from app.routers.auth import guard, redirect_with, render_error, render_page
from app.services import DomainError, auth_service, report_service
from app.timeutils import today_local

router = APIRouter()
DIRECTOR_ROLES = ("Руководитель",)


def _parse_day(value: str | None, default: date) -> date:
    if value:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return default


@router.get("/reports")
def reports_page(request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("reports.load", "reports.revenue"))
    if deny:
        return deny
    today = today_local()
    default_start = today.replace(day=1)
    start = _parse_day(request.query_params.get("start"), default_start)
    end = _parse_day(request.query_params.get("end"), today)
    reports = list(db.scalars(select(Report).order_by(Report.id.desc()).limit(20)).all())
    return render_page(
        request,
        "reports.html",
        user=user,
        reports=reports,
        default_start=start,
        default_end=end,
        can_load=auth_service.has_access(user, "reports.load"),
        can_revenue=auth_service.has_access(user, "reports.revenue"),
    )


@router.post("/reports/generate")
def reports_generate(
    request: Request,
    period_start: str = Form(""),
    period_end: str = Form(""),
    report_type: str = Form(""),
    db: Session = Depends(get_db),
):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("reports.load", "reports.revenue"))
    if deny:
        return deny
    try:
        start = date.fromisoformat(period_start)
        end = date.fromisoformat(period_end)
        if report_type == "загрузка":
            if not auth_service.has_access(user, "reports.load"):
                raise DomainError("Недостаточно прав для отчёта по загрузке.", 403)
            report = report_service.build_load_report(db, start, end)
        elif report_type == "выручка":
            if not auth_service.has_access(user, "reports.revenue"):
                raise DomainError("Недостаточно прав для отчёта по выручке.", 403)
            report = report_service.build_revenue_report(db, start, end)
        else:
            raise DomainError("Выберите тип отчёта.")
        db.commit()
    except ValueError:
        db.rollback()
        return redirect_with("/reports", error="Укажите корректные даты начала и конца периода.")
    except DomainError as exc:
        db.rollback()
        return redirect_with("/reports", error=str(exc), start=period_start, end=period_end)
    return redirect_with(f"/reports/{report.id}", msg="Отчёт сформирован и сохранён.")


@router.get("/reports/{report_id}")
def report_detail(report_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("reports.load", "reports.revenue"))
    if deny:
        return deny
    report = db.get(Report, report_id)
    if report is None:
        return render_error(request, 404, "Отчёт не найден.", user)
    return render_page(request, "report_detail.html", user=user, report=report, data=report.data or {})


@router.get("/reports/{report_id}/export")
def report_export(report_id: int, request: Request, db: Session = Depends(get_db)):
    user, deny = guard(request, db, roles=DIRECTOR_ROLES, perms=("reports.load", "reports.revenue"))
    if deny:
        return deny
    report = db.get(Report, report_id)
    if report is None:
        return render_error(request, 404, "Отчёт не найден.", user)
    content = "\ufeff" + report_service.to_csv(report)
    filename = f"automaster_report_{report.id}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
