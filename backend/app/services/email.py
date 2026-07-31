import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from sqlalchemy.orm import Session

from app.config import settings
from app.services.email_settings import EffectiveEmailConfig, get_effective_email_config

logger = logging.getLogger("fpga_remote_lab.email")


def _deliver(cfg: EffectiveEmailConfig, to_email: str, subject: str, text_body: str, html_body: str) -> bool:
    """Low-level SMTP send shared by the real 2FA email and the admin
    panel's "send test email" button - both actually exercise the same
    connect/auth/send path, so a working test really does mean a working
    2FA email and vice versa. Falls back to logging when no host is
    configured, so auth flows are testable before real credentials exist
    (see send_test_email for why the test-email button does NOT use this
    fallback).
    """
    if not cfg.smtp_host:
        logger.info("Email to %s not sent: SMTP not configured, logging only. Subject: %s", to_email, subject)
        return True

    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = f"{cfg.mail_from_name} <{cfg.mail_from_email}>"
    message["To"] = to_email
    message.attach(MIMEText(text_body, "plain"))
    message.attach(MIMEText(html_body, "html"))

    try:
        # timeout is not optional here: these calls run inside a request
        # that a person is waiting on, and smtplib's default is to block
        # forever. It covers the connect and every later exchange, since
        # smtplib keeps it on the socket it hands to starttls/login/
        # sendmail. Note the ceiling is per resolved address, not per
        # call - a host with several A records is retried against each in
        # turn, so keep this well under nginx's 60s proxy_read_timeout.
        if cfg.smtp_mode == "ssl":
            server = smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=settings.smtp_timeout_seconds)
        else:
            server = smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=settings.smtp_timeout_seconds)
            if cfg.smtp_mode == "starttls":
                server.starttls()

        with server:
            # A mock server like Mailpit needs no credentials - only
            # authenticate when we actually have a username configured.
            if cfg.smtp_username:
                server.login(cfg.smtp_username, cfg.smtp_password)
            server.sendmail(cfg.mail_from_email, [to_email], message.as_string())
        return True
    except (smtplib.SMTPException, OSError):
        # OSError also covers connection-level failures (refused/timed
        # out/unresolvable host) that never even reach an SMTPException -
        # exactly the kind of mistake a "test email" button exists to
        # catch (see send_test_email), so this stays broad.
        logger.exception("Failed to send email to %s", to_email)
        return False


def send_two_factor_code(db: Session, to_email: str, username: str, code: str) -> bool:
    """Send the 2FA code by email. Effective SMTP config comes from the
    admin-editable DB settings, overlaid on the .env bootstrap defaults -
    see services/email_settings.py. Callers are responsible for checking
    services.email_settings.is_email_verification_enabled first; this
    function only knows how to send, not whether it should be sending at
    all.
    """
    cfg = get_effective_email_config(db)

    # Derived from the actual TTL setting so this text can't drift out of
    # sync with the real expiry again (it previously said "1 minute" no
    # matter what the configured TTL was).
    expiry_minutes = settings.two_factor_code_ttl_seconds / 60
    expiry_text = f"{expiry_minutes:g} minute{'s' if expiry_minutes != 1 else ''}"

    text_body = (
        f"Hi {username},\n\n"
        f"Use this verification code to finish signing in: {code}\n"
        f"It expires in {expiry_text}.\n\n"
        "If you didn't request this, you can safely ignore this email.\n\n"
        "- FPGA Remote Lab (H-BRS)"
    )
    # Email HTML is deliberately old-school: table-based layout with only
    # inline styles (no <style> block, no flexbox/grid), because many mail
    # clients strip <head>/<style> and don't support modern CSS. Colors
    # mirror the app's theme (indigo primary). No external images - the
    # server isn't publicly reachable, so a hosted logo wouldn't load; the
    # brand is set in text instead.
    html_body = f"""
    <!doctype html>
    <html>
      <body style="margin:0; padding:0; background-color:#f1f5f9;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
               style="background-color:#f1f5f9; padding:32px 12px;">
          <tr>
            <td align="center">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
                     style="max-width:480px; background-color:#ffffff; border:1px solid #e2e8f0;
                            border-radius:12px; overflow:hidden;
                            font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
                <tr>
                  <td style="background-color:#4f46e5; padding:20px 32px;">
                    <span style="color:#ffffff; font-size:18px; font-weight:700;">FPGA Remote Lab</span>
                  </td>
                </tr>
                <tr>
                  <td style="padding:32px;">
                    <p style="margin:0 0 8px; font-size:16px; color:#0f172a;">Hi <strong>{username}</strong>,</p>
                    <p style="margin:0 0 24px; font-size:15px; color:#475569; line-height:1.5;">
                      Use this verification code to finish signing in:
                    </p>
                    <div style="text-align:center; margin:0 0 24px;">
                      <span style="display:inline-block; background-color:#eef2ff; border:1px solid #c7d2fe;
                                   border-radius:10px; padding:16px 28px 16px 36px;
                                   font-family:'Courier New',monospace; font-size:32px; font-weight:700;
                                   letter-spacing:8px; color:#4338ca;">{code}</span>
                    </div>
                    <p style="margin:0 0 4px; font-size:14px; color:#64748b;">
                      This code expires in <strong>{expiry_text}</strong>.
                    </p>
                    <p style="margin:0; font-size:14px; color:#64748b;">
                      If you didn't request it, you can safely ignore this email.
                    </p>
                  </td>
                </tr>
                <tr>
                  <td style="padding:18px 32px; border-top:1px solid #e2e8f0; background-color:#f8fafc;">
                    <span style="font-size:12px; color:#94a3b8;">
                      H-BRS FPGA Remote Lab &middot; automated message, please do not reply.
                    </span>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </body>
    </html>
    """

    return _deliver(cfg, to_email, "Your verification code - FPGA Remote Lab", text_body, html_body)


def send_test_email(db: Session, to_email: str) -> bool:
    """Fired by the admin panel's "Send test email" button (see
    routers/admin_settings.py) - proves the currently-saved SMTP settings
    actually work without waiting for a real registration to exercise
    them. Callers must check cfg.smtp_host themselves and reject the
    request before calling this if it's blank - unlike send_two_factor_code,
    a "test" that silently no-ops into a log line and still reports success
    would defeat the entire point of the button.
    """
    cfg = get_effective_email_config(db)
    text_body = (
        "This is a test email from the FPGA Remote Lab admin panel.\n\n"
        "If you received this, your SMTP settings are working correctly."
    )
    html_body = """
    <!doctype html>
    <html>
      <body style="margin:0; padding:0; background-color:#f1f5f9; font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
               style="background-color:#f1f5f9; padding:32px 12px;">
          <tr>
            <td align="center">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
                     style="max-width:480px; background-color:#ffffff; border:1px solid #e2e8f0;
                            border-radius:12px; overflow:hidden;">
                <tr>
                  <td style="background-color:#4f46e5; padding:20px 32px;">
                    <span style="color:#ffffff; font-size:18px; font-weight:700;">FPGA Remote Lab</span>
                  </td>
                </tr>
                <tr>
                  <td style="padding:32px;">
                    <p style="margin:0 0 8px; font-size:15px; color:#0f172a;">
                      This is a test email from the FPGA Remote Lab admin panel.
                    </p>
                    <p style="margin:0; font-size:14px; color:#64748b;">
                      If you received this, your SMTP settings are working correctly.
                    </p>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </body>
    </html>
    """
    return _deliver(cfg, to_email, "Test email - FPGA Remote Lab", text_body, html_body)
