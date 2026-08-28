import { FormEvent, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import * as api from "../api/client";
import { AccessType, Lab, LabStatus, Reservation, ReservationStatus } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { openLabWindow } from "../lib/labWindow";

const statusVariant: Record<ReservationStatus, "success" | "warning" | "secondary"> = {
  active: "success",
  pending: "warning",
  cancelled: "secondary",
  expired: "secondary",
  completed: "secondary",
};

const labStatusVariant: Record<LabStatus, "success" | "warning"> = {
  available: "success",
  occupied: "warning",
};

function formatCountdown(ms: number): string {
  const totalSeconds = Math.max(Math.floor(ms / 1000), 0);
  const m = Math.floor(totalSeconds / 60);
  const s = totalSeconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

const pad = (n: number) => String(n).padStart(2, "0");

// The date/time inputs hold the user's *local* wall-clock time. A booking
// must start at least 5 minutes out (enforced server-side too). Default to
// now + 6 min, not +5: the input only holds whole minutes, so truncating
// "now" (which has seconds) down to HH:MM already loses up to 59s of the
// margin - by the time the form is actually submitted, +5 min from the
// truncated value can land a few seconds under the server's 5-minute
// floor, forcing the user to bump the time by hand. +6 min keeps at least
// ~60s of slack after truncation.
function defaultReservationDateTime() {
  const t = new Date(Date.now() + 6 * 60 * 1000);
  return {
    date: `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}`,
    time: `${pad(t.getHours())}:${pad(t.getMinutes())}`,
  };
}

// Convert the local date/time the user picked into the UTC parts the
// backend stores and compares against (it works entirely in UTC).
function localToUtcParts(dateStr: string, timeStr: string) {
  const local = new Date(`${dateStr}T${timeStr}`);
  return {
    date: `${local.getUTCFullYear()}-${pad(local.getUTCMonth() + 1)}-${pad(local.getUTCDate())}`,
    time: `${pad(local.getUTCHours())}:${pad(local.getUTCMinutes())}`,
  };
}

// "Available now", or the absolute local time plus a live countdown -
// e.g. "at 14:32 (in 3m 12s)".
function formatAvailability(nextAvailableAt: string | null, nowMs: number): string {
  if (nextAvailableAt === null) return "Available now";
  const targetMs = new Date(nextAvailableAt).getTime();
  const diffMs = targetMs - nowMs;
  if (diffMs <= 0) return "Available now";
  const totalSeconds = Math.floor(diffMs / 1000);
  const h = Math.floor(totalSeconds / 3600);
  const m = Math.floor((totalSeconds % 3600) / 60);
  const s = totalSeconds % 60;
  const relative = h > 0 ? `${h}h ${m}m` : m > 0 ? `${m}m ${s}s` : `${s}s`;
  const clock = new Date(targetMs).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return `Available at ${clock} (in ${relative})`;
}

export default function DashboardPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  // A guest (see api.loginAsGuest / User.is_guest) gets Demo-mode-only,
  // access-right-now UI here; the real boundary enforcing this is
  // server-side (routers/reservations.py::_require_demo_for_guest) - this
  // just keeps a guest from discovering that 403 by clicking around.
  const isGuest = user?.is_guest ?? false;
  // Admins default to seeing every deployed board here, published or not -
  // that's what makes this page useful for verifying/debugging a board
  // right after binding it, before flipping it public. The switch lets
  // them preview exactly what a student would see instead.
  const [viewAsStudent, setViewAsStudent] = useState(false);
  const { showError } = useToast();
  const [reservations, setReservations] = useState<Reservation[]>([]);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());

  const [labs, setLabs] = useState<Lab[]>([]);
  const [busyLabId, setBusyLabId] = useState<number | null>(null);
  const [schedulingLabId, setSchedulingLabId] = useState<number | null>(null);
  // Which mode ("demo" | "lab") the user has picked on each card. Until a
  // mode is chosen the card shows only the two mode buttons; picking one
  // reveals the Access / Reserve-for-later controls for that mode.
  const [modeByLab, setModeByLab] = useState<Record<number, AccessType>>({});
  // Separate from modeByLab on purpose: the video experiment is not a
  // third AccessType, it books/queues under the same "lab" access_type as
  // Access Lab (see routers/labs.py's `view` query param) - this only
  // tracks whether the video panel is open on a given card.
  const [videoModeByLab, setVideoModeByLab] = useState<Record<number, boolean>>({});
  // Same idea as videoModeByLab: the image-processing demo is not a third
  // AccessType either, it books/queues under the existing "demo"
  // access_type (see routers/labs.py's `view` query param) - this only
  // tracks whether that panel is open on a given card.
  const [imgProcModeByLab, setImgProcModeByLab] = useState<Record<number, boolean>>({});
  const { date: defaultDate, time: defaultTime } = defaultReservationDateTime();
  const [reservationDate, setReservationDate] = useState(defaultDate);
  const [reservationTime, setReservationTime] = useState(defaultTime);

  async function refresh() {
    try {
      setReservations(await api.getMyReservations());
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load dashboard");
    }
  }

  async function refreshLabs() {
    try {
      setLabs(await api.getLabs());
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load boards");
    }
  }

  useEffect(() => {
    refresh();
    refreshLabs();
    // Reservation status changes on its own (scheduled slots activate,
    // sessions expire), and someone else's reservation can change a
    // board's availability at any time - poll rather than requiring a
    // manual refresh. Kept tight (the backend's own expiry/access-grace
    // sweep now runs every 5s - see services/queue.py) so this reflects a
    // change from another tab/device promptly instead of lagging up to
    // 15s behind it.
    const interval = setInterval(() => {
      refresh();
      refreshLabs();
    }, 3000);
    return () => clearInterval(interval);
  }, []);

  // Drives the countdowns and the active-session auto-hide below, on a
  // faster tick than the API poll so the UI doesn't wait up to 15s (or the
  // sweep's own interval) to reflect time simply running out.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  async function runAction(id: number, action: (id: number) => Promise<Reservation>) {
    setBusyId(id);
    try {
      await action(id);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Action failed");
    } finally {
      setBusyId(null);
    }
  }

  async function accessLab(labId: number, reservationId: number, mode: AccessType) {
    setBusyId(reservationId);
    try {
      // Activates a scheduled reservation whose time has come (or resumes
      // an already-active one) and opens the hardware - no need to visit
      // the Boards section separately. The mode is the one this reservation
      // was booked in; access-now keeps the stored mode when it promotes a
      // scheduled slot, so this just mirrors what the board will serve.
      await api.accessNow(labId, mode);
      const access = await api.accessLab(labId);
      openLabWindow(labId, access.backend_url);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to access lab");
    } finally {
      setBusyId(null);
    }
  }

  function selectMode(labId: number, mode: AccessType) {
    setModeByLab((prev) => ({ ...prev, [labId]: mode }));
    setVideoModeByLab((prev) => ({ ...prev, [labId]: false }));
    setImgProcModeByLab((prev) => ({ ...prev, [labId]: false }));
  }

  function selectVideoMode(labId: number) {
    setVideoModeByLab((prev) => ({ ...prev, [labId]: !prev[labId] }));
    setImgProcModeByLab((prev) => ({ ...prev, [labId]: false }));
    setModeByLab((prev) => {
      const next = { ...prev };
      delete next[labId];
      return next;
    });
  }

  function selectImgProcMode(labId: number) {
    setImgProcModeByLab((prev) => ({ ...prev, [labId]: !prev[labId] }));
    setVideoModeByLab((prev) => ({ ...prev, [labId]: false }));
    setModeByLab((prev) => {
      const next = { ...prev };
      delete next[labId];
      return next;
    });
  }

  async function handleAccess(lab: Lab, mode: AccessType) {
    setBusyLabId(lab.id);
    try {
      // Claim the board for right now in the chosen mode: activates a
      // scheduled reservation whose time has come, or starts a fresh
      // session if the board is free. If it isn't available for us this
      // instant, access-now throws a 409 whose message we surface as a
      // toast (no queue, no redirect).
      await api.accessNow(lab.id, mode);
      const access = await api.accessLab(lab.id);
      openLabWindow(lab.id, access.backend_url);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to access board");
      // The card's "Available now" was stale by the time this was clicked
      // (someone else just took the board, or the moment simply passed) -
      // don't leave it showing the wrong thing until the next 3s poll.
      await refreshLabs();
    } finally {
      setBusyLabId(null);
    }
  }

  async function handleVideoAccess(lab: Lab) {
    setBusyLabId(lab.id);
    try {
      // Same booking as Access Lab (access_type stays "lab" - same queue,
      // same quota) - only the `view` passed to accessLab differs, which
      // is what makes CT300 serve the video overlay instead of the normal
      // lab page for this session (see routers/labs.py).
      await api.accessNow(lab.id, "lab", "video");
      const access = await api.accessLab(lab.id, "video");
      openLabWindow(lab.id, access.backend_url);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to access board");
      await refreshLabs();
    } finally {
      setBusyLabId(null);
    }
  }

  async function handleImgProcAccess(lab: Lab) {
    setBusyLabId(lab.id);
    try {
      // Same booking as Access Demo (access_type stays "demo" - same queue,
      // same quota, guests included) - only the `view` passed to accessLab
      // differs, which is what makes CT300 serve the image-processing
      // overlay instead of the normal demo page for this session.
      await api.accessNow(lab.id, "demo", "imgproc");
      const access = await api.accessLab(lab.id, "imgproc");
      openLabWindow(lab.id, access.backend_url);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to access board");
      await refreshLabs();
    } finally {
      setBusyLabId(null);
    }
  }

  async function handleSchedule(e: FormEvent, labId: number, mode: AccessType, view?: string) {
    e.preventDefault();
    setBusyLabId(labId);
    try {
      const utc = localToUtcParts(reservationDate, reservationTime);
      await api.makeReservation(labId, utc.date, utc.time, mode, view);
      setSchedulingLabId(null);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to reserve");
    } finally {
      setBusyLabId(null);
    }
  }

  // A session past its allotted time is already over - Finish can no
  // longer close it (the backend rejects that; the background sweep marks
  // it expired shortly) - so drop it from view immediately instead of
  // leaving a stale, now-pointless Finish button up. Same idea for a
  // scheduled reservation nobody accessed within its grace period -
  // access_now itself would already refuse it.
  const visible = reservations.filter((r) => {
    if (r.status === "active" && r.session_ends_at) {
      return new Date(r.session_ends_at).getTime() > now;
    }
    if (r.status === "pending" && r.access_deadline) {
      return new Date(r.access_deadline).getTime() > now;
    }
    return true;
  });

  return (
    <div className="mx-auto max-w-6xl px-6 py-10">
      {/* full_name is only set for accounts registered after it became a
          required field - fall back to username for older accounts that
          have never filled it in. */}
      <h1 className="text-2xl font-bold tracking-tight">Welcome, {user?.full_name || user?.username}</h1>

      <h2 className="mt-8 mb-3 text-lg font-semibold">My reservations</h2>
      {visible.length === 0 ? (
        <p className="text-sm text-muted-foreground">No open reservations.</p>
      ) : (
        <ul className="space-y-3">
          {visible.map((r) => {
            const scheduledStart =
              r.reservation_date && r.reservation_time
                ? new Date(`${r.reservation_date}T${r.reservation_time}Z`)
                : null;
            const canAccessScheduled = scheduledStart !== null && now >= scheduledStart.getTime();
            const remainingMs = r.session_ends_at ? new Date(r.session_ends_at).getTime() - now : null;
            // Once the scheduled time arrives, access_now only honors this
            // reservation for a short grace period (access_deadline, from
            // the backend - see services/availability.py) before treating
            // it as missed. Count that down visibly instead of just
            // flipping "Not yet" to "Access" with no sense of urgency.
            const graceMs =
              canAccessScheduled && r.access_deadline ? new Date(r.access_deadline).getTime() - now : null;

            return (
              <li key={r.id}>
                <Card>
                  <CardContent className="flex items-center justify-between p-4">
                    <div className="flex flex-wrap items-center gap-2">
                      <strong className="font-semibold">{r.lab_name}</strong>
                      <Badge variant={statusVariant[r.status]}>{r.status}</Badge>
                      <Badge variant="outline">{r.access_type}</Badge>
                      {scheduledStart && (
                        <span className="text-sm text-muted-foreground">
                          scheduled for{" "}
                          {scheduledStart.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                        </span>
                      )}
                      {r.status === "active" && remainingMs !== null && (
                        <span className="text-sm text-muted-foreground">
                          {formatCountdown(remainingMs)} remaining
                        </span>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {graceMs !== null && graceMs > 0 && (
                        <span className="text-sm font-bold text-destructive">
                          {Math.ceil(graceMs / 1000)}s to Access
                        </span>
                      )}
                      {r.status === "pending" && (
                        <Button
                          size="sm"
                          disabled={busyId === r.id || !canAccessScheduled}
                          title={canAccessScheduled ? undefined : "Not available until the scheduled time"}
                          onClick={() => accessLab(r.lab_id, r.id, r.access_type)}
                        >
                          {canAccessScheduled ? "Access" : "Not yet"}
                        </Button>
                      )}
                      {r.status === "active" && (
                        <>
                          <Button
                            size="sm"
                            variant="secondary"
                            disabled={busyId === r.id}
                            onClick={() => accessLab(r.lab_id, r.id, r.access_type)}
                          >
                            Access
                          </Button>
                          <Button
                            size="sm"
                            disabled={busyId === r.id}
                            onClick={() => runAction(r.id, api.completeLabUsage)}
                          >
                            Finish
                          </Button>
                        </>
                      )}
                      {(r.status === "pending" || r.status === "active") && (
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busyId === r.id}
                          onClick={() => runAction(r.id, api.cancelReservation)}
                        >
                          Cancel
                        </Button>
                      )}
                    </div>
                  </CardContent>
                </Card>
              </li>
            );
          })}
        </ul>
      )}

      <div className="mt-10 mb-1 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Boards</h2>
        {isAdmin && (
          <label className="flex items-center gap-2 text-sm text-muted-foreground">
            View as student
            <Switch checked={viewAsStudent} onCheckedChange={setViewAsStudent} />
          </label>
        )}
      </div>
      <p className="mb-3 text-sm text-muted-foreground">
        Pick a board, then choose <span className="font-medium">Demo</span> to run the built-in
        experiments or <span className="font-medium">Lab</span> to program your own bitstream. You
        can only use one board at a time.
      </p>

      <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-3">
        {labs
          .filter((lab) =>
            isAdmin && !viewAsStudent
              ? lab.deployment_status !== "unavailable"
              : lab.is_public && lab.deployment_status !== "unavailable"
          )
          .map((lab) => {
          const selectedMode = modeByLab[lab.id];
          return (
            <Card key={lab.id} className="flex flex-col overflow-hidden pt-0">
              {lab.image_url && (
                <img
                  src={lab.image_url}
                  alt={lab.name}
                  className="h-40 w-full border-b border-border bg-white object-contain p-4"
                />
              )}
              <div className="bg-blue-600 px-5 py-3">
                <h3 className="font-semibold text-white">{lab.name}</h3>
              </div>
              <CardContent className="flex flex-1 flex-col gap-4 pt-5">
                <div className="flex items-center justify-between gap-2">
                  <p
                    className={
                      "text-sm font-medium " +
                      (lab.next_available_at === null || new Date(lab.next_available_at).getTime() <= now
                        ? "text-success"
                        : "text-muted-foreground")
                    }
                  >
                    {formatAvailability(lab.next_available_at, now)}
                  </p>
                  {lab.guide_url && (
                    <Button size="sm" variant="outline" asChild>
                      <a href={lab.guide_url} target="_blank" rel="noopener noreferrer">
                        Go to Guide
                      </a>
                    </Button>
                  )}
                </div>
                <p className="text-sm text-muted-foreground">{lab.description}</p>

                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={labStatusVariant[lab.status]}>{lab.status}</Badge>
                  {isAdmin && !lab.is_public && <Badge variant="outline">Hidden from students</Badge>}
                  {lab.queue_count > 0 && (
                    <span className="text-sm text-muted-foreground">{lab.queue_count} in queue</span>
                  )}
                </div>

                <div className="mt-auto space-y-3">
                  {/* Step 1: choose the mode. Step 2 (Access / Reserve)
                      only appears once a mode is picked - see below. */}
                  <div className="grid grid-cols-2 gap-2">
                    <Button
                      variant={selectedMode === "demo" ? "default" : "outline"}
                      className={selectedMode === "demo" ? "bg-blue-600 hover:bg-blue-700" : ""}
                      onClick={() => selectMode(lab.id, "demo")}
                    >
                      Access Demo
                    </Button>
                    <Button
                      variant={selectedMode === "lab" ? "default" : "outline"}
                      className={selectedMode === "lab" ? "bg-blue-600 hover:bg-blue-700" : ""}
                      onClick={() => selectMode(lab.id, "lab")}
                      disabled={isGuest}
                      title={isGuest ? "Register for a free account to use Lab mode" : undefined}
                    >
                      Access Lab
                    </Button>
                  </div>
                  {/* Gated by name rather than a real "supports video" flag -
                      this is Arty-specific hardware (its own HDMI out via a
                      dedicated capture card), not something every board has. */}
                  {lab.name === "Arty Z7 Lab" && (
                    <Button
                      variant={videoModeByLab[lab.id] ? "default" : "outline"}
                      className={"w-full " + (videoModeByLab[lab.id] ? "bg-blue-600 hover:bg-blue-700" : "")}
                      onClick={() => selectVideoMode(lab.id)}
                      disabled={isGuest}
                      title={isGuest ? "Register for a free account to use the video experiment" : undefined}
                    >
                      Access Video Experiment
                    </Button>
                  )}
                  {/* Gated by name for the same reason as the video button
                      above - Arty-specific bitstreams (invert/filter/edge),
                      not something every board has pre-built. Not disabled
                      for guests: it books under "demo", same as Access Demo. */}
                  {lab.name === "Arty Z7 Lab" && (
                    <Button
                      variant={imgProcModeByLab[lab.id] ? "default" : "outline"}
                      className={"w-full " + (imgProcModeByLab[lab.id] ? "bg-blue-600 hover:bg-blue-700" : "")}
                      onClick={() => selectImgProcMode(lab.id)}
                    >
                      Access Image Processing Demo
                    </Button>
                  )}
                  {isGuest && (
                    <p className="text-xs text-muted-foreground">
                      Guest sessions are Demo-only and access-now only. Register for a free
                      account to unlock Lab mode and reserving a slot for later.
                    </p>
                  )}

                  {selectedMode && (
                    <div className="space-y-2 rounded-md border border-border p-3">
                      <Button
                        className="w-full bg-blue-600 hover:bg-blue-700"
                        disabled={busyLabId === lab.id}
                        onClick={() => handleAccess(lab, selectedMode)}
                      >
                        Access
                      </Button>
                      {/* Not offered to a guest: their account is a
                          throwaway tied to this one browser session, with
                          nothing to log back in with later - a future
                          slot they booked and never returned to would sit
                          on the calendar unusable by anyone, including a
                          real registered student. */}
                      {!isGuest && (
                        <>
                          <Button
                            size="sm"
                            variant="secondary"
                            className="w-full"
                            onClick={() =>
                              setSchedulingLabId(schedulingLabId === lab.id ? null : lab.id)
                            }
                          >
                            Reserve for later
                          </Button>

                          {schedulingLabId === lab.id && (
                            <form
                              className="flex flex-wrap items-end gap-3 border-t border-border pt-3"
                              onSubmit={(e) => handleSchedule(e, lab.id, selectedMode)}
                            >
                              <div className="space-y-1.5">
                                <Label htmlFor={`date-${lab.id}`}>Date</Label>
                                <Input
                                  id={`date-${lab.id}`}
                                  type="date"
                                  value={reservationDate}
                                  onChange={(e) => setReservationDate(e.target.value)}
                                  required
                                />
                              </div>
                              <div className="space-y-1.5">
                                <Label htmlFor={`time-${lab.id}`}>Time</Label>
                                <Input
                                  id={`time-${lab.id}`}
                                  type="time"
                                  value={reservationTime}
                                  onChange={(e) => setReservationTime(e.target.value)}
                                  required
                                />
                              </div>
                              <Button type="submit" size="sm" disabled={busyLabId === lab.id}>
                                Confirm {selectedMode} reservation
                              </Button>
                            </form>
                          )}
                        </>
                      )}
                    </div>
                  )}

                  {videoModeByLab[lab.id] && (
                    <div className="space-y-2 rounded-md border border-border p-3">
                      <Button
                        className="w-full bg-blue-600 hover:bg-blue-700"
                        disabled={busyLabId === lab.id}
                        onClick={() => handleVideoAccess(lab)}
                      >
                        Access
                      </Button>
                      {!isGuest && (
                        <>
                          <Button
                            size="sm"
                            variant="secondary"
                            className="w-full"
                            onClick={() =>
                              setSchedulingLabId(schedulingLabId === lab.id ? null : lab.id)
                            }
                          >
                            Reserve for later
                          </Button>

                          {schedulingLabId === lab.id && (
                            <form
                              className="flex flex-wrap items-end gap-3 border-t border-border pt-3"
                              onSubmit={(e) => handleSchedule(e, lab.id, "lab", "video")}
                            >
                              <div className="space-y-1.5">
                                <Label htmlFor={`date-${lab.id}-video`}>Date</Label>
                                <Input
                                  id={`date-${lab.id}-video`}
                                  type="date"
                                  value={reservationDate}
                                  onChange={(e) => setReservationDate(e.target.value)}
                                  required
                                />
                              </div>
                              <div className="space-y-1.5">
                                <Label htmlFor={`time-${lab.id}-video`}>Time</Label>
                                <Input
                                  id={`time-${lab.id}-video`}
                                  type="time"
                                  value={reservationTime}
                                  onChange={(e) => setReservationTime(e.target.value)}
                                  required
                                />
                              </div>
                              <Button type="submit" size="sm" disabled={busyLabId === lab.id}>
                                Confirm video experiment reservation
                              </Button>
                            </form>
                          )}
                        </>
                      )}
                    </div>
                  )}

                  {imgProcModeByLab[lab.id] && (
                    <div className="space-y-2 rounded-md border border-border p-3">
                      <Button
                        className="w-full bg-blue-600 hover:bg-blue-700"
                        disabled={busyLabId === lab.id}
                        onClick={() => handleImgProcAccess(lab)}
                      >
                        Access
                      </Button>
                      {!isGuest && (
                        <>
                          <Button
                            size="sm"
                            variant="secondary"
                            className="w-full"
                            onClick={() =>
                              setSchedulingLabId(schedulingLabId === lab.id ? null : lab.id)
                            }
                          >
                            Reserve for later
                          </Button>

                          {schedulingLabId === lab.id && (
                            <form
                              className="flex flex-wrap items-end gap-3 border-t border-border pt-3"
                              onSubmit={(e) => handleSchedule(e, lab.id, "demo", "imgproc")}
                            >
                              <div className="space-y-1.5">
                                <Label htmlFor={`date-${lab.id}-imgproc`}>Date</Label>
                                <Input
                                  id={`date-${lab.id}-imgproc`}
                                  type="date"
                                  value={reservationDate}
                                  onChange={(e) => setReservationDate(e.target.value)}
                                  required
                                />
                              </div>
                              <div className="space-y-1.5">
                                <Label htmlFor={`time-${lab.id}-imgproc`}>Time</Label>
                                <Input
                                  id={`time-${lab.id}-imgproc`}
                                  type="time"
                                  value={reservationTime}
                                  onChange={(e) => setReservationTime(e.target.value)}
                                  required
                                />
                              </div>
                              <Button type="submit" size="sm" disabled={busyLabId === lab.id}>
                                Confirm image processing demo reservation
                              </Button>
                            </form>
                          )}
                        </>
                      )}
                    </div>
                  )}
                </div>

              </CardContent>
            </Card>
          );
        })}
      </div>
    </div>
  );
}
