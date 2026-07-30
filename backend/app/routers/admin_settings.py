"""Admin panel control over email verification: the master on/off switch
and the SMTP connection details, both stored in the database (see
models.EmailSettings) instead of a file, so that publishing this project
as open-education software never means publishing anyone's real mail
credentials - a deployment's actual settings are edited here, live, and
never touch the git-tracked source tree at all.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user, require_admin
from app.models import EmailSettings, User
from app.schemas import EmailSettingsOut, EmailSettingsUpdate, MessageOut
from app.services.email import send_test_email
from app.services.email_settings import get_effective_email_config, get_settings_row

router = APIRouter(prefix="/admin/settings", tags=["admin-settings"], dependencies=[Depends(require_admin)])


def _out(db: Session) -> EmailSettingsOut:
    cfg = get_effective_email_config(db)
    return EmailSettingsOut(
        email_enabled=cfg.enabled,
        smtp_host=cfg.smtp_host,
        smtp_port=cfg.smtp_port,
        smtp_mode=cfg.smtp_mode,
        smtp_username=cfg.smtp_username,
        has_password=bool(cfg.smtp_password),
        mail_from_email=cfg.mail_from_email,
        mail_from_name=cfg.mail_from_name,
        is_customized=cfg.is_customized,
    )


@router.get("/email", response_model=EmailSettingsOut)
def get_email_settings(db: Session = Depends(get_db)):
    return _out(db)


@router.put("/email", response_model=EmailSettingsOut)
def update_email_settings(
    payload: EmailSettingsUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_user),
):
    row = get_settings_row(db)
    if row is None:
        # First save ever: every optional field starts out NULL (still
        # deferring to .env - see get_effective_email_config), and only
        # what this request actually sends below gets a real override.
        # Deliberately NOT seeded from the current effective values -
        # doing that would silently freeze whatever the .env said at this
        # moment (including smtp_password) into the DB forever, so a
        # later credential rotation in .env would go unnoticed by anyone
        # who had only ever flipped email_enabled through the UI.
        row = EmailSettings(id=1, email_enabled=True)
        db.add(row)

    # exclude_unset means a field the client never mentioned is left
    # exactly as stored; one explicitly sent as null resets it back to
    # the .env default (see get_effective_email_config); one sent as ""
    # is a real override, deliberately blank rather than deferring.
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, field, value)
    row.updated_by_user_id = admin.id

    db.commit()
    return _out(db)


@router.post("/email/test", response_model=MessageOut)
def test_email_settings(db: Session = Depends(get_db), admin: User = Depends(get_current_user)):
    """Sends a real email to the requesting admin's own address - never
    an arbitrary one - using whatever is currently saved, so "it saved
    successfully" and "it can actually deliver mail" aren't confused with
    each other."""
    cfg = get_effective_email_config(db)
    if not cfg.smtp_host:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No SMTP host configured yet - fill in the settings and save first.",
        )
    sent = send_test_email(db, admin.email)
    if not sent:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send the test email - check the SMTP settings and server logs.",
        )
    return MessageOut(success=True, message=f"Test email sent to {admin.email}")
