import logging
import smtplib
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Notification, User
from app.timeutils import now_local

logger = logging.getLogger("automaster")

CHANNEL_FLAGS = {"email": "notify_email", "ЛК": "notify_lk"}


def _send_email(recipient: str, message: str) -> bool:
    if not settings.smtp_host or not recipient:
        logger.info("Email (SMTP не настроен) для %s: %s", recipient, message)
        return False
    letter = EmailMessage()
    letter["From"] = settings.smtp_from
    letter["To"] = recipient
    letter["Subject"] = "АвтоМастер"
    letter.set_content(message)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=5) as smtp:
            if settings.smtp_tls:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(letter)
        return True
    except Exception:
        logger.exception("Ошибка отправки email для %s", recipient)
        return False


def notify(db: Session, user: User, message: str, channels: tuple[str, ...] = ("email", "ЛК")) -> list[Notification]:
    created = []
    now = now_local()
    for channel in channels:
        if not getattr(user, CHANNEL_FLAGS[channel], False):
            continue
        status = "в очереди"
        if channel == "email":
            status = "отправлено" if _send_email(user.email or "", message) else "ошибка"
        else:
            status = "отправлено"
        row = Notification(
            recipient_id=user.id,
            channel=channel,
            message=message,
            sent_at=now,
            status=status,
        )
        db.add(row)
        created.append(row)
    db.flush()
    return created


def list_for_user(db: Session, user_id: int) -> list[Notification]:
    return list(
        db.scalars(
            select(Notification)
            .where(Notification.recipient_id == user_id, Notification.channel == "ЛК")
            .order_by(Notification.sent_at.desc())
        ).all()
    )


def update_settings(db: Session, user: User, email: bool, lk: bool) -> None:
    user.notify_email = email
    user.notify_lk = lk
    db.flush()
