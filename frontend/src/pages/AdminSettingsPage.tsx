import { FormEvent, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import AdminNav from "../components/AdminNav";
import * as api from "../api/client";
import { EmailSettings, SmtpMode } from "../api/types";
import { useToast } from "../context/ToastContext";

const SMTP_MODES: { value: SmtpMode; label: string }[] = [
  { value: "ssl", label: "SSL (implicit TLS, e.g. port 465)" },
  { value: "starttls", label: "STARTTLS (e.g. port 587)" },
  { value: "plain", label: "Plain (no TLS/auth - local test servers only)" },
];

export default function AdminSettingsPage() {
  const { showError, showSuccess } = useToast();

  const [settings, setSettings] = useState<EmailSettings | null>(null);
  const [emailEnabled, setEmailEnabled] = useState(true);
  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState("465");
  const [smtpMode, setSmtpMode] = useState<SmtpMode>("ssl");
  const [smtpUsername, setSmtpUsername] = useState("");
  // Never pre-filled from the server (the API never sends the real
  // password back) - blank here means "leave the stored one alone".
  const [smtpPassword, setSmtpPassword] = useState("");
  const [mailFromEmail, setMailFromEmail] = useState("");
  const [mailFromName, setMailFromName] = useState("");
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [togglingVerification, setTogglingVerification] = useState(false);

  function applySettings(data: EmailSettings) {
    setSettings(data);
    setEmailEnabled(data.email_enabled);
    setSmtpHost(data.smtp_host);
    setSmtpPort(String(data.smtp_port));
    setSmtpMode(data.smtp_mode);
    setSmtpUsername(data.smtp_username);
    setMailFromEmail(data.mail_from_email);
    setMailFromName(data.mail_from_name);
    setSmtpPassword("");
  }

  useEffect(() => {
    api
      .getEmailSettings()
      .then(applySettings)
      .catch((err) => showError(err instanceof api.ApiError ? err.message : "Failed to load settings"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleToggleVerification(next: boolean) {
    // This switch saves itself, unlike every other field on this page. It
    // sits in its own card with no Save button anywhere near it, so a flip
    // that only reached local state looked identical to a saved one right
    // up until the next page load put it back - an admin trying to turn
    // verification off had no way to tell why it kept coming back on.
    const previous = emailEnabled;
    // Optimistic: a toggle has to move the instant it's clicked, not a
    // round trip later. Put back below if the server refuses.
    setEmailEnabled(next);
    setTogglingVerification(true);
    try {
      // Only this one field: the PUT is exclude_unset (see
      // routers/admin_settings.py), so host/port/credentials are left
      // exactly as stored. Deliberately NOT applySettings() on the reply
      // either - that would overwrite any half-typed SMTP form below with
      // the stored values while the admin was still editing it.
      const updated = await api.updateEmailSettings({ email_enabled: next });
      setSettings(updated);
      setEmailEnabled(updated.email_enabled);
      showSuccess(
        updated.email_enabled
          ? "New accounts must now verify their email"
          : "Email verification is off - new accounts are signed in immediately",
      );
    } catch (err) {
      setEmailEnabled(previous);
      showError(err instanceof api.ApiError ? err.message : "Failed to change email verification");
    } finally {
      setTogglingVerification(false);
    }
  }

  async function handleSave(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    try {
      const updated = await api.updateEmailSettings({
        email_enabled: emailEnabled,
        smtp_host: smtpHost,
        smtp_port: Number(smtpPort) || 0,
        smtp_mode: smtpMode,
        smtp_username: smtpUsername,
        // Only sent when the admin actually typed something - otherwise
        // a save-to-toggle-something-else would silently wipe a working
        // password neither side ever meant to touch.
        ...(smtpPassword ? { smtp_password: smtpPassword } : {}),
        mail_from_email: mailFromEmail,
        mail_from_name: mailFromName,
      });
      applySettings(updated);
      showSuccess("Email settings saved");
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  }

  async function handleClearPassword() {
    try {
      const updated = await api.updateEmailSettings({ smtp_password: "" });
      applySettings(updated);
      showSuccess("Stored password cleared");
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to clear password");
    }
  }

  async function handleTestEmail() {
    setTesting(true);
    try {
      const result = await api.sendTestEmail();
      showSuccess(result.message);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to send test email");
    } finally {
      setTesting(false);
    }
  }

  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <AdminNav />

      <div className="mb-6">
        <h1 className="text-2xl font-semibold">Email settings</h1>
        <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
          Controls the verification code sent on registration and first login, and where it is
          sent from. Nothing here is ever written to a file in the codebase - it lives only in
          this deployment's own database, so publishing this project's source never exposes a
          real mail server's credentials.
        </p>
      </div>

      {!settings ? (
        <p className="text-sm text-muted-foreground">Loading...</p>
      ) : (
        <div className="grid max-w-2xl gap-6">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                Require email verification
                {settings.is_customized ? (
                  <Badge variant="outline">Customized</Badge>
                ) : (
                  <Badge variant="outline">Using .env defaults</Badge>
                )}
              </CardTitle>
              <CardDescription>
                When off, new accounts are signed in immediately on registration and nobody is
                ever asked for a code - useful for a demo or evaluation deployment with no mail
                server at all. When on, a verification code is required once, right after
                registration.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <label className="flex items-center gap-3 text-sm">
                <Switch
                  checked={emailEnabled}
                  onCheckedChange={handleToggleVerification}
                  disabled={togglingVerification}
                />
                {emailEnabled ? "Enabled" : "Disabled"}
              </label>
            </CardContent>
          </Card>

          <form onSubmit={handleSave}>
            <Card>
              <CardHeader>
                <CardTitle>SMTP connection</CardTitle>
                <CardDescription>
                  Left blank (no host), the app logs verification codes to the server console
                  instead of emailing them - fine for local development, not for real users.
                </CardDescription>
              </CardHeader>
              <CardContent className="grid gap-4">
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="grid gap-1.5">
                    <Label htmlFor="smtp-host">Host</Label>
                    <Input
                      id="smtp-host"
                      value={smtpHost}
                      onChange={(e) => setSmtpHost(e.target.value)}
                      placeholder="smtp.example.com"
                    />
                  </div>
                  <div className="grid gap-1.5">
                    <Label htmlFor="smtp-port">Port</Label>
                    <Input
                      id="smtp-port"
                      type="number"
                      min={1}
                      max={65535}
                      value={smtpPort}
                      onChange={(e) => setSmtpPort(e.target.value)}
                    />
                  </div>
                </div>

                <div className="grid gap-1.5">
                  <Label htmlFor="smtp-mode">Encryption</Label>
                  <select
                    id="smtp-mode"
                    className="h-9 rounded-md border border-border bg-background px-3 text-sm"
                    value={smtpMode}
                    onChange={(e) => setSmtpMode(e.target.value as SmtpMode)}
                  >
                    {SMTP_MODES.map((mode) => (
                      <option key={mode.value} value={mode.value}>
                        {mode.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="grid gap-1.5">
                    <Label htmlFor="smtp-username">Username</Label>
                    <Input
                      id="smtp-username"
                      // Without this, Chrome's own saved-password heuristics
                      // pattern-match "text field next to a password field"
                      // and silently autofill an unrelated saved login here
                      // (confirmed live: it filled in the admin's own site
                      // credentials) - off tells it this isn't a login form.
                      autoComplete="off"
                      value={smtpUsername}
                      onChange={(e) => setSmtpUsername(e.target.value)}
                      placeholder="Leave blank if the server needs no auth"
                    />
                  </div>
                  <div className="grid gap-1.5">
                    <Label htmlFor="smtp-password">Password</Label>
                    <Input
                      id="smtp-password"
                      type="password"
                      // "new-password" (not "off") is the value browsers
                      // actually respect for password fields specifically -
                      // it's the standard way to say "this is not the field
                      // to offer a saved login for".
                      autoComplete="new-password"
                      value={smtpPassword}
                      onChange={(e) => setSmtpPassword(e.target.value)}
                      placeholder={settings.has_password ? "•••••••• (leave blank to keep)" : "Not set"}
                    />
                    {settings.has_password && (
                      <button
                        type="button"
                        onClick={handleClearPassword}
                        className="justify-self-start text-xs text-muted-foreground underline-offset-2 hover:underline"
                      >
                        Clear stored password
                      </button>
                    )}
                  </div>
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="grid gap-1.5">
                    <Label htmlFor="mail-from-email">From address</Label>
                    <Input
                      id="mail-from-email"
                      type="email"
                      value={mailFromEmail}
                      onChange={(e) => setMailFromEmail(e.target.value)}
                    />
                  </div>
                  <div className="grid gap-1.5">
                    <Label htmlFor="mail-from-name">From name</Label>
                    <Input
                      id="mail-from-name"
                      value={mailFromName}
                      onChange={(e) => setMailFromName(e.target.value)}
                    />
                  </div>
                </div>

                <div className="flex flex-wrap gap-3 pt-2">
                  <Button type="submit" disabled={saving}>
                    {saving ? "Saving..." : "Save"}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    disabled={testing || !smtpHost}
                    onClick={handleTestEmail}
                  >
                    {testing ? "Sending..." : "Send test email"}
                  </Button>
                </div>
              </CardContent>
            </Card>
          </form>
        </div>
      )}
    </main>
  );
}
