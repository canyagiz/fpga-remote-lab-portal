from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.config import settings
from app.models import EmailSettings

# The one and only row ever stored - see models.EmailSettings docstring for
# why this is a DB singleton rather than a file: it must never end up in
# the public repo, and it must be editable live, without a restart.
SETTINGS_ROW_ID = 1


@dataclass
class EffectiveEmailConfig:
    """What the app actually uses right now - a DB override field wins,
    an unset one falls back to the matching .env value, exactly as if the
    admin had never touched it."""

    enabled: bool
    smtp_host: str
    smtp_port: int
    smtp_mode: str
    smtp_username: str
    smtp_password: str
    mail_from_email: str
    mail_from_name: str
    is_customized: bool


def get_settings_row(db: Session) -> EmailSettings | None:
    return db.get(EmailSettings, SETTINGS_ROW_ID)


def get_effective_email_config(db: Session) -> EffectiveEmailConfig:
    row = get_settings_row(db)
    if row is None:
        return EffectiveEmailConfig(
            enabled=True,
            smtp_host=settings.smtp_host,
            smtp_port=settings.smtp_port,
            smtp_mode=settings.smtp_mode,
            smtp_username=settings.smtp_username,
            smtp_password=settings.smtp_password,
            mail_from_email=settings.mail_from_email,
            mail_from_name=settings.mail_from_name,
            is_customized=False,
        )
    return EffectiveEmailConfig(
        enabled=row.email_enabled,
        smtp_host=row.smtp_host if row.smtp_host is not None else settings.smtp_host,
        smtp_port=row.smtp_port if row.smtp_port is not None else settings.smtp_port,
        smtp_mode=row.smtp_mode if row.smtp_mode is not None else settings.smtp_mode,
        smtp_username=row.smtp_username if row.smtp_username is not None else settings.smtp_username,
        smtp_password=row.smtp_password if row.smtp_password is not None else settings.smtp_password,
        mail_from_email=row.mail_from_email if row.mail_from_email is not None else settings.mail_from_email,
        mail_from_name=row.mail_from_name if row.mail_from_name is not None else settings.mail_from_name,
        is_customized=True,
    )


def is_email_verification_enabled(db: Session) -> bool:
    """Master switch checked by routers/auth.py before requiring (or even
    attempting) the 2FA-by-email step on register/login. Off means a
    deployment with no mail server configured at all still works end to
    end - accounts are simply trusted at registration time instead."""
    return get_effective_email_config(db).enabled
