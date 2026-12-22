import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.config import BASE_DIR, settings
from app.db import SessionLocal, init_db
from app.routers import auth, clients, orders, pages, reports, schedule, users
from app.routers.auth import get_current_user, render_error, templates
from app.services import DomainError
from app.timeutils import today_local

logger = logging.getLogger("automaster")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="АвтоМастер",
    description="Информационная система управления заказами автосервиса «АвтоМастер».",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="automaster_session",
    max_age=8 * 3600,
    same_site="lax",
    https_only=False,
)
app.mount("/static", StaticFiles(directory=str(Path(BASE_DIR) / "app" / "static")), name="static")

templates.env.globals["current_year"] = today_local().year

app.include_router(pages.router, tags=["Страницы"])
app.include_router(auth.router, tags=["Авторизация"])
app.include_router(orders.router, tags=["Заказы"])
app.include_router(schedule.router, tags=["Расписание"])
app.include_router(clients.router, tags=["Клиенты"])
app.include_router(reports.router, tags=["Отчёты"])
app.include_router(users.router, tags=["Персонал"])


def _is_api(request: Request) -> bool:
    return request.url.path.startswith("/api/")


def _user_for_error(request: Request):
    db = SessionLocal()
    try:
        return get_current_user(request, db)
    except Exception:
        return None
    finally:
        db.close()


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError):
    if _is_api(request):
        return JSONResponse({"detail": exc.message}, status_code=exc.status_code)
    user = _user_for_error(request)
    return render_error(request, exc.status_code, exc.message, user)


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    if _is_api(request):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    if exc.status_code == 401:
        return RedirectResponse("/login", status_code=303)
    messages = {
        403: "Доступ к разделу запрещён.",
        404: "Страница не найдена.",
        405: "Способ запроса не поддерживается.",
    }
    message = messages.get(exc.status_code, str(exc.detail) if exc.detail else "Ошибка запроса.")
    user = _user_for_error(request)
    return render_error(request, exc.status_code, message, user)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    if _is_api(request):
        return JSONResponse({"detail": exc.errors()}, status_code=422)
    user = _user_for_error(request)
    return render_error(request, 422, "Некорректные данные запроса. Проверьте введённые значения.", user)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    logger.exception("Необработанная ошибка при запросе %s", request.url.path)
    if _is_api(request):
        return JSONResponse({"detail": "Внутренняя ошибка сервера."}, status_code=500)
    user = _user_for_error(request)
    return render_error(request, 500, "Внутренняя ошибка сервера. Попробуйте повторить действие позже.", user)
