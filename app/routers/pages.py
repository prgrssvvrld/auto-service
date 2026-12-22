from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import BASE_DIR
from app.db import get_db
from app.routers.auth import get_current_user, render_page, role_home
from app.services import auth_service

router = APIRouter()


@router.get("/")
def index(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is not None:
        return RedirectResponse(role_home(user), status_code=303)
    return render_page(request, "landing.html")


@router.get("/privacy")
def privacy_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    return render_page(request, "privacy.html", user=user)


@router.get("/terms")
def terms_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    return render_page(request, "terms.html", user=user)


@router.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse({"status": "error", "service": "АвтоМастер"}, status_code=503)
    return {"status": "ok", "service": "АвтоМастер"}


@router.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(BASE_DIR / "app" / "static" / "favicon.svg", media_type="image/svg+xml")
