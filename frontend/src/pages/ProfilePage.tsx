import { Building, Calendar, ExternalLink, Eye, EyeOff, Lock, Trash2, User } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import CourseGroupsCard from "../components/CourseGroupsCard";
import PasswordInput from "../components/PasswordInput";
import * as api from "../api/client";
import { LabUsageStat, MyStats, Profile } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { colorForUsername } from "../lib/colors";

const CHART_DAYS = 14;

interface DayBucket {
  label: string;
  count: number;
  isToday: boolean;
}

// Sign-in timestamps arrive as tz-aware UTC; bucketing uses the browser's
// local calendar day (toDateString), consistent with how every other
// date on the site is shown in local time.
function bucketLoginsByLocalDay(loginTimes: string[]): DayBucket[] {
  const counts = new Map<string, number>();
  for (const iso of loginTimes) {
    const key = new Date(iso).toDateString();
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }

  const buckets: DayBucket[] = [];
  for (let i = CHART_DAYS - 1; i >= 0; i--) {
    const day = new Date();
    day.setDate(day.getDate() - i);
    buckets.push({
      label: day.toLocaleDateString(undefined, { day: "numeric", month: "numeric" }),
      count: counts.get(day.toDateString()) ?? 0,
      isToday: i === 0,
    });
  }
  return buckets;
}

function LoginChart({ loginTimes }: { loginTimes: string[] }) {
  const days = bucketLoginsByLocalDay(loginTimes);
  const max = Math.max(...days.map((d) => d.count), 1);
  const total = days.reduce((sum, d) => sum + d.count, 0);

  if (total === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        No sign-ins recorded yet - tracking starts from today, so this chart fills in as you use
        the portal.
      </p>
    );
  }

  return (
    <div className="pt-4">
      <div className="flex h-28 items-end gap-1.5">
        {days.map((d, i) => (
          <div
            key={i}
            className="flex h-full flex-1 items-end"
            title={`${d.count} sign-in${d.count === 1 ? "" : "s"}`}
          >
            <div
              className={`relative w-full rounded-t ${
                d.count > 0 ? (d.isToday ? "bg-primary" : "bg-primary/60") : "bg-muted"
              }`}
              style={{ height: d.count > 0 ? `${(d.count / max) * 100}%` : "3px" }}
            >
              {d.count > 0 && (
                <span className="absolute -top-4 left-1/2 -translate-x-1/2 text-[10px] leading-none text-muted-foreground">
                  {d.count}
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
      <div className="mt-1 flex gap-1.5">
        {days.map((d, i) => (
          <span
            key={i}
            className={`flex-1 text-center text-[10px] ${
              d.isToday ? "font-semibold text-foreground" : "text-muted-foreground"
            }`}
          >
            {/* Every other label is dropped so 14 of them don't collide on
                narrow screens; today always shows. */}
            {i % 2 === 1 && !d.isToday ? "" : d.label}
          </span>
        ))}
      </div>
    </div>
  );
}

function LabStatList({ items, emptyText }: { items: LabUsageStat[]; emptyText: string }) {
  if (items.length === 0) {
    return <p className="text-sm text-muted-foreground">{emptyText}</p>;
  }
  return (
    <ul className="space-y-2.5">
      {items.map((s) => (
        <li key={s.lab_id} className="flex items-center gap-3">
          {s.image_url ? (
            <img src={s.image_url} alt="" className="h-9 w-9 rounded-md object-cover" />
          ) : (
            <div className="h-9 w-9 rounded-md bg-muted" />
          )}
          <span className="flex-1 truncate text-sm font-medium">{s.lab_name}</span>
          <Badge variant="secondary">
            {s.session_count} session{s.session_count === 1 ? "" : "s"}
          </Badge>
        </li>
      ))}
    </ul>
  );
}

const SOCIAL_PLATFORMS: { key: string; label: string; placeholder: string }[] = [
  { key: "linkedin", label: "LinkedIn", placeholder: "https://linkedin.com/in/..." },
  { key: "github", label: "GitHub", placeholder: "https://github.com/..." },
  { key: "instagram", label: "Instagram", placeholder: "https://instagram.com/..." },
  { key: "x", label: "X / Twitter", placeholder: "https://x.com/..." },
  { key: "website", label: "Website", placeholder: "https://..." },
];

// Mirrors the backend's 14/120-year bound (schemas.py::ProfileUpdate) so the
// date picker itself steers people away from a value the server will reject.
function yearsAgoIso(years: number): string {
  const d = new Date();
  d.setFullYear(d.getFullYear() - years);
  return d.toISOString().slice(0, 10);
}
const MIN_DATE_OF_BIRTH = yearsAgoIso(120);
const MAX_DATE_OF_BIRTH = yearsAgoIso(14);

const emptyProfile: Profile = {
  full_name: null,
  school: null,
  department: null,
  date_of_birth: null,
  bio: null,
  social_links: null,
  is_public: true,
  hidden_fields: null,
};

// A small "hide this from my profile" toggle used next to every field.
// Disabled (but never reset) while the master switch is off - see the
// component's own comment on why toggling the master must not touch
// these values.
function FieldVisibilityToggle({
  hidden,
  disabledByMaster,
  onChange,
}: {
  hidden: boolean;
  disabledByMaster: boolean;
  onChange: (hidden: boolean) => void;
}) {
  return (
    <label className="flex shrink-0 cursor-pointer items-center gap-1.5 text-xs text-muted-foreground">
      {hidden ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
      Hide
      <Switch checked={!hidden} onCheckedChange={(visible) => onChange(!visible)} disabled={disabledByMaster} />
    </label>
  );
}

export default function ProfilePage() {
  const { user, logout } = useAuth();
  // Guests are ephemeral throwaway accounts (see User.is_guest) - the edit
  // form/danger zone are hidden here for UX, but the real boundary is the
  // 403 in routers/profile.py::update_my_profile.
  const isGuest = user?.is_guest ?? false;
  const { showError, showSuccess } = useToast();
  const navigate = useNavigate();
  const [profile, setProfile] = useState<Profile>(emptyProfile);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deletePassword, setDeletePassword] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [stats, setStats] = useState<MyStats | null>(null);

  async function handleDeleteAccount() {
    if (!deletePassword) return;
    setDeleting(true);
    try {
      await api.deleteMyAccount(deletePassword);
      // Session is already cleared server-side; drop client auth state and
      // leave. logout() also pings /api/auth/logout, which is harmless.
      try {
        await logout();
      } catch {
        /* already signed out server-side */
      }
      showSuccess("Your account has been deleted");
      navigate("/");
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to delete account");
      setDeleting(false);
    }
  }

  useEffect(() => {
    api
      .getMyProfile()
      .then(setProfile)
      .catch((err) => showError(err instanceof api.ApiError ? err.message : "Failed to load profile"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    // A guest never sees the activity section (throwaway single-visit
    // account, nothing meaningful to show) - skip the fetch/poll entirely
    // rather than fetch data that's never rendered.
    if (isGuest) return;

    async function refreshStats() {
      try {
        setStats(await api.getMyStats());
      } catch (err) {
        showError(err instanceof api.ApiError ? err.message : "Failed to load activity");
      }
    }
    refreshStats();
    // Labs demoed/completed and the reservation tally change as soon as a
    // session elsewhere finishes or expires - poll rather than requiring a
    // manual refresh, matching the cadence the dashboard used for the same
    // data before this moved here.
    const interval = setInterval(refreshStats, 3000);
    return () => clearInterval(interval);
  }, [isGuest]);

  const reservationSummary = stats
    ? [
        { label: "Total", value: stats.total_reservations },
        { label: "Completed", value: stats.completed_count },
        { label: "Cancelled", value: stats.cancelled_count },
        { label: "Expired", value: stats.expired_count },
        { label: "Upcoming", value: stats.upcoming_count },
      ]
    : [];

  function updateField<K extends keyof Profile>(key: K, value: Profile[K]) {
    setProfile((p) => ({ ...p, [key]: value }));
  }

  function updateSocialLink(platform: string, value: string) {
    setProfile((p) => ({
      ...p,
      social_links: { ...p.social_links, [platform]: value },
    }));
  }

  // hidden_fields is a flat list of field names ("date_of_birth", "bio", or
  // "social:github" for an individual link) - toggling one only ever
  // adds/removes its own entry, never touches is_public or any other
  // field's entry.
  function isHidden(fieldKey: string): boolean {
    return (profile.hidden_fields ?? []).includes(fieldKey);
  }

  function setHidden(fieldKey: string, hidden: boolean) {
    setProfile((p) => {
      const current = new Set(p.hidden_fields ?? []);
      if (hidden) current.add(fieldKey);
      else current.delete(fieldKey);
      return { ...p, hidden_fields: current.size > 0 ? Array.from(current) : null };
    });
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    try {
      // Drop empty-string social links so clearing a field actually
      // removes it instead of persisting "".
      const social_links = profile.social_links
        ? Object.fromEntries(Object.entries(profile.social_links).filter(([, v]) => v))
        : null;
      const cleaned = { ...profile, social_links: Object.keys(social_links ?? {}).length ? social_links : null };
      const updated = await api.updateMyProfile(cleaned);
      setProfile(updated);
      showSuccess("Profile saved.");
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to save profile");
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <p className="p-6 text-sm text-muted-foreground">Loading...</p>;

  const initial = (profile.full_name || user?.username || "?").trim().charAt(0).toUpperCase();
  const avatarColor = colorForUsername(user?.username ?? "");

  return (
    <div className="mx-auto max-w-2xl px-6 py-10">
      <div className="flex items-center gap-4">
        <div
          className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full text-2xl font-bold text-white shadow"
          style={{ backgroundColor: avatarColor }}
        >
          {initial}
        </div>
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Your profile</h1>
          <p className="mt-0.5 text-sm text-muted-foreground">
            {user?.username} &middot; {user?.email}
          </p>
        </div>
      </div>

      {stats && !isGuest && (
        <>
          <h2 className="mt-8 mb-3 text-lg font-semibold">Your activity</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Labs demoed</CardTitle>
                <CardDescription>Boards you have run at least one session on</CardDescription>
              </CardHeader>
              <CardContent>
                <LabStatList
                  items={stats.labs_demoed}
                  emptyText="Nothing yet - Access a lab to get started."
                />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Labs completed</CardTitle>
                <CardDescription>Boards with at least one session finished cleanly</CardDescription>
              </CardHeader>
              <CardContent>
                <LabStatList items={stats.labs_completed} emptyText="No completed sessions yet." />
              </CardContent>
            </Card>
          </div>

          <Card className="mt-4">
            <CardHeader>
              <CardTitle className="text-base">Reservations</CardTitle>
              <CardDescription>Everything you have ever booked, by outcome</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-5 gap-2 max-sm:grid-cols-3">
                {reservationSummary.map((s) => (
                  <div key={s.label} className="rounded-lg border p-3 text-center">
                    <div className="text-2xl font-bold">{s.value}</div>
                    <div className="text-xs text-muted-foreground">{s.label}</div>
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>

          <Card className="mt-4">
            <CardHeader>
              <CardTitle className="text-base">Sign-in activity</CardTitle>
              <CardDescription>Your daily sign-ins over the last {CHART_DAYS} days</CardDescription>
            </CardHeader>
            <CardContent>
              <LoginChart loginTimes={stats.login_times} />
            </CardContent>
          </Card>
        </>
      )}

      {isGuest ? (
        // Guests are throwaway accounts with no password they know (see
        // User.is_guest) - there is nothing here for them to edit or
        // delete, so the whole editing section is replaced with a note
        // instead of a form that would just 403 on submit.
        <Card className="mt-6">
          <CardContent className="flex flex-col items-center gap-2 py-8 text-center">
            <Lock className="size-6 text-muted-foreground" />
            <p className="text-sm text-muted-foreground">
              Guest accounts don&apos;t have an editable profile. Register for a free account to save
              your details and manage your profile.
            </p>
          </CardContent>
        </Card>
      ) : (
        <>
          {/* Master switch: while off, GET /api/profile/{username} shows nothing
              at all, regardless of any individual field switch below - those
              switches stay exactly as set (see setHidden/isHidden), they just
              stop mattering until sharing is turned back on. */}
          <Card className="mt-6 border-2" style={{ borderColor: profile.is_public ? undefined : "var(--warning)" }}>
            <CardContent className="flex items-center justify-between gap-4 py-4">
              <div className="flex items-center gap-3">
                {profile.is_public ? (
                  <Eye className="size-5 text-success" />
                ) : (
                  <Lock className="size-5 text-warning-muted-foreground" />
                )}
                <div>
                  <p className="text-sm font-semibold">
                    {profile.is_public ? "Your profile is visible to other users" : "Your profile is private"}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {profile.is_public
                      ? "Anyone signed in can view it (e.g. by tapping your name on the Calendar)."
                      : "Nobody can view it until you share it again - your field settings below are kept as-is."}
                  </p>
                </div>
              </div>
              <Button
                type="button"
                variant={profile.is_public ? "outline" : "default"}
                size="sm"
                className="shrink-0"
                onClick={() => updateField("is_public", !profile.is_public)}
              >
                {profile.is_public ? "Don't share my profile" : "Share my profile"}
              </Button>
            </CardContent>
          </Card>

          {/* Renders nothing unless there is a group to ask about or an
              application of the user's own outstanding - see the component. */}
          <CourseGroupsCard />

          <form onSubmit={handleSubmit} className="mt-6 space-y-6">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-lg">
                  <User className="size-4.5 text-muted-foreground" />
                  About you
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-5">
                <div className="space-y-1.5">
                  <Label htmlFor="full_name">Full name</Label>
                  <Input
                    id="full_name"
                    value={profile.full_name ?? ""}
                    onChange={(e) => updateField("full_name", e.target.value || null)}
                  />
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <Label htmlFor="school" className="flex items-center gap-1.5">
                        <Building className="size-3.5 text-muted-foreground" /> School
                      </Label>
                      <FieldVisibilityToggle
                        hidden={isHidden("school")}
                        disabledByMaster={!profile.is_public}
                        onChange={(h) => setHidden("school", h)}
                      />
                    </div>
                    <Input
                      id="school"
                      value={profile.school ?? ""}
                      onChange={(e) => updateField("school", e.target.value || null)}
                      placeholder="Hochschule Bonn-Rhein-Sieg"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <Label htmlFor="department">Department</Label>
                      <FieldVisibilityToggle
                        hidden={isHidden("department")}
                        disabledByMaster={!profile.is_public}
                        onChange={(h) => setHidden("department", h)}
                      />
                    </div>
                    <Input
                      id="department"
                      value={profile.department ?? ""}
                      onChange={(e) => updateField("department", e.target.value || null)}
                      placeholder="Electrical Engineering"
                    />
                  </div>
                </div>
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <Label htmlFor="date_of_birth" className="flex items-center gap-1.5">
                      <Calendar className="size-3.5 text-muted-foreground" /> Date of birth
                    </Label>
                    <FieldVisibilityToggle
                      hidden={isHidden("date_of_birth")}
                      disabledByMaster={!profile.is_public}
                      onChange={(h) => setHidden("date_of_birth", h)}
                    />
                  </div>
                  <Input
                    id="date_of_birth"
                    type="date"
                    min={MIN_DATE_OF_BIRTH}
                    max={MAX_DATE_OF_BIRTH}
                    className="max-w-44"
                    value={profile.date_of_birth ?? ""}
                    onChange={(e) => updateField("date_of_birth", e.target.value || null)}
                  />
                </div>
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <Label htmlFor="bio">Bio</Label>
                    <FieldVisibilityToggle
                      hidden={isHidden("bio")}
                      disabledByMaster={!profile.is_public}
                      onChange={(h) => setHidden("bio", h)}
                    />
                  </div>
                  <textarea
                    id="bio"
                    value={profile.bio ?? ""}
                    onChange={(e) => updateField("bio", e.target.value || null)}
                    rows={3}
                    className="flex w-full rounded-md border border-input bg-card px-3 py-2 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  />
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-lg">
                  <ExternalLink className="size-4.5 text-muted-foreground" />
                  Social media
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-5">
                {SOCIAL_PLATFORMS.map(({ key, label, placeholder }) => (
                  <div key={key} className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <Label htmlFor={`social-${key}`}>{label}</Label>
                      <FieldVisibilityToggle
                        hidden={isHidden(`social:${key}`)}
                        disabledByMaster={!profile.is_public}
                        onChange={(h) => setHidden(`social:${key}`, h)}
                      />
                    </div>
                    <Input
                      id={`social-${key}`}
                      value={profile.social_links?.[key] ?? ""}
                      onChange={(e) => updateSocialLink(key, e.target.value)}
                      placeholder={placeholder}
                    />
                  </div>
                ))}
              </CardContent>
            </Card>

            <div className="flex items-center gap-3">
              <Button type="submit" disabled={saving}>
                Save changes
              </Button>
            </div>
          </form>

          {/* Danger zone */}
          <Card className="mt-8 border-2" style={{ borderColor: "var(--destructive)" }}>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-lg">
                <Trash2 className="h-5 w-5" style={{ color: "var(--destructive)" }} />
                Delete account
              </CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-sm text-muted-foreground">
                Permanently delete your account and all of your data, including your reservation history. This
                cannot be undone.
              </p>
              <Button
                type="button"
                variant="destructive"
                className="shrink-0"
                onClick={() => {
                  setDeletePassword("");
                  setDeleteOpen(true);
                }}
              >
                Delete account
              </Button>
            </CardContent>
          </Card>

          <Dialog
            open={deleteOpen}
            onOpenChange={(open) => {
              if (!deleting) setDeleteOpen(open);
            }}
          >
            <DialogContent>
              <h2 className="text-lg font-semibold">Delete your account?</h2>
              <p className="mt-2 text-sm text-muted-foreground">
                This permanently deletes your account, profile, and all reservation history. Enter your password
                to confirm.
              </p>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  handleDeleteAccount();
                }}
              >
                <div className="mt-4 space-y-2">
                  <Label htmlFor="delete-password">Password</Label>
                  <PasswordInput
                    id="delete-password"
                    value={deletePassword}
                    onChange={setDeletePassword}
                    autoComplete="current-password"
                  />
                </div>
                <div className="mt-6 flex justify-end gap-2">
                  <Button type="button" variant="secondary" disabled={deleting} onClick={() => setDeleteOpen(false)}>
                    Cancel
                  </Button>
                  <Button type="submit" variant="destructive" disabled={deleting || !deletePassword}>
                    {deleting ? "Deleting…" : "Delete account"}
                  </Button>
                </div>
              </form>
            </DialogContent>
          </Dialog>
        </>
      )}
    </div>
  );
}
