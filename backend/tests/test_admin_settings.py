"""Admin panel control of SMTP configuration and the email-verification
master switch (see models.EmailSettings, services/email_settings.py).
"""

from unittest.mock import patch

from tests.helpers import captcha_target_x, login, register


def test_email_settings_requires_admin(client):
    register(client, "alice", "alice@example.com")
    login(client, "alice")
    assert client.get("/api/admin/settings/email").status_code == 403
    assert client.put("/api/admin/settings/email", json={"email_enabled": False}).status_code == 403


def test_get_email_settings_defaults_before_any_save(client):
    register(client, "root", "root@example.com")
    login(client, "root")

    resp = client.get("/api/admin/settings/email")
    assert resp.status_code == 200
    body = resp.json()
    # Nothing has been saved yet - this must reflect the .env bootstrap
    # defaults, not a blank/empty settings row.
    assert body["is_customized"] is False
    assert body["email_enabled"] is True
    assert "smtp_password" not in body


def test_update_email_settings_persists_and_never_echoes_password(client):
    register(client, "root", "root@example.com")
    login(client, "root")

    resp = client.put(
        "/api/admin/settings/email",
        json={
            "smtp_host": "smtp.example.com",
            "smtp_port": 587,
            "smtp_mode": "starttls",
            "smtp_username": "bot@example.com",
            "smtp_password": "s3cret",
            "mail_from_email": "noreply@example.com",
            "mail_from_name": "Example Lab",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["is_customized"] is True
    assert body["smtp_host"] == "smtp.example.com"
    assert body["smtp_port"] == 587
    assert body["has_password"] is True
    assert "smtp_password" not in body

    # Fetching again returns the same persisted values, still without ever
    # exposing the raw password.
    again = client.get("/api/admin/settings/email").json()
    assert again["smtp_host"] == "smtp.example.com"
    assert again["has_password"] is True


def test_partial_update_leaves_untouched_fields_alone(client):
    register(client, "root", "root@example.com")
    login(client, "root")

    client.put(
        "/api/admin/settings/email",
        json={"smtp_host": "smtp.example.com", "smtp_port": 587, "smtp_password": "s3cret"},
    )

    # Only flipping the master switch - host/port/password must survive.
    resp = client.put("/api/admin/settings/email", json={"email_enabled": False})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["email_enabled"] is False
    assert body["smtp_host"] == "smtp.example.com"
    assert body["smtp_port"] == 587
    assert body["has_password"] is True


def test_empty_string_password_clears_it(client):
    register(client, "root", "root@example.com")
    login(client, "root")

    client.put("/api/admin/settings/email", json={"smtp_password": "s3cret"})
    assert client.get("/api/admin/settings/email").json()["has_password"] is True

    resp = client.put("/api/admin/settings/email", json={"smtp_password": ""})
    assert resp.status_code == 200
    assert resp.json()["has_password"] is False


def test_disabling_email_lets_new_registrations_skip_2fa(client):
    register(client, "root", "root@example.com")
    login(client, "root")
    client.put("/api/admin/settings/email", json={"email_enabled": False})

    # Same request register() itself sends, but done inline so the
    # response body (require_2fa) can actually be inspected here.
    client.cookies.clear()
    csrf = client.get("/api/auth/csrf-token").json()["token"]
    client.get("/api/auth/captcha")
    answer = captcha_target_x(client)
    resp = client.post(
        "/api/auth/register",
        json={
            "username": "bob",
            "email": "bob@example.com",
            "password": "Password123",
            "full_name": "Bob",
            "captcha_answer": answer,
            "csrf_token": csrf,
            "website": "",
            "invitation_token": None,
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["require_2fa"] is False
    # The response already logged bob in server-side - no separate
    # /auth/login or /auth/verify-2fa call needed.
    assert client.get("/api/auth/me").json()["username"] == "bob"


def test_disabling_email_lets_a_pending_account_log_in_without_a_code(client):
    """An account created *before* the toggle was flipped off (still
    two_factor_enabled=True) must not be stuck waiting for a code that
    will never come once verification is turned off site-wide.
    """
    register(client, "root", "root@example.com")
    login(client, "root")
    register(client, "carol", "carol@example.com")  # two_factor_enabled=True, never verified

    client.put("/api/admin/settings/email", json={"email_enabled": False})

    client.cookies.clear()
    resp = client.post("/api/auth/login", json={"username": "carol", "password": "Password123"})
    assert resp.status_code == 200
    assert resp.json()["require_2fa"] is False
    assert client.get("/api/auth/me").status_code == 200


def test_test_email_endpoint_requires_a_configured_host(client):
    register(client, "root", "root@example.com")
    login(client, "root")
    client.put("/api/admin/settings/email", json={"smtp_host": ""})

    resp = client.post("/api/admin/settings/email/test")
    assert resp.status_code == 400


def test_test_email_endpoint_reports_send_failure(client):
    register(client, "root", "root@example.com")
    login(client, "root")
    client.put("/api/admin/settings/email", json={"smtp_host": "smtp.example.com", "smtp_port": 587})

    with patch("app.routers.admin_settings.send_test_email", return_value=False):
        resp = client.post("/api/admin/settings/email/test")
    assert resp.status_code == 502


def test_test_email_endpoint_success_emails_the_requesting_admin(client):
    register(client, "root", "root@example.com")
    login(client, "root")
    client.put("/api/admin/settings/email", json={"smtp_host": "smtp.example.com", "smtp_port": 587})

    with patch("app.routers.admin_settings.send_test_email", return_value=True) as mock_send:
        resp = client.post("/api/admin/settings/email/test")
    assert resp.status_code == 200, resp.text
    assert "root@example.com" in resp.json()["message"]
    assert mock_send.call_args.args[1] == "root@example.com"


def test_smtp_connections_always_carry_a_timeout(client):
    """smtplib's default is to block forever, and the send happens inline
    inside a request someone is waiting on. A firewall that DROPs traffic
    to the mail server (rather than rejecting it) turns "forever" into the
    kernel's SYN-retry budget - minutes per resolved address, long past
    nginx's 60s proxy_read_timeout, which the caller then sees as a bare
    504 instead of an answer.
    """
    from app.config import settings

    register(client, "root", "root@example.com")
    login(client, "root")

    client.put(
        "/api/admin/settings/email",
        json={"smtp_host": "smtp.example.com", "smtp_port": 587, "smtp_mode": "starttls"},
    )
    with patch("app.services.email.smtplib.SMTP") as mock_smtp:
        assert client.post("/api/admin/settings/email/test").status_code == 200
    assert mock_smtp.call_args.kwargs["timeout"] == settings.smtp_timeout_seconds

    # Implicit TLS reaches a different smtplib constructor - it needs the
    # same guard, and used to be just as capable of hanging.
    client.put("/api/admin/settings/email", json={"smtp_port": 465, "smtp_mode": "ssl"})
    with patch("app.services.email.smtplib.SMTP_SSL") as mock_smtp_ssl:
        assert client.post("/api/admin/settings/email/test").status_code == 200
    assert mock_smtp_ssl.call_args.kwargs["timeout"] == settings.smtp_timeout_seconds
