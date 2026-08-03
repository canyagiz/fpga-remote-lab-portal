import { Fragment, FormEvent, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import * as api from "../api/client";
import {
  Board,
  Deployment,
  Device,
  GapReport,
  Lab,
  LabRequirement,
  LabTemplate,
  ProvisionJobStatus,
  ProvisionRequest,
  RequirementResult,
  ScanResult,
  SerialCollision,
  Shuttle,
  ShuttleDiagnosis,
  ShuttleRepoStatus,
  UnclaimedDevice,
} from "../api/types";
import { useToast } from "../context/ToastContext";
import AdminNav from "../components/AdminNav";
import { HardwareDetector } from "../components/HardwareDetector";
import { FoundNetworkDevice, NetworkDeviceDetector } from "../components/NetworkDeviceDetector";
import { PiProvisionDialog } from "../components/PiProvisionDialog";
import { GapFix, GapFixDialog } from "../components/GapFixDialog";
import { CollisionResolveDialog } from "../components/CollisionResolveDialog";

const FAMILIES = [
  { value: "cyclone_iv", label: "Cyclone IV" },
  { value: "cyclone_v", label: "Cyclone V" },
  { value: "cyclone_10", label: "Cyclone 10" },
  { value: "zynq_7020", label: "Zynq-7020 (Arty Z7)" },
];

function familyLabel(value: string): string {
  return FAMILIES.find((f) => f.value === value)?.label ?? value;
}

function describeDevice(manufacturer: string | null, product: string | null): string {
  const maker = manufacturer?.trim() ?? "";
  const name = product?.trim() ?? "";
  if (!maker) return name || "Unknown device";
  if (!name) return maker;
  return name.toLowerCase().startsWith(maker.toLowerCase()) ? name : `${maker} ${name}`;
}

/** The API serialises naive UTC timestamps ("...T10:55:35.840683"), which
 *  `new Date` would otherwise read as local time - an agent that reported
 *  a second ago then shows up as "2 h ago" in CEST. Only stamps that
 *  carry no zone of their own are corrected; the client-generated ones
 *  passed to formatWhen (lastRefresh) already end in Z. */
function parseServerTime(iso: string): Date {
  return new Date(/([Zz]|[+-]\d{2}:?\d{2})$/.test(iso) ? iso : `${iso}Z`);
}

function formatWhen(iso: string | null): string {
  if (!iso) return "never";
  const when = parseServerTime(iso);
  const seconds = Math.round((Date.now() - when.getTime()) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return when.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function StatusBadge({ status }: { status: string }) {
  if (status === "online") return <Badge variant="success">online</Badge>;
  if (status === "offline") return <Badge variant="destructive">offline</Badge>;
  return <Badge variant="outline">awaiting first report</Badge>;
}

/** The layer a diagnosis blames, as a short chip.
 *
 * Named after the thing an admin would go and touch, not after the probe
 * that detected it: "cable / power" sends someone to the rack, "ARP
 * failed" sends them to a search engine. */
const FAULT_LAYER: Record<string, string> = {
  healthy: "no fault found",
  unreachable: "cable / power",
  ip_unresponsive: "network config",
  host_unresponsive: "host OS",
  agent_container_down: "agent container",
  lab_service_down: "lab container",
  lab_service_partial: "one lab container",
  agent_down: "agent process",
  no_address: "not configured",
  // Reported by the agent from inside the lab host - the network ladder
  // cannot see either of these, so they have no rung of their own.
  lab_devices_missing: "board device passthrough",
  lab_container_unhealthy: "lab container",
};

/** The verdict, its evidence, and what to do - shown inline under a
 * shuttle that is not reporting.
 *
 * The per-probe list is deliberately always visible rather than hidden
 * behind a toggle: the whole point of this panel is that "stopped
 * reporting" told nobody anything, and a verdict with its working shown
 * is what lets an admin disagree with it. */
function DiagnosisPanel({ diagnosis }: { diagnosis: ShuttleDiagnosis }) {
  const mark = (ok: boolean | null) =>
    ok === null ? (
      <span className="text-muted-foreground" title="not applicable">
        —
      </span>
    ) : ok ? (
      <span className="text-success-muted-foreground">✓</span>
    ) : (
      <span className="text-destructive">✗</span>
    );

  return (
    <div className="mt-2 rounded-md border border-border bg-muted/40 p-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={diagnosis.code === "healthy" ? "success" : "destructive"}>
          {FAULT_LAYER[diagnosis.code] ?? diagnosis.code}
        </Badge>
        <span className="text-muted-foreground">checked {formatWhen(diagnosis.checked_at)}</span>
      </div>
      <p className="mt-1.5">{diagnosis.headline}</p>
      {diagnosis.hint && <p className="mt-1 text-muted-foreground">{diagnosis.hint}</p>}
      <ul className="mt-2 space-y-0.5 font-mono text-[11px]">
        {diagnosis.probes.map((p) => (
          <li key={p.key} className="flex gap-2">
            <span className="w-3 shrink-0">{mark(p.ok)}</span>
            <span className="shrink-0">{p.target}</span>
            <span className="text-muted-foreground">{p.detail}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** One repo's status + action, for one shuttle row. Compact by design -
 * the table already has several columns, so this is a label, a small
 * badge, and (only when there's something to do) one button. */
function RepoStatusCell({
  repo,
  busy,
  onUpdate,
  onShowLog,
}: {
  repo: ShuttleRepoStatus;
  busy: boolean;
  onUpdate: () => void;
  onShowLog: () => void;
}) {
  if (repo.update_status === "pending" || repo.update_status === "running") {
    return (
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <span className="shrink-0 font-medium">{repo.name}</span>
        <Badge variant="outline">{repo.update_status === "pending" ? "queued" : "updating…"}</Badge>
      </div>
    );
  }

  const behind = repo.commits_behind;
  const failed = repo.update_status === "failed";
  return (
    // flex-wrap, not nowrap: with whitespace-nowrap now on the badges
    // themselves (see ui/badge.tsx), a narrow column wraps this as whole
    // pills dropping to a second line - never mid-word inside one.
    <div className="flex flex-wrap items-center gap-1.5 text-xs">
      <span className="shrink-0 font-medium">{repo.name}</span>
      {repo.error ? (
        <Badge variant="destructive" title={repo.error}>
          check failed
        </Badge>
      ) : behind === null ? (
        <Badge variant="outline">unchecked</Badge>
      ) : behind === 0 ? (
        <Badge variant="success">current</Badge>
      ) : (
        <>
          <Badge variant="warning">{behind} behind</Badge>
          <Button size="sm" variant="secondary" className="h-6 shrink-0 px-2" disabled={busy} onClick={onUpdate}>
            Update
          </Button>
        </>
      )}
      {failed && (
        // Clickable, not a tooltip: a build log is many lines and the
        // whole point of showing this badge is that someone can find out
        // WHY. Retry lives in that dialog too - an update can fail after
        // its git pull already succeeded (a rebuild that broke), which
        // leaves the repo reading "up to date" with no Update button to
        // try again with.
        <Badge
          variant="destructive"
          role="button"
          tabIndex={0}
          onClick={onShowLog}
          onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onShowLog()}
          className="cursor-pointer underline decoration-dotted focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none"
        >
          update failed
        </Badge>
      )}
      {!failed && repo.update_status === "succeeded" && repo.update_output && (
        <button
          type="button"
          onClick={onShowLog}
          className="shrink-0 text-muted-foreground underline decoration-dotted hover:text-foreground focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none"
        >
          log
        </button>
      )}
    </div>
  );
}

/** The full output of the last update for one repo on one shuttle.
 *  Read-only apart from Retry, which just queues the same command again. */
function UpdateLogDialog({
  target,
  busy,
  onRetry,
  onClose,
}: {
  target: { shuttle: Shuttle; repo: ShuttleRepoStatus } | null;
  busy: boolean;
  onRetry: () => void;
  onClose: () => void;
}) {
  const repo = target?.repo;
  const failed = repo?.update_status === "failed";
  return (
    <Dialog open={target !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-3xl">
        {target && repo && (
          <>
            <h2 className="text-lg font-semibold">
              {failed ? "Update failed" : "Update log"} — {target.shuttle.name} / {repo.name}
            </h2>
            <p className="mt-1 text-sm text-muted-foreground">
              {repo.update_finished_at
                ? `Finished ${formatWhen(repo.update_finished_at)}.`
                : "Never finished."}{" "}
              This is what the update printed on the shuttle itself.
            </p>
            <pre className="mt-3 max-h-[50vh] overflow-auto rounded-md border bg-muted p-3 font-mono text-xs whitespace-pre-wrap">
              {repo.update_output?.trim() || "The shuttle reported no output."}
            </pre>
            <div className="mt-4 flex justify-end gap-2">
              {repo.update_output && (
                <Button variant="secondary" onClick={() => navigator.clipboard?.writeText(repo.update_output ?? "")}>
                  Copy
                </Button>
              )}
              {failed && (
                <Button variant="secondary" disabled={busy} onClick={onRetry}>
                  Retry update
                </Button>
              )}
              <Button onClick={onClose}>Close</Button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

function RequirementBadge({ status }: { status: string }) {
  if (status === "satisfied") return <Badge variant="success">ok</Badge>;
  if (status === "degraded") return <Badge variant="warning">degraded</Badge>;
  return <Badge variant="destructive">missing</Badge>;
}

function EmptyRow({ colSpan, children }: { colSpan: number; children: React.ReactNode }) {
  return (
    <TableRow>
      <TableCell colSpan={colSpan} className="py-6 text-center text-sm text-muted-foreground">
        {children}
      </TableCell>
    </TableRow>
  );
}

type Section = "overview" | "shuttles" | "boards" | "labs" | "deployments" | "discovery";

const SECTIONS: Section[] = ["overview", "shuttles", "boards", "labs", "deployments", "discovery"];

export default function FleetPage() {
  const { showError, showSuccess } = useToast();

  const [shuttles, setShuttles] = useState<Shuttle[]>([]);
  const [devices, setDevices] = useState<Device[]>([]);
  const [unclaimed, setUnclaimed] = useState<UnclaimedDevice[]>([]);
  const [boards, setBoards] = useState<Board[]>([]);
  const [templates, setTemplates] = useState<LabTemplate[]>([]);
  const [gaps, setGaps] = useState<GapReport[]>([]);
  const [deployments, setDeployments] = useState<Deployment[]>([]);
  const [unused, setUnused] = useState<Device[]>([]);
  const [labs, setLabs] = useState<Lab[]>([]);
  const [collisions, setCollisions] = useState<SerialCollision[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  // In-progress (unsaved) minute values for the per-lab session-length
  // editor below, keyed by lab id - only populated while a row has been
  // touched since the last save/refresh, so every other row keeps
  // reading straight from the server's lab.*_session_duration_seconds.
  const [durationEdits, setDurationEdits] = useState<Record<number, { demo: string; lab: string }>>({});

  const [searchParams, setSearchParams] = useSearchParams();
  const sectionParam = searchParams.get("section");
  const section: Section = (SECTIONS as string[]).includes(sectionParam ?? "")
    ? (sectionParam as Section)
    : "overview";
  const setSection = (next: Section) =>
    setSearchParams(
      (prev) => {
        const params = new URLSearchParams(prev);
        params.set("section", next);
        return params;
      },
      { replace: true },
    );
  const [scan, setScan] = useState<ScanResult | null>(null);
  const [scanning, setScanning] = useState(false);

  // Results of admin-triggered probes, keyed by shuttle id. Held apart
  // from the shuttle list rather than merged into it so a refresh, which
  // only carries a diagnosis for offline nodes, cannot wipe the one an
  // admin just asked for on a node that looks healthy.
  const [diagnoses, setDiagnoses] = useState<Record<number, ShuttleDiagnosis>>({});
  const [issuedToken, setIssuedToken] = useState<{ name: string; token: string } | null>(null);
  const [updateLog, setUpdateLog] = useState<{ shuttle: Shuttle; repo: ShuttleRepoStatus } | null>(null);
  const [claiming, setClaiming] = useState<UnclaimedDevice | null>(null);
  const [newShuttleName, setNewShuttleName] = useState("");
  const [newShuttleAddress, setNewShuttleAddress] = useState("");
  // Which board/shuttle a network-backed endpoint is being set for.
  const [gpioBoard, setGpioBoard] = useState<Board | null>(null);
  const [gapFix, setGapFix] = useState<GapFix | null>(null);
  const [resolvingCollision, setResolvingCollision] = useState<SerialCollision | null>(null);
  const [addressShuttle, setAddressShuttle] = useState<Shuttle | null>(null);
  const [renameTarget, setRenameTarget] = useState<Shuttle | null>(null);
  const [provTarget, setProvTarget] = useState<Shuttle | null>(null);
  const [lastRefresh, setLastRefresh] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  async function refresh() {
    setRefreshing(true);
    try {
      const [s, d, u, b, t, g, dep, un, l, col] = await Promise.all([
        api.getShuttles(),
        api.getFleetDevices(),
        api.getUnclaimedDevices(),
        api.getBoards(),
        api.getTemplates(),
        api.getGaps(),
        api.getDeployments(),
        api.getUnusedDevices(),
        api.getLabs(),
        api.getCollisions(),
      ]);
      setShuttles(s);
      setDevices(d);
      setUnclaimed(u);
      setBoards(b);
      setTemplates(t);
      setGaps(g);
      setDeployments(dep);
      setUnused(un);
      setLabs(l);
      setCollisions(col);
      setLastRefresh(new Date().toISOString());
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load fleet data");
    } finally {
      setRefreshing(false);
    }
  }

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 30_000);
    return () => clearInterval(timer);
  }, []);

  async function handleEnrol(e: FormEvent) {
    e.preventDefault();
    const name = newShuttleName.trim();
    const address = newShuttleAddress.trim();
    if (!name || !address) return;
    setBusy("enrol");
    try {
      const result = await api.enrolShuttle(name, address);
      setIssuedToken({ name: result.shuttle.name, token: result.token });
      setNewShuttleName("");
      setNewShuttleAddress("");
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to enrol shuttle");
    } finally {
      setBusy(null);
    }
  }

  /** Probe a shuttle on demand.
   *
   * Kept separate from the diagnosis the list already carries: that one
   * is passive, cached and only present for a node that is already
   * offline. This one is available on any shuttle, because "the page
   * says online but the lab is dead" is precisely when a per-layer
   * breakdown is worth waiting a couple of seconds for. */
  async function handleDiagnose(shuttle: Shuttle) {
    setBusy(`diag-${shuttle.id}`);
    try {
      const result = await api.diagnoseShuttle(shuttle.id);
      setDiagnoses((prev) => ({ ...prev, [shuttle.id]: result }));
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to diagnose shuttle");
    } finally {
      setBusy(null);
    }
  }

  async function handleRotate(shuttle: Shuttle) {
    if (
      !confirm(
        `Issue a new token for ${shuttle.name}? Its agent stops reporting until you reconfigure it with the new one.`,
      )
    )
      return;
    setBusy(`rotate-${shuttle.id}`);
    try {
      const result = await api.rotateShuttleToken(shuttle.id);
      setIssuedToken({ name: shuttle.name, token: result.token });
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to rotate token");
    } finally {
      setBusy(null);
    }
  }

  async function handleTriggerUpdate(shuttle: Shuttle, repoName: string) {
    // Every board on a shuttle sharing one docker image (true today for
    // cx/civ/cv on fpga-lab:latest) means a "hardware" update restarts
    // all of them, not just the one whose repo change prompted this -
    // said here, once, rather than assuming the admin already knows.
    const message =
      repoName === "hardware"
        ? `Update ${shuttle.name}'s hardware repo? This rebuilds and restarts every board service on this shuttle - including any with a student mid-session.`
        : `Update ${shuttle.name}'s ${repoName} repo? The agent restarts itself to apply it.`;
    if (!confirm(message)) return;

    setBusy(`update-${shuttle.id}-${repoName}`);
    try {
      await api.triggerRepoUpdate(shuttle.id, repoName);
      showSuccess(`Update queued - ${shuttle.name}'s agent will pick it up on its next report`);
      // Whatever the log dialog was showing is about to be replaced by
      // the result of this run, so close it rather than leave the
      // previous attempt's output on screen looking current.
      setUpdateLog(null);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to queue the update");
    } finally {
      setBusy(null);
    }
  }

  function handleAddress(shuttle: Shuttle) {
    setAddressShuttle(shuttle);
    if (!scan && !scanning) void handleScan();
  }

  async function saveAddress(shuttle: Shuttle, address: string) {
    if (!address.trim()) return;
    setBusy(`addr-${shuttle.id}`);
    try {
      await api.setShuttleAddress(shuttle.id, address.trim());
      showSuccess(`${shuttle.name} address set`);
      setAddressShuttle(null);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to set address");
    } finally {
      setBusy(null);
    }
  }

  async function saveRename(shuttle: Shuttle, name: string) {
    if (!name.trim()) return;
    setBusy(`rename-${shuttle.id}`);
    try {
      await api.renameShuttle(shuttle.id, name.trim());
      showSuccess(`Renamed to ${name.trim()}`);
      setRenameTarget(null);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to rename shuttle");
    } finally {
      setBusy(null);
    }
  }

  async function handleRemoveShuttle(shuttle: Shuttle) {
    if (!confirm(`Remove ${shuttle.name} from the fleet? Its recorded devices go with it.`)) return;
    setBusy(`del-${shuttle.id}`);
    try {
      await api.deleteShuttle(shuttle.id);
      showSuccess(`${shuttle.name} removed`);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to remove shuttle");
    } finally {
      setBusy(null);
    }
  }

  async function handleSetCapture(board: Board) {
    const options = captureDevices
      .map((d, i) => `${i + 1}. ${d.usb_serial} (${describeDevice(d.manufacturer, d.product)})`)
      .join("\n");
    const answer = prompt(
      `Which capture card watches ${board.label}?\n\n${options}\n\n` + `Enter the number, or 0 for none.`,
      "1",
    );
    if (answer === null) return;
    const index = Number(answer);
    if (Number.isNaN(index) || index < 0 || index > captureDevices.length) return;

    setBusy(`board-${board.id}`);
    try {
      await api.updateBoard(board.id, {
        video_capture_serial: index === 0 ? "" : (captureDevices[index - 1].usb_serial ?? ""),
      });
      showSuccess(`${board.label} updated`);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to update board");
    } finally {
      setBusy(null);
    }
  }

  function handleSetGpio(board: Board) {
    setGpioBoard(board);
    if (!scan && !scanning) void handleScan();
  }

  // Routes a non-satisfied gap-report result to whichever fix it
  // actually needs. gpio has its own network-endpoint picker already
  // (Discovery, not the device inventory) - reused directly rather than
  // duplicated here, but only when a board already exists to set it on;
  // "no board of this family yet" is the same root cause as an "fpga"
  // gap regardless of which result surfaced it, so both fall through to
  // registering one.
  function openGapFix(g: GapReport, r: RequirementResult) {
    if (r.status === "satisfied") return;
    const board = g.board_id != null ? boards.find((b) => b.id === g.board_id) ?? null : null;

    if (r.type === "gpio" && board) {
      handleSetGpio(board);
      return;
    }
    if (r.type === "video_capture" && board) {
      setGapFix({
        shuttleId: g.shuttle_id,
        shuttleName: g.shuttle_name,
        type: "video_capture",
        message: r.message,
        boardId: board.id,
        boardLabel: board.label,
        family: g.family,
      });
      return;
    }
    if (r.type === "programmer") {
      setGapFix({
        shuttleId: g.shuttle_id,
        shuttleName: g.shuttle_name,
        type: "programmer",
        message: r.message,
        boardId: null,
        boardLabel: null,
        family: g.family,
      });
      return;
    }
    // "fpga" missing, or gpio/video_capture with no board resolved yet.
    setGapFix({
      shuttleId: g.shuttle_id,
      shuttleName: g.shuttle_name,
      type: "fpga",
      message: r.message,
      boardId: null,
      boardLabel: null,
      family: g.family,
    });
  }

  async function saveGpio(board: Board, endpoint: string) {
    setBusy(`board-${board.id}`);
    try {
      // Empty clears it. A non-empty endpoint the network cannot reach is
      // refused by the backend, which is the point of tying this to
      // Discovery - you cannot bind a Pi that is not there.
      await api.updateBoard(board.id, { gpio_endpoint: endpoint.trim() || "" });
      showSuccess(`${board.label} updated`);
      setGpioBoard(null);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to update board");
    } finally {
      setBusy(null);
    }
  }

  async function handleDeleteTemplate(template: LabTemplate) {
    if (!confirm(`Delete template "${template.name}"? Any lab bound to it must be unbound first.`)) return;
    setBusy(`tpl-${template.id}`);
    try {
      await api.deleteTemplate(template.id);
      showSuccess(`Template ${template.name} deleted`);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to delete template");
    } finally {
      setBusy(null);
    }
  }

  async function handleDeleteBoard(board: Board) {
    if (!confirm(`Deregister "${board.label}"? The hardware stays; only its registration is removed.`)) return;
    setBusy(`board-${board.id}`);
    try {
      await api.deleteBoard(board.id);
      showSuccess(`${board.label} deregistered`);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to deregister board");
    } finally {
      setBusy(null);
    }
  }

  async function handleToggleDeployment(deployment: Deployment) {
    setBusy(`dep-${deployment.id}`);
    try {
      await api.setDeploymentEnabled(deployment.id, !deployment.is_enabled);
      showSuccess(
        deployment.is_enabled
          ? `${deployment.lab_name} taken out of service`
          : `${deployment.lab_name} back in service`,
      );
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to update deployment");
    } finally {
      setBusy(null);
    }
  }

  async function handleUnbind(deployment: Deployment) {
    if (
      !confirm(
        `Unbind ${deployment.lab_name} from ${deployment.board_label}?\n\n` +
          `The lab reverts to its static address and stops being governed by the inventory.`,
      )
    )
      return;
    setBusy(`dep-${deployment.id}`);
    try {
      const result = await api.deleteDeployment(deployment.id);
      showSuccess(result.message);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to unbind");
    } finally {
      setBusy(null);
    }
  }

  async function handleScan() {
    setScanning(true);
    try {
      setScan(await api.scanNetwork());
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Scan failed");
    } finally {
      setScanning(false);
    }
  }

  const captureDevices = devices.filter((d) => d.kind === "video_capture");
  // Serials an agent is reporting right now - so the Boards table can
  // show whether a recorded programmer/capture is still physically there.
  const presentSerials = new Set(devices.map((d) => d.usb_serial).filter(Boolean) as string[]);
  // Pis usable as GPIO endpoints, and hosts usable as shuttle addresses,
  // straight from the last network scan.
  const discoveredGpio = (scan?.hosts ?? [])
    .filter((h) => h.kind === "raspberry_pi" && h.open_ports.includes(20000))
    .map((h) => ({ value: `${h.ip}:20000`, label: `Raspberry Pi ${h.ip}`, note: h.note ?? undefined }));
  const discoveredAddresses = (scan?.hosts ?? [])
    .filter((h) => h.kind === "proxmox" || h.kind === "host")
    .map((h) => ({ value: h.ip, label: h.ip, note: h.vendor }));
  const knownSignatures = Array.from(
    new Set(devices.filter((d) => d.kind === "programmer" && d.signature).map((d) => d.signature as string)),
  ).sort();
  const onlineCount = shuttles.filter((s) => s.status === "online").length;
  const blockedGaps = gaps.filter((g) => !g.deployable);
  const readyLabs = gaps.filter((g) => g.deployable).length;
  const withdrawn = deployments.filter((d) => !d.available);

  // The one list that makes the overview worth opening: everything that
  // wants a human, each linking to the section where it is fixed.
  const attention: { text: string; section: Section }[] = [];
  unclaimed.forEach((u) =>
    attention.push({ text: `New hardware on ${u.shuttle_name}: ${u.usb_serial} — register it as a board`, section: "shuttles" }),
  );
  // "Stopped reporting" is what the portal noticed, not what went wrong.
  // Once a probe has come back, say which layer actually broke - that is
  // the difference between "go look at shuttle13" and "check its cable".
  shuttles
    .filter((s) => s.status === "offline")
    .forEach((s) =>
      attention.push({
        text: s.diagnosis
          ? `${s.name} stopped reporting — ${s.diagnosis.headline}`
          : `${s.name} has stopped reporting — probing it now`,
        section: "shuttles",
      }),
    );
  shuttles.filter((s) => !s.address).forEach((s) => attention.push({ text: `${s.name} has no address set`, section: "shuttles" }));
  // Only the families whose own templates actually ask for a capture
  // card - a board whose family never needs one (Arty Z7's template has
  // no video_capture requirement at all) is not missing anything by
  // lacking a serial here, and flagging it anyway is exactly the "the
  // template exists, so it must be filled" assumption this list should
  // not make.
  const familiesNeedingCapture = new Set(
    templates
      .filter((t) => t.requirements.some((r) => r.type === "video_capture"))
      .map((t) => fpgaFamilyOf(t.requirements))
      .filter((f): f is string => f !== null),
  );
  boards
    .filter((b) => familiesNeedingCapture.has(b.family) && !b.video_capture_serial)
    .forEach((b) => attention.push({ text: `${b.label} has no capture card recorded`, section: "boards" }));
  blockedGaps.forEach((g) =>
    attention.push({ text: `${g.template_name} on ${g.shuttle_name}: ${g.missing_count} unmet requirement${g.missing_count === 1 ? "" : "s"}`, section: "labs" }),
  );
  withdrawn.forEach((d) => attention.push({ text: `${d.lab_name} withdrawn — ${d.reason}`, section: "deployments" }));
  // Distinct from `withdrawn`: the periodic health check can say a
  // board is present and signalling and still be wrong, because it has
  // no way to see a real session fail to initialize. Without this, that
  // kind of failure is only visible to the student who hit it.
  deployments
    .filter((d) => d.last_access_error)
    .forEach((d) =>
      attention.push({
        text: `${d.lab_name}: last access attempt failed — ${d.last_access_error}`,
        section: "deployments",
      }),
    );

  const NAV: { id: Section; label: string; badge?: number; alert?: boolean }[] = [
    { id: "overview", label: "Overview", badge: attention.length || undefined, alert: attention.length > 0 },
    { id: "shuttles", label: "Shuttles", badge: shuttles.length || undefined, alert: unclaimed.length > 0 },
    { id: "boards", label: "Boards", badge: boards.length || undefined, alert: collisions.length > 0 },
    { id: "labs", label: "Labs", badge: templates.length || undefined, alert: blockedGaps.length > 0 },
    { id: "deployments", label: "Deployments", badge: deployments.length || undefined, alert: withdrawn.length > 0 },
    { id: "discovery", label: "Discovery" },
  ];

  return (
    <div className="mx-auto max-w-7xl px-6 py-8">
      <AdminNav />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Fleet</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {shuttles.length} shuttle{shuttles.length === 1 ? "" : "s"} ({onlineCount} online) ·{" "}
            {boards.length} board{boards.length === 1 ? "" : "s"} · {readyLabs}/{gaps.length || 0} labs ready
          </p>
        </div>
        <div className="flex items-center gap-3 text-sm">
          <span className="text-xs text-muted-foreground">updated {formatWhen(lastRefresh)}</span>
          <Button variant="outline" size="sm" onClick={refresh} disabled={refreshing}>
            {refreshing ? "Refreshing…" : "Refresh"}
          </Button>
          <Button asChild variant="outline" size="sm">
            <Link to="/admin/fleet/graph">Topology view →</Link>
          </Button>
        </div>
      </div>

      {collisions.length > 0 && (
        <div className="mt-4 space-y-2">
          {collisions.map((c) => (
            <div
              key={`${c.kind}-${c.usb_serial}`}
              className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-destructive/50 bg-destructive/10 px-4 py-2.5 text-sm"
            >
              <span>
                <span className="font-medium">USB kimlik çakışması:</span>{" "}
                <span className="font-mono text-xs">{c.usb_serial}</span> şu anda{" "}
                {c.occurrences.length} farklı yerde aktif görünüyor (
                {c.occurrences.map((o) => o.shuttle_name).join(", ")}). Sistem bunları birbirinden
                ayırt edemiyor.
              </span>
              <Button size="sm" variant="destructive" onClick={() => setResolvingCollision(c)}>
                Çöz
              </Button>
            </div>
          ))}
        </div>
      )}

      <div className="mt-6 flex flex-col gap-6 md:flex-row">
        {/* Sidebar */}
        <nav className="flex shrink-0 gap-1 overflow-x-auto md:w-48 md:flex-col md:overflow-visible">
          {NAV.map((item) => {
            const active = section === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setSection(item.id)}
                className={`flex items-center justify-between gap-2 whitespace-nowrap rounded-md px-3 py-2 text-sm font-medium transition-colors ${
                  active ? "bg-secondary text-foreground" : "text-muted-foreground hover:bg-secondary/60 hover:text-foreground"
                }`}
              >
                <span className="flex items-center gap-1.5">
                  {item.alert && (
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--warning)" }} />
                  )}
                  {item.label}
                </span>
                {item.badge != null && (
                  <span className="rounded-full bg-muted px-1.5 text-[10px] font-semibold text-muted-foreground">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* Detail pane */}
        <div className="min-w-0 flex-1 space-y-6">
          {/* -------------------------------- Overview -------------------------------- */}
          {section === "overview" && (
            <>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <Tile label="Shuttles" value={`${onlineCount}/${shuttles.length}`} sub="online" onClick={() => setSection("shuttles")} />
                <Tile label="Boards" value={String(boards.length)} sub="registered" onClick={() => setSection("boards")} />
                <Tile label="Labs ready" value={`${readyLabs}/${gaps.length || 0}`} sub="deployable" onClick={() => setSection("labs")} />
                <Tile
                  label="Attention"
                  value={String(attention.length)}
                  sub={attention.length ? "to resolve" : "all clear"}
                  alert={attention.length > 0}
                />
              </div>

              <Card>
                <CardHeader>
                  <CardTitle>Needs attention</CardTitle>
                </CardHeader>
                <CardContent>
                  {attention.length === 0 ? (
                    <p className="py-4 text-center text-sm text-muted-foreground">
                      Nothing to resolve — every shuttle is reporting, every board is complete, and no lab is blocked.
                    </p>
                  ) : (
                    <ul className="space-y-1.5">
                      {attention.map((a, i) => (
                        <li key={i}>
                          <button
                            onClick={() => setSection(a.section)}
                            className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-secondary/60"
                          >
                            <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--warning)" }} />
                            <span className="flex-1">{a.text}</span>
                            <span className="text-xs text-muted-foreground">{a.section} →</span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Find hardware on the network</CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="mb-3 text-sm text-muted-foreground">
                    Scan the lab network for Raspberry Pis and shuttles — like a Wi-Fi scan, for wiring things up.
                  </p>
                  <Button size="sm" onClick={() => setSection("discovery")}>
                    Open Discovery →
                  </Button>
                </CardContent>
              </Card>
            </>
          )}

          {/* -------------------------------- Shuttles -------------------------------- */}
          {section === "shuttles" && (
            <>
              {unclaimed.length > 0 && (
                <Card className="border-warning-muted-foreground/40">
                  <CardHeader>
                    <CardTitle>
                      New hardware detected
                      <Badge variant="warning" className="ml-2">
                        {unclaimed.length}
                      </Badge>
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="mb-3 text-sm text-muted-foreground">
                      A programmer is attached that no board claims yet. An IDCODE identifies the chip, not the board
                      it sits on — so which board this is has to be recorded by a person, once.
                    </p>
                    <div className="overflow-x-auto">
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Serial</TableHead>
                            <TableHead>Device</TableHead>
                            <TableHead>Shuttle</TableHead>
                            <TableHead>JTAG</TableHead>
                            <TableHead>Seen</TableHead>
                            <TableHead />
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {unclaimed.map((d) => (
                            <TableRow key={d.device_id}>
                              <TableCell className="font-mono text-xs">{d.usb_serial}</TableCell>
                              <TableCell>{describeDevice(d.manufacturer, d.product)}</TableCell>
                              <TableCell className="text-muted-foreground">{d.shuttle_name}</TableCell>
                              <TableCell className="font-mono text-xs text-muted-foreground">
                                {d.jtag_chain?.length ? d.jtag_chain.map((c) => c.idcode).join(", ") : "not probed"}
                              </TableCell>
                              <TableCell className="text-muted-foreground">{formatWhen(d.first_seen_at)}</TableCell>
                              <TableCell className="text-right">
                                <Button size="sm" onClick={() => setClaiming(d)}>
                                  Register as board
                                </Button>
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  </CardContent>
                </Card>
              )}

              <Card>
                <CardHeader>
                  <CardTitle>Shuttles</CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="overflow-x-auto">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Name</TableHead>
                          <TableHead>Status</TableHead>
                          <TableHead>Address</TableHead>
                          <TableHead>Devices</TableHead>
                          <TableHead>Agent</TableHead>
                          <TableHead>Repos</TableHead>
                          <TableHead>Last report</TableHead>
                          <TableHead />
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {shuttles.length === 0 ? (
                          <EmptyRow colSpan={8}>No shuttles yet. Enrol one below, then install the agent on it.</EmptyRow>
                        ) : (
                          shuttles.map((s) => (
                            <Fragment key={s.id}>
                            <TableRow>
                              <TableCell className="font-medium">
                                {s.name}
                                {s.role === "master" && (
                                  <Badge variant="outline" className="ml-2">
                                    master
                                  </Badge>
                                )}
                              </TableCell>
                              <TableCell>
                                <StatusBadge status={s.status} />
                              </TableCell>
                              <TableCell className="font-mono text-xs">
                                {s.address ? s.address : <span className="text-warning-muted-foreground">not set</span>}
                                {s.hostname && <span className="block text-[10px] text-muted-foreground">{s.hostname}</span>}
                              </TableCell>
                              <TableCell>{s.device_count}</TableCell>
                              <TableCell className="text-muted-foreground">{s.agent_version ?? "—"}</TableCell>
                              <TableCell className="min-w-[180px]">
                                {s.repos.length === 0 ? (
                                  <span className="text-xs text-muted-foreground">none configured</span>
                                ) : (
                                  <div className="space-y-1">
                                    {s.repos.map((repo) => (
                                      <RepoStatusCell
                                        key={repo.name}
                                        repo={repo}
                                        busy={busy === `update-${s.id}-${repo.name}`}
                                        onUpdate={() => handleTriggerUpdate(s, repo.name)}
                                        onShowLog={() => setUpdateLog({ shuttle: s, repo })}
                                      />
                                    ))}
                                  </div>
                                )}
                              </TableCell>
                              <TableCell className="text-muted-foreground">{formatWhen(s.last_report_at)}</TableCell>
                              <TableCell className="text-right">
                                <div className="flex justify-end gap-2">
                                  <Button size="sm" variant="secondary" disabled={busy === `rename-${s.id}`} onClick={() => setRenameTarget(s)}>
                                    Rename
                                  </Button>
                                  <Button size="sm" variant="secondary" disabled={busy === `addr-${s.id}`} onClick={() => handleAddress(s)}>
                                    Set address
                                  </Button>
                                  <Button size="sm" variant="secondary" disabled={busy === `rotate-${s.id}`} onClick={() => handleRotate(s)}>
                                    New token
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    disabled={busy === `diag-${s.id}`}
                                    title="Probe this shuttle layer by layer and name what is actually broken"
                                    onClick={() => handleDiagnose(s)}
                                  >
                                    {busy === `diag-${s.id}` ? "Probing…" : "Diagnose"}
                                  </Button>
                                  <Button
                                    size="sm"
                                    disabled={s.role === "master"}
                                    title={s.role === "master" ? "The master runs the portal — provision new shuttles instead" : undefined}
                                    onClick={() => setProvTarget(s)}
                                  >
                                    Provision
                                  </Button>
                                  <Button size="sm" variant="destructive" disabled={busy === `del-${s.id}`} onClick={() => handleRemoveShuttle(s)}>
                                    Remove
                                  </Button>
                                </div>
                              </TableCell>
                            </TableRow>
                            {/* An admin-triggered probe wins over the
                                passive one: it is both newer and the
                                answer to a question someone just asked. */}
                            {(diagnoses[s.id] ?? s.diagnosis) && (
                              <TableRow>
                                <TableCell colSpan={8} className="pt-0">
                                  <DiagnosisPanel diagnosis={diagnoses[s.id] ?? (s.diagnosis as ShuttleDiagnosis)} />
                                </TableCell>
                              </TableRow>
                            )}
                            </Fragment>
                          ))
                        )}
                      </TableBody>
                    </Table>
                  </div>

                  <form onSubmit={handleEnrol} className="mt-4 flex flex-wrap items-end gap-2">
                    <div className="grow">
                      <Label htmlFor="shuttle-name">Name</Label>
                      <Input id="shuttle-name" value={newShuttleName} onChange={(e) => setNewShuttleName(e.target.value)} placeholder="pc-3vrl07" />
                    </div>
                    <div className="grow">
                      <Label htmlFor="shuttle-address">Address</Label>
                      <Input
                        id="shuttle-address"
                        value={newShuttleAddress}
                        onChange={(e) => setNewShuttleAddress(e.target.value)}
                        placeholder="10.30.70.23"
                      />
                    </div>
                    <Button type="submit" disabled={busy === "enrol" || !newShuttleName.trim() || !newShuttleAddress.trim()}>
                      Enrol
                    </Button>
                  </form>
                  <p className="mt-2 text-xs text-muted-foreground">
                    Enrolling issues an agent token, shown once. A machine cannot add itself to the fleet. The
                    address is where this shuttle's lab containers are reached — student browsers are sent here,
                    so it has to be known now, not added later.
                  </p>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Attached hardware</CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="overflow-x-auto">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Serial</TableHead>
                          <TableHead>Device</TableHead>
                          <TableHead>Role</TableHead>
                          <TableHead>Port</TableHead>
                          <TableHead>Used by</TableHead>
                          <TableHead>Status</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {devices.length === 0 ? (
                          <EmptyRow colSpan={6}>
                            Nothing reported yet. An enrolled shuttle only appears here once its agent is installed and running.
                          </EmptyRow>
                        ) : (
                          devices.map((d) => {
                            const board = boards.find(
                              (b) => b.programmer_serial === d.usb_serial || b.video_capture_serial === d.usb_serial,
                            );
                            return (
                              <TableRow key={d.id}>
                                <TableCell className="font-mono text-xs">
                                  {d.usb_serial ?? <span className="text-muted-foreground">none</span>}
                                </TableCell>
                                <TableCell>{describeDevice(d.manufacturer, d.product)}</TableCell>
                                <TableCell>
                                  <Badge variant="outline">{d.kind.replace("_", " ")}</Badge>
                                </TableCell>
                                <TableCell className="font-mono text-xs text-muted-foreground">{d.sysfs_path}</TableCell>
                                <TableCell>
                                  {board ? board.label : <span className="text-muted-foreground">not claimed</span>}
                                </TableCell>
                                <TableCell>
                                  {/* Every reported device is connected right now (the list
                                      only shows present ones); a capture card additionally
                                      says whether an HDMI signal is arriving. */}
                                  {d.kind === "video_capture" ? (
                                    d.has_video_signal === true ? (
                                      <Badge variant="success">signal</Badge>
                                    ) : d.has_video_signal === false ? (
                                      <Badge variant="destructive">no signal</Badge>
                                    ) : (
                                      <Badge variant="outline">signal unknown</Badge>
                                    )
                                  ) : (
                                    <Badge variant="success">connected</Badge>
                                  )}
                                </TableCell>
                              </TableRow>
                            );
                          })
                        )}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>
            </>
          )}

          {/* -------------------------------- Boards -------------------------------- */}
          {section === "boards" && (
            <Card>
              <CardHeader>
                <CardTitle>Boards</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Label</TableHead>
                        <TableHead>Family</TableHead>
                        <TableHead>Programmer serial</TableHead>
                        <TableHead>Currently on</TableHead>
                        <TableHead>Capture</TableHead>
                        <TableHead>GPIO</TableHead>
                        <TableHead />
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {boards.length === 0 ? (
                        <EmptyRow colSpan={7}>No boards registered. They appear here once you claim a detected programmer.</EmptyRow>
                      ) : (
                        boards.map((b) => (
                          <TableRow key={b.id}>
                            <TableCell className="font-medium">{b.label}</TableCell>
                            <TableCell>{familyLabel(b.family)}</TableCell>
                            <TableCell className="font-mono text-xs">
                              {b.programmer_serial}
                              {presentSerials.has(b.programmer_serial) ? (
                                <span className="ml-1.5 align-middle text-[10px] font-semibold" style={{ color: "var(--success)" }}>● present</span>
                              ) : (
                                <span className="ml-1.5 align-middle text-[10px] font-semibold" style={{ color: "var(--destructive)" }}>● absent</span>
                              )}
                            </TableCell>
                            <TableCell>
                              {b.shuttle_name ? b.shuttle_name : <span className="text-muted-foreground">not attached</span>}
                            </TableCell>
                            <TableCell className="font-mono text-xs">
                              {b.video_capture_serial ? (
                                <>
                                  {b.video_capture_serial}
                                  {presentSerials.has(b.video_capture_serial) ? (
                                    <span className="ml-1.5 align-middle text-[10px] font-semibold" style={{ color: "var(--success)" }}>● present</span>
                                  ) : (
                                    <span className="ml-1.5 align-middle text-[10px] font-semibold" style={{ color: "var(--destructive)" }}>● absent</span>
                                  )}
                                </>
                              ) : (
                                <span className="text-warning-muted-foreground">not set</span>
                              )}
                            </TableCell>
                            <TableCell className="font-mono text-xs text-muted-foreground">{b.gpio_endpoint ?? "—"}</TableCell>
                            <TableCell className="text-right">
                              <div className="flex justify-end gap-2">
                                <Button size="sm" variant="secondary" disabled={busy === `board-${b.id}` || captureDevices.length === 0} onClick={() => handleSetCapture(b)}>
                                  Set capture
                                </Button>
                                <Button size="sm" variant="secondary" disabled={busy === `board-${b.id}`} onClick={() => handleSetGpio(b)}>
                                  Set GPIO
                                </Button>
                                <Button size="sm" variant="destructive" disabled={busy === `board-${b.id}`} onClick={() => handleDeleteBoard(b)}>
                                  Deregister
                                </Button>
                              </div>
                            </TableCell>
                          </TableRow>
                        ))
                      )}
                    </TableBody>
                  </Table>
                </div>
              </CardContent>
            </Card>
          )}

          {/* -------------------------------- Labs -------------------------------- */}
          {section === "labs" && (
            <>
              <Card>
                <CardHeader>
                  <CardTitle>Lab templates</CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="mb-3 text-sm text-muted-foreground">
                    A template states what a lab needs, once — creating one describes a possible lab, it does not
                    commit any shuttle to providing it. Below, the system compares it only against shuttles that
                    actually have the board it names; one with no such board yet has nothing to report.
                  </p>
                  <div className="overflow-x-auto">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Name</TableHead>
                          <TableHead>Requires</TableHead>
                          <TableHead />
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {templates.length === 0 ? (
                          <EmptyRow colSpan={3}>No templates yet. Until one exists there is nothing to check hardware against.</EmptyRow>
                        ) : (
                          templates.map((t) => (
                            <TableRow key={t.id}>
                              <TableCell>
                                <div className="font-medium">{t.name}</div>
                                {t.description && <div className="text-xs text-muted-foreground">{t.description}</div>}
                              </TableCell>
                              <TableCell>
                                <div className="flex flex-wrap gap-1.5">
                                  {t.requirements.map((r, i) => {
                                    const d = describeRequirement(r);
                                    return (
                                      <Badge key={i} variant="outline" title={d.detail}>
                                        {d.label}: {d.detail}
                                      </Badge>
                                    );
                                  })}
                                </div>
                              </TableCell>
                              <TableCell className="text-right">
                                <Button size="sm" variant="destructive" disabled={busy === `tpl-${t.id}`} onClick={() => handleDeleteTemplate(t)}>
                                  Delete
                                </Button>
                              </TableCell>
                            </TableRow>
                          ))
                        )}
                      </TableBody>
                    </Table>
                  </div>
                  <TemplateForm signatures={knownSignatures} onDone={refresh} />
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>
                    Lab readiness
                    {blockedGaps.length > 0 && (
                      <Badge variant="destructive" className="ml-2">
                        {blockedGaps.length} blocked
                      </Badge>
                    )}
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  {gaps.length === 0 ? (
                    <p className="py-4 text-center text-sm text-muted-foreground">
                      No lab templates defined yet — a template says what a lab requires, and this is where the answer to
                      "what is missing" appears.
                    </p>
                  ) : (
                    <div className="space-y-4">
                      {gaps.map((g) => (
                        <div key={`${g.template_id}-${g.shuttle_id}`} className="rounded-lg border p-4">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="font-medium">
                              {g.template_name}
                              <span className="text-muted-foreground"> on {g.shuttle_name}</span>
                            </div>
                            {g.deployable ? (
                              <Badge variant="success">deployable</Badge>
                            ) : (
                              <Badge variant="destructive">
                                {g.missing_count} unmet requirement{g.missing_count === 1 ? "" : "s"}
                              </Badge>
                            )}
                          </div>
                          <ul className="mt-3 space-y-1.5">
                            {g.results.map((r, i) => (
                              <li key={i} className="flex flex-wrap items-center gap-2 text-sm">
                                <RequirementBadge status={r.status} />
                                <span className="font-mono text-xs text-muted-foreground">{r.type}</span>
                                <span className={r.status === "satisfied" ? "text-muted-foreground" : "text-foreground"}>
                                  {r.message}
                                </span>
                                {r.status !== "satisfied" && (
                                  <Button size="sm" variant="secondary" className="ml-auto" onClick={() => openGapFix(g, r)}>
                                    Fix
                                  </Button>
                                )}
                              </li>
                            ))}
                          </ul>
                        </div>
                      ))}
                    </div>
                  )}
                </CardContent>
              </Card>
            </>
          )}

          {/* -------------------------------- Deployments -------------------------------- */}
          {section === "deployments" && (
            <>
              <Card>
                <CardHeader>
                  <CardTitle>Labs &amp; serving</CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="mb-3 text-sm text-muted-foreground">
                    A lab is served only when it is <strong className="font-semibold text-foreground">bound to a board</strong>
                    whose hardware is currently fit: the address is resolved from wherever the board actually is, and the
                    lab is withdrawn automatically the moment its hardware fails. An <strong className="font-semibold text-foreground">unbound</strong>
                    lab is not offered to students at all. Bind a lab below to serve it.
                  </p>
                  <div className="overflow-x-auto">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Lab</TableHead>
                          <TableHead>Serving from</TableHead>
                          <TableHead>Served</TableHead>
                          <TableHead>Published</TableHead>
                          <TableHead>Session length (min)</TableHead>
                          <TableHead>State</TableHead>
                          <TableHead />
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {labs.length === 0 ? (
                          <EmptyRow colSpan={7}>No labs in the catalogue.</EmptyRow>
                        ) : (
                          labs.map((lab) => {
                            const dep = deployments.find((d) => d.lab_id === lab.id);
                            return (
                              <TableRow key={lab.id}>
                                <TableCell className="font-medium">{lab.name}</TableCell>
                                <TableCell>
                                  {dep ? (
                                    <span>
                                      {dep.board_label}
                                      <span className="text-muted-foreground"> :{dep.port}</span>
                                    </span>
                                  ) : (
                                    <span className="text-muted-foreground">static address</span>
                                  )}
                                </TableCell>
                                <TableCell>
                                  {dep && dep.available ? (
                                    <Badge variant="success">yes</Badge>
                                  ) : dep ? (
                                    <Badge variant="destructive">withdrawn</Badge>
                                  ) : (
                                    <Badge variant="outline">no</Badge>
                                  )}
                                </TableCell>
                                <TableCell>
                                  <Button
                                    size="sm"
                                    variant={lab.is_public ? "default" : "outline"}
                                    className={lab.is_public ? "bg-green-600 hover:bg-green-700 text-white text-xs px-2 py-0.5" : "text-xs px-2 py-0.5"}
                                    disabled={busy === `pub-${lab.id}`}
                                    onClick={async () => {
                                      setBusy(`pub-${lab.id}`);
                                      try {
                                        await api.publishLab(lab.id, !lab.is_public);
                                        showSuccess(lab.is_public ? `${lab.name} hidden from students` : `${lab.name} published to students`);
                                        refresh();
                                      } catch (err) {
                                        showError(err instanceof api.ApiError ? err.message : "Failed to toggle visibility");
                                      } finally {
                                        setBusy(null);
                                      }
                                    }}
                                  >
                                    {lab.is_public ? "Public" : "Hidden"}
                                  </Button>
                                </TableCell>
                                <TableCell>
                                  {(() => {
                                    // Falls back to the app-wide default
                                    // (2 min demo / 5 min lab - see
                                    // config.py) whenever this lab has no
                                    // per-lab override yet, so the field
                                    // always shows the duration actually
                                    // in effect right now, not a blank.
                                    const edit = durationEdits[lab.id];
                                    const demoMin =
                                      edit?.demo ??
                                      String(Math.round((lab.demo_session_duration_seconds ?? 120) / 60));
                                    const labMin =
                                      edit?.lab ??
                                      String(Math.round((lab.lab_session_duration_seconds ?? 300) / 60));
                                    return (
                                      <div className="flex items-end gap-1.5">
                                        <div className="flex flex-col gap-0.5">
                                          <Label className="text-[10px] font-normal text-muted-foreground">
                                            Demo
                                          </Label>
                                          <Input
                                            type="number"
                                            min={1}
                                            max={180}
                                            className="h-7 w-14 px-1.5 text-xs"
                                            value={demoMin}
                                            onChange={(e) =>
                                              setDurationEdits((prev) => ({
                                                ...prev,
                                                [lab.id]: { demo: e.target.value, lab: labMin },
                                              }))
                                            }
                                          />
                                        </div>
                                        <div className="flex flex-col gap-0.5">
                                          <Label className="text-[10px] font-normal text-muted-foreground">
                                            Lab
                                          </Label>
                                          <Input
                                            type="number"
                                            min={1}
                                            max={180}
                                            className="h-7 w-14 px-1.5 text-xs"
                                            value={labMin}
                                            onChange={(e) =>
                                              setDurationEdits((prev) => ({
                                                ...prev,
                                                [lab.id]: { demo: demoMin, lab: e.target.value },
                                              }))
                                            }
                                          />
                                        </div>
                                        <Button
                                          size="sm"
                                          variant="secondary"
                                          className="h-7 px-2 text-xs"
                                          disabled={busy === `dur-${lab.id}`}
                                          onClick={async () => {
                                            const demoSeconds = Math.round(Number(demoMin) * 60);
                                            const labSeconds = Math.round(Number(labMin) * 60);
                                            if (
                                              !Number.isFinite(demoSeconds) ||
                                              demoSeconds < 10 ||
                                              !Number.isFinite(labSeconds) ||
                                              labSeconds < 10
                                            ) {
                                              showError("Enter a valid number of minutes for both Demo and Lab.");
                                              return;
                                            }
                                            setBusy(`dur-${lab.id}`);
                                            try {
                                              await api.updateLabDurations(lab.id, demoSeconds, labSeconds);
                                              showSuccess(`${lab.name} session lengths updated`);
                                              setDurationEdits((prev) => {
                                                const next = { ...prev };
                                                delete next[lab.id];
                                                return next;
                                              });
                                              refresh();
                                            } catch (err) {
                                              showError(
                                                err instanceof api.ApiError
                                                  ? err.message
                                                  : "Failed to update session lengths",
                                              );
                                            } finally {
                                              setBusy(null);
                                            }
                                          }}
                                        >
                                          Save
                                        </Button>
                                      </div>
                                    );
                                  })()}
                                </TableCell>
                                <TableCell>
                                  {!dep ? (
                                    <span className="text-xs" style={{ color: "var(--warning)" }}>not served — bind a board</span>
                                  ) : dep.available ? (
                                    <div className="flex flex-col gap-0.5">
                                      <Badge variant="success" className="w-fit">serving</Badge>
                                      <span className="font-mono text-[10px] text-muted-foreground">{dep.backend_url}</span>
                                      {dep.last_access_error && (
                                        <span className="text-xs" style={{ color: "var(--warning)" }}>
                                          last access attempt failed: {dep.last_access_error}
                                        </span>
                                      )}
                                    </div>
                                  ) : (
                                    <div className="flex flex-col gap-0.5">
                                      <Badge variant="destructive" className="w-fit">withdrawn</Badge>
                                      <span className="text-xs text-muted-foreground">{dep.reason}</span>
                                    </div>
                                  )}
                                </TableCell>
                                <TableCell className="text-right">
                                  {dep ? (
                                    <div className="flex justify-end gap-2">
                                      <Button size="sm" variant="secondary" disabled={busy === `dep-${dep.id}`} onClick={() => handleToggleDeployment(dep)}>
                                        {dep.is_enabled ? "Pause" : "Resume"}
                                      </Button>
                                      <Button size="sm" variant="destructive" disabled={busy === `dep-${dep.id}`} onClick={() => handleUnbind(dep)}>
                                        Unbind
                                      </Button>
                                    </div>
                                  ) : (
                                    <span className="text-xs text-muted-foreground">bind below to monitor</span>
                                  )}
                                </TableCell>
                              </TableRow>
                            );
                          })
                        )}
                      </TableBody>
                    </Table>
                  </div>
                  <DeploymentForm labs={labs} templates={templates} boards={boards} deployments={deployments} onDone={refresh} />
                </CardContent>
              </Card>

              {unused.length > 0 && (
                <Card>
                  <CardHeader>
                    <CardTitle>Unused hardware</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="mb-3 text-sm text-muted-foreground">
                      Attached, but no lab template asks for it — worth knowing before anyone buys another.
                    </p>
                    <ul className="space-y-1 text-sm">
                      {unused.map((d) => (
                        <li key={d.id} className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs">{d.usb_serial ?? d.sysfs_path}</span>
                          <span className="text-muted-foreground">{describeDevice(d.manufacturer, d.product)}</span>
                        </li>
                      ))}
                    </ul>
                  </CardContent>
                </Card>
              )}
            </>
          )}

          {/* -------------------------------- Discovery -------------------------------- */}
          {section === "discovery" && (
            <Card>
              <CardHeader>
                <CardTitle>Discovery</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="max-w-xl text-sm text-muted-foreground">
                    Scan the lab network for what isn't a USB device — the Raspberry Pis that drive board switches, other
                    shuttles, any reachable host. Read-only; it only opens and closes a connection, nothing is sent.
                  </p>
                  <Button onClick={handleScan} disabled={scanning}>
                    {scanning ? "Scanning…" : scan ? "Scan again" : "Scan network"}
                  </Button>
                </div>

                {scan && (
                  <>
                    <p className="mt-4 text-xs text-muted-foreground">
                      {scan.subnet} · {scan.hosts.length} host{scan.hosts.length === 1 ? "" : "s"} · {scan.duration_ms} ms
                    </p>
                    <div className="mt-2 overflow-x-auto">
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Address</TableHead>
                            <TableHead>What</TableHead>
                            <TableHead>Open ports</TableHead>
                            <TableHead>MAC</TableHead>
                            <TableHead>Note</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {scan.hosts.map((h) => (
                            <TableRow key={h.ip}>
                              <TableCell className="font-mono text-xs">{h.ip}</TableCell>
                              <TableCell>
                                <KindBadge kind={h.kind} />
                                <span className="ml-2 text-xs text-muted-foreground">{h.vendor}</span>
                              </TableCell>
                              <TableCell className="font-mono text-xs text-muted-foreground">
                                {h.open_ports.length ? h.open_ports.join(", ") : "—"}
                              </TableCell>
                              <TableCell className="font-mono text-[10px] text-muted-foreground">{h.mac ?? "—"}</TableCell>
                              <TableCell className="text-xs">
                                {h.note ? <span className="text-foreground">{h.note}</span> : <span className="text-muted-foreground">—</span>}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                    <p className="mt-3 text-xs text-muted-foreground">
                      A Pi flagged "usable as a GPIO endpoint" can be wired to a board from the Boards section with Set GPIO.
                    </p>
                  </>
                )}

                {!scan && !scanning && (
                  <p className="py-8 text-center text-sm text-muted-foreground">
                    No scan yet. It takes a couple of seconds and only touches the portal's own subnet.
                  </p>
                )}
              </CardContent>
            </Card>
          )}
        </div>
      </div>

      <ClaimBoardDialog
        device={claiming}
        captureOptions={captureDevices}
        gpioOptions={discoveredGpio}
        hasScan={scan !== null}
        scanning={scanning}
        onScan={handleScan}
        onClose={() => setClaiming(null)}
        onDone={refresh}
      />
      <TokenDialog issued={issuedToken} onClose={() => setIssuedToken(null)} />
      <UpdateLogDialog
        target={updateLog}
        busy={updateLog !== null && busy === `update-${updateLog.shuttle.id}-${updateLog.repo.name}`}
        onRetry={() => updateLog && void handleTriggerUpdate(updateLog.shuttle, updateLog.repo.name)}
        onClose={() => setUpdateLog(null)}
      />
      <GapFixDialog gap={gapFix} onClose={() => setGapFix(null)} onDone={refresh} />
      <CollisionResolveDialog
        collision={resolvingCollision}
        boards={boards}
        families={FAMILIES}
        onClose={() => setResolvingCollision(null)}
        onDone={refresh}
      />
      <PickerDialog
        open={gpioBoard !== null}
        title={gpioBoard ? `GPIO controller for ${gpioBoard.label}` : ""}
        description="The Raspberry Pi that drives this board's switches. Pick one Discovery found, or type an address — the network is checked before it is saved, so a Pi that isn't there is refused."
        options={discoveredGpio}
        current={gpioBoard?.gpio_endpoint ?? ""}
        manualPlaceholder="10.30.70.50:20000"
        hasScan={scan !== null}
        scanning={scanning}
        onScan={handleScan}
        onClose={() => setGpioBoard(null)}
        onSave={(v) => gpioBoard && saveGpio(gpioBoard, v)}
      />
      <PickerDialog
        open={addressShuttle !== null}
        title={addressShuttle ? `Address for ${addressShuttle.name}` : ""}
        description="Where this shuttle's lab containers are reached — student browsers are sent here. Pick a host Discovery found, or type one."
        options={discoveredAddresses}
        current={addressShuttle?.address ?? ""}
        manualPlaceholder="10.30.70.23"
        hasScan={scan !== null}
        scanning={scanning}
        onScan={handleScan}
        onClose={() => setAddressShuttle(null)}
        onSave={(v) => addressShuttle && saveAddress(addressShuttle, v)}
      />
      <RenameDialog
        open={renameTarget !== null}
        shuttle={renameTarget}
        onClose={() => setRenameTarget(null)}
        onSave={(v) => renameTarget && saveRename(renameTarget, v)}
      />
      <ProvisionWizard shuttle={provTarget} onClose={() => setProvTarget(null)} onDone={refresh} />
    </div>
  );
}

function Tile({
  label,
  value,
  sub,
  alert,
  onClick,
}: {
  label: string;
  value: string;
  sub: string;
  alert?: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      onClick={onClick}
      disabled={!onClick}
      className={`rounded-xl border bg-card p-4 text-left transition-colors ${onClick ? "hover:border-ring/60" : ""}`}
    >
      <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</div>
      <div className="mt-1 flex items-baseline gap-1.5">
        <span className="text-2xl font-bold tabular-nums" style={alert ? { color: "var(--warning)" } : undefined}>
          {value}
        </span>
        <span className="text-xs text-muted-foreground">{sub}</span>
      </div>
    </button>
  );
}

function KindBadge({ kind }: { kind: string }) {
  if (kind === "raspberry_pi") return <Badge variant="success">Raspberry Pi</Badge>;
  if (kind === "proxmox") return <Badge variant="secondary">Proxmox</Badge>;
  return <Badge variant="outline">Host</Badge>;
}

/** A pick-from-the-network-or-type dialog. The options come from the
 *  last discovery scan, so an admin binds a Pi or a shuttle address to
 *  something that is actually on the network, not a remembered guess. */
function PickerDialog({
  open,
  title,
  description,
  options,
  current,
  manualPlaceholder,
  hasScan,
  scanning,
  onScan,
  onSave,
  onClose,
}: {
  open: boolean;
  title: string;
  description: string;
  options: { value: string; label: string; note?: string }[];
  current: string;
  manualPlaceholder: string;
  hasScan: boolean;
  scanning: boolean;
  onScan: () => void;
  onSave: (value: string) => void;
  onClose: () => void;
}) {
  const [value, setValue] = useState(current);
  useEffect(() => {
    setValue(current);
  }, [current, open]);

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <h2 className="text-lg font-semibold">{title}</h2>
        <p className="mt-1 text-sm text-muted-foreground">{description}</p>
        <div className="mt-4 space-y-2">
          {options.length > 0 ? (
            <select
              value=""
              onChange={(e) => e.target.value && setValue(e.target.value)}
              className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none"
            >
              <option value="">Choose from the network…</option>
              {options.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                  {o.note ? ` — ${o.note}` : ""}
                </option>
              ))}
            </select>
          ) : (
            <Button type="button" size="sm" variant="secondary" disabled={scanning} onClick={onScan}>
              {scanning ? "Scanning…" : hasScan ? "Nothing found — scan again" : "Scan network"}
            </Button>
          )}
          <Input value={value} onChange={(e) => setValue(e.target.value)} placeholder={manualPlaceholder} />
          <p className="text-xs text-muted-foreground">Leave blank to clear.</p>
        </div>
        <div className="mt-5 flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => onSave(value)}>Save</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** Just the admin-chosen label — unlike address/GPIO there is no network
 *  to pick from and no "leave blank to clear" (a shuttle always needs a
 *  name), so this is a plain required text field rather than a PickerDialog. */
function RenameDialog({
  open,
  shuttle,
  onSave,
  onClose,
}: {
  open: boolean;
  shuttle: Shuttle | null;
  onSave: (name: string) => void;
  onClose: () => void;
}) {
  const [value, setValue] = useState(shuttle?.name ?? "");
  useEffect(() => {
    setValue(shuttle?.name ?? "");
  }, [shuttle, open]);

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-sm">
        <h2 className="text-lg font-semibold">Rename {shuttle?.name}</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Only the label shown here changes — the agent keeps reporting under its existing token regardless of what
          it's called.
        </p>
        <div className="mt-4">
          <Input value={value} onChange={(e) => setValue(e.target.value)} placeholder="Shuttle name" />
        </div>
        <div className="mt-5 flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!value.trim()} onClick={() => onSave(value.trim())}>
            Save
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** Shown once, and only once — the server keeps a hash, so this value
 *  cannot be recovered afterwards. Deliberately a modal the admin has to
 *  dismiss rather than a toast that disappears on its own. */
function TokenDialog({
  issued,
  onClose,
}: {
  issued: { name: string; token: string } | null;
  onClose: () => void;
}) {
  return (
    <Dialog open={issued !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-lg">
        {issued && (
          <>
            <h2 className="text-lg font-semibold">Agent token for {issued.name}</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Copy this now. Only its hash is stored, so it cannot be shown again — a lost token has to be replaced with a
              new one.
            </p>
            <pre className="mt-3 overflow-x-auto rounded-md border bg-muted p-3 font-mono text-xs">{issued.token}</pre>
            <p className="mt-3 text-sm text-muted-foreground">
              Put it in <code className="font-mono text-xs">/etc/fpga-lab-agent/agent.conf</code> on that machine, then
              start <code className="font-mono text-xs">fpga-lab-agent</code>.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="secondary" onClick={() => navigator.clipboard?.writeText(issued.token)}>
                Copy
              </Button>
              <Button onClick={onClose}>Done</Button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** Recording what a detected programmer is actually attached to. */
function ClaimBoardDialog({
  device,
  captureOptions,
  gpioOptions,
  hasScan,
  scanning,
  onScan,
  onClose,
  onDone,
}: {
  device: UnclaimedDevice | null;
  captureOptions: Device[];
  gpioOptions: { value: string; label: string; note?: string }[];
  hasScan: boolean;
  scanning: boolean;
  onScan: () => void;
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const { showError, showSuccess } = useToast();
  const [label, setLabel] = useState("");
  const [family, setFamily] = useState(FAMILIES[0].value);
  const [gpio, setGpio] = useState("");
  const [capture, setCapture] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setLabel("");
    setFamily(FAMILIES[0].value);
    setGpio("");
    setCapture(captureOptions.length === 1 ? (captureOptions[0].usb_serial ?? "") : "");
  }, [device?.device_id, captureOptions.length]);

  const suggestedIdcode = device?.jtag_chain?.length ? device.jtag_chain[device.jtag_chain.length - 1].idcode : null;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!device || !label.trim()) return;
    setSaving(true);
    try {
      await api.registerBoard({
        label: label.trim(),
        family,
        programmer_serial: device.usb_serial,
        expected_idcode: suggestedIdcode,
        video_capture_serial: capture || null,
        gpio_endpoint: gpio.trim() || null,
      });
      showSuccess(`${label.trim()} registered`);
      onClose();
      await onDone();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to register board");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open={device !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-lg">
        {device && (
          <form onSubmit={handleSubmit}>
            <h2 className="text-lg font-semibold">Register board</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Programmer <span className="font-mono text-xs">{device.usb_serial}</span> on {device.shuttle_name}. Identity
              binds to this serial, so the board keeps its registration when moved to another port or machine.
            </p>

            <div className="mt-4 space-y-3">
              <div>
                <Label htmlFor="board-label">Label</Label>
                <Input id="board-label" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="EduPow 2.1 CIV #10" autoFocus />
              </div>

              <div>
                <Label htmlFor="board-family">FPGA family</Label>
                <select
                  id="board-family"
                  value={family}
                  onChange={(e) => setFamily(e.target.value)}
                  className="mt-1 h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none"
                >
                  {FAMILIES.map((f) => (
                    <option key={f.value} value={f.value}>
                      {f.label}
                    </option>
                  ))}
                </select>
                {suggestedIdcode ? (
                  <p className="mt-1 text-xs text-muted-foreground">
                    Probed IDCODE <span className="font-mono">{suggestedIdcode}</span> will be recorded, so a later
                    hardware swap is flagged. An IDCODE can be shared by several families — pick the one this board
                    actually is.
                  </p>
                ) : (
                  <p className="mt-1 text-xs text-muted-foreground">
                    This programmer has not been JTAG-probed, so the family cannot be guessed.
                  </p>
                )}
              </div>

              <div>
                <Label htmlFor="board-capture">HDMI capture card</Label>
                <select
                  id="board-capture"
                  value={capture}
                  onChange={(e) => setCapture(e.target.value)}
                  className="mt-1 h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none"
                >
                  <option value="">None</option>
                  {captureOptions.map((c) => (
                    <option key={c.id} value={c.usb_serial ?? ""}>
                      {describeDevice(c.manufacturer, c.product)} — {c.usb_serial}
                    </option>
                  ))}
                </select>
                <p className="mt-1 text-xs text-muted-foreground">
                  A capture card watches one board's HDMI output, so it is recorded per board. Without this the lab's
                  video cannot be checked.
                </p>
              </div>

              <div>
                <Label htmlFor="board-gpio">GPIO controller (optional)</Label>
                {gpioOptions.length > 0 ? (
                  <select
                    id="board-gpio-pick"
                    value=""
                    onChange={(e) => e.target.value && setGpio(e.target.value)}
                    className="mt-1 h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none"
                  >
                    <option value="">Choose a Pi Discovery found…</option>
                    {gpioOptions.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                        {o.note ? ` — ${o.note}` : ""}
                      </option>
                    ))}
                  </select>
                ) : (
                  <div className="mt-1">
                    <Button type="button" size="sm" variant="secondary" disabled={scanning} onClick={onScan}>
                      {scanning ? "Scanning…" : hasScan ? "No Pi found — scan again" : "Scan network for Pis"}
                    </Button>
                  </div>
                )}
                <Input id="board-gpio" className="mt-2" value={gpio} onChange={(e) => setGpio(e.target.value)} placeholder="10.30.70.50:20000" />
                <p className="mt-1 text-xs text-muted-foreground">
                  The Raspberry Pi driving this board's switches, if it has one. The address is checked against the network
                  before the board is saved.
                </p>
              </div>
            </div>

            <div className="mt-5 flex justify-end gap-2">
              <Button type="button" variant="secondary" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" disabled={saving || !label.trim()}>
                Register
              </Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** Binding a catalogue entry to a board. Only offered for labs that are
 *  not already bound, so the 409 the API would return is never reachable
 *  through the UI. */
function DeploymentForm({
  labs,
  templates,
  boards,
  deployments,
  onDone,
}: {
  labs: Lab[];
  templates: LabTemplate[];
  boards: Board[];
  deployments: Deployment[];
  onDone: () => Promise<void>;
}) {
  const { showError, showSuccess } = useToast();
  const bound = new Set(deployments.map((d) => d.lab_id));
  const available = labs.filter((l) => !bound.has(l.id));

  const [labId, setLabId] = useState("");
  const [templateId, setTemplateId] = useState("");
  const [boardId, setBoardId] = useState("");
  const [port, setPort] = useState("");
  const [saving, setSaving] = useState(false);
  const [sshUser, setSshUser] = useState("root");
  const [sshPassword, setSshPassword] = useState("");
  const [detecting, setDetecting] = useState(false);
  const [detectNote, setDetectNote] = useState<string | null>(null);

  const selectedBoard = boards.find((b) => b.id === Number(boardId)) ?? null;

  async function handleDetectPort() {
    if (!selectedBoard || selectedBoard.shuttle_id == null) {
      setDetectNote("This board isn't currently reported by any shuttle, so there's nothing to ask.");
      return;
    }
    setDetecting(true);
    setDetectNote(null);
    try {
      const found = await api.scanDockerPorts(selectedBoard.shuttle_id, {
        ssh_user: sshUser,
        ssh_password: sshPassword,
      });
      const match = found.find((f) => f.family === selectedBoard.family && f.port != null);
      if (!match) {
        setDetectNote(
          `No running fpga-lab-${familyLabel(selectedBoard.family)} container found on ${selectedBoard.shuttle_name} - is it up?`,
        );
      } else {
        setPort(String(match.port));
        setDetectNote(`${match.container} → port ${match.port}, copied in below.`);
      }
    } catch (err) {
      setDetectNote(err instanceof api.ApiError ? err.message : "Could not reach that shuttle over SSH");
    } finally {
      setDetecting(false);
    }
  }

  if (available.length === 0 || templates.length === 0 || boards.length === 0) {
    return (
      <p className="mt-4 text-xs text-muted-foreground">
        {templates.length === 0
          ? "Define a lab template first — a deployment needs to know what the lab requires."
          : boards.length === 0
            ? "Register a board first — a deployment needs hardware to point at."
            : "Every lab is already bound to a board."}
      </p>
    );
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!labId || !templateId || !boardId || !port) return;
    setSaving(true);
    try {
      await api.createDeployment({
        lab_id: Number(labId),
        template_id: Number(templateId),
        board_id: Number(boardId),
        port: Number(port),
      });
      showSuccess("Lab bound to board");
      setLabId("");
      setTemplateId("");
      setBoardId("");
      setPort("");
      await onDone();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to create deployment");
    } finally {
      setSaving(false);
    }
  }

  const selectClass =
    "mt-1 h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none";

  return (
    <form onSubmit={handleSubmit} className="mt-5 grid gap-3 border-t pt-4 sm:grid-cols-4">
      <div>
        <Label htmlFor="dep-lab">Lab</Label>
        <select id="dep-lab" value={labId} onChange={(e) => setLabId(e.target.value)} className={selectClass}>
          <option value="">Select…</option>
          {available.map((l) => (
            <option key={l.id} value={l.id}>
              {l.name}
            </option>
          ))}
        </select>
      </div>
      <div>
        <Label htmlFor="dep-template">Template</Label>
        <select id="dep-template" value={templateId} onChange={(e) => setTemplateId(e.target.value)} className={selectClass}>
          <option value="">Select…</option>
          {templates.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </select>
      </div>
      <div>
        <Label htmlFor="dep-board">Board</Label>
        <select id="dep-board" value={boardId} onChange={(e) => setBoardId(e.target.value)} className={selectClass}>
          <option value="">Select…</option>
          {boards.map((b) => (
            <option key={b.id} value={b.id}>
              {b.label}
            </option>
          ))}
        </select>
      </div>
      <div className="flex items-end gap-2">
        <div className="grow">
          <Label htmlFor="dep-port">Port</Label>
          <Input id="dep-port" value={port} onChange={(e) => setPort(e.target.value)} placeholder="5001" inputMode="numeric" />
        </div>
        <Button type="submit" disabled={saving || !labId || !templateId || !boardId || !port}>
          Bind
        </Button>
      </div>

      {selectedBoard && (
        <div className="flex flex-wrap items-end gap-2 sm:col-span-4">
          <p className="w-full text-xs text-muted-foreground">
            Reads the port straight from docker on {selectedBoard.shuttle_name ?? "the board's shuttle"} instead
            of typing it - a typo here is exactly how a deployment once ended up pointed at a different lab's
            container.
          </p>
          <div>
            <Label htmlFor="dep-ssh-user">SSH user</Label>
            <Input id="dep-ssh-user" value={sshUser} onChange={(e) => setSshUser(e.target.value)} className="h-8 w-28" />
          </div>
          <div>
            <Label htmlFor="dep-ssh-password">SSH password</Label>
            <Input
              id="dep-ssh-password"
              type="password"
              value={sshPassword}
              onChange={(e) => setSshPassword(e.target.value)}
              className="h-8 w-40"
            />
          </div>
          <Button type="button" size="sm" variant="secondary" disabled={detecting || !sshPassword} onClick={handleDetectPort}>
            {detecting ? "Detecting…" : "Detect from Docker"}
          </Button>
          {detectNote && <span className="text-xs text-muted-foreground">{detectNote}</span>}
        </div>
      )}
    </form>
  );
}

/** Human-readable summary of one stored requirement. Exhaustive with a
 *  `never` fallthrough. */
function fpgaFamilyOf(reqs: LabRequirement[]): string | null {
  for (const r of reqs) {
    if (r.type === "fpga") return r.family;
  }
  return null;
}

function describeRequirement(req: LabRequirement): { label: string; detail: string } {
  switch (req.type) {
    case "fpga":
      return { label: "FPGA board", detail: familyLabel(req.family) };
    case "programmer":
      return { label: "Programmer", detail: req.signature };
    case "video_capture":
      return { label: "HDMI capture", detail: req.require_signal ? "live signal required" : "card present is enough" };
    case "gpio":
      return { label: "GPIO controller", detail: "assigned to the board" };
    default: {
      const exhaustive: never = req;
      return { label: String(exhaustive), detail: "" };
    }
  }
}

const REQUIREMENT_KINDS: { type: LabRequirement["type"]; label: string; blank: LabRequirement }[] = [
  { type: "fpga", label: "FPGA board", blank: { type: "fpga", family: FAMILIES[0].value } },
  { type: "programmer", label: "Programmer", blank: { type: "programmer", signature: "" } },
  { type: "video_capture", label: "HDMI capture", blank: { type: "video_capture", require_signal: true } },
  { type: "gpio", label: "GPIO controller", blank: { type: "gpio" } },
];

/** Builds a lab template: what a lab needs, stated once. One requirement
 *  of each type at most. */
function TemplateForm({ signatures, onDone }: { signatures: string[]; onDone: () => Promise<void> }) {
  const { showError, showSuccess } = useToast();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [requirements, setRequirements] = useState<LabRequirement[]>([]);
  const [saving, setSaving] = useState(false);

  const used = new Set(requirements.map((r) => r.type));

  function add(blank: LabRequirement) {
    setRequirements((current) => [...current, blank]);
  }
  function removeAt(index: number) {
    setRequirements((current) => current.filter((_, i) => i !== index));
  }
  function updateAt(index: number, next: LabRequirement) {
    setRequirements((current) => current.map((r, i) => (i === index ? next : r)));
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim() || requirements.length === 0) return;
    setSaving(true);
    try {
      await api.createTemplate({ name: name.trim(), description: description.trim() || null, requirements });
      showSuccess(`Template "${name.trim()}" created`);
      setName("");
      setDescription("");
      setRequirements([]);
      await onDone();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to create template");
    } finally {
      setSaving(false);
    }
  }

  const selectClass = "h-8 rounded-md border border-input bg-transparent px-2 text-sm focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none";

  return (
    <form onSubmit={handleSubmit} className="mt-5 border-t pt-4">
      <p className="text-sm font-medium">New template</p>

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <div>
          <Label htmlFor="tpl-name">Name</Label>
          <Input id="tpl-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Cyclone IV Vision Lab" />
        </div>
        <div>
          <Label htmlFor="tpl-desc">Description (optional)</Label>
          <Input id="tpl-desc" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Image processing with live HDMI capture" />
        </div>
      </div>

      <div className="mt-4">
        <Label>Requirements</Label>
        {requirements.length === 0 ? (
          <p className="mt-1 text-xs text-muted-foreground">
            None yet. A template with no requirements would be trivially satisfied by every shuttle, which says nothing —
            add at least one below.
          </p>
        ) : (
          <ul className="mt-2 space-y-2">
            {requirements.map((req, index) => (
              <li key={`${req.type}-${index}`} className="flex flex-wrap items-center gap-2 rounded-md border bg-card px-3 py-2">
                <Badge variant="secondary">{describeRequirement(req).label}</Badge>

                {req.type === "fpga" && (
                  <select aria-label="FPGA family" className={selectClass} value={req.family} onChange={(e) => updateAt(index, { type: "fpga", family: e.target.value })}>
                    {FAMILIES.map((f) => (
                      <option key={f.value} value={f.value}>
                        {f.label}
                      </option>
                    ))}
                  </select>
                )}

                {req.type === "programmer" && (
                  <>
                    <input
                      aria-label="Programmer signature"
                      list="known-signatures"
                      className={`${selectClass} min-w-[14rem] font-mono text-xs`}
                      value={req.signature}
                      placeholder="altera-usb-blaster"
                      onChange={(e) => updateAt(index, { type: "programmer", signature: e.target.value })}
                    />
                    <datalist id="known-signatures">
                      {signatures.map((s) => (
                        <option key={s} value={s} />
                      ))}
                    </datalist>
                  </>
                )}

                {req.type === "video_capture" && (
                  <select
                    aria-label="Signal requirement"
                    className={selectClass}
                    value={req.require_signal ? "yes" : "no"}
                    onChange={(e) => updateAt(index, { type: "video_capture", require_signal: e.target.value === "yes" })}
                  >
                    <option value="yes">live signal required</option>
                    <option value="no">card present is enough</option>
                  </select>
                )}

                {req.type === "gpio" && <span className="text-xs text-muted-foreground">the board must have a controller assigned</span>}

                <Button type="button" size="sm" variant="secondary" className="ml-auto" onClick={() => removeAt(index)}>
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        )}

        <div className="mt-3 flex flex-wrap gap-2">
          {REQUIREMENT_KINDS.map((kind) => (
            <Button
              key={kind.type}
              type="button"
              size="sm"
              variant="secondary"
              disabled={used.has(kind.type)}
              title={used.has(kind.type) ? "Already in this template" : undefined}
              onClick={() => add(kind.blank)}
            >
              + {kind.label}
            </Button>
          ))}
        </div>
      </div>

      <div className="mt-4 flex justify-end">
        <Button type="submit" disabled={saving || !name.trim() || requirements.length === 0}>
          Create template
        </Button>
      </div>
    </form>
  );
}

const PROV_BOARDS: { value: string; label: string; intel: boolean }[] = [
  { value: "civ", label: "Cyclone IV (Intel)", intel: true },
  { value: "cx", label: "Cyclone 10 (Intel)", intel: true },
  { value: "cv", label: "Cyclone V (Intel)", intel: true },
  { value: "arty", label: "Arty Z7 (Xilinx)", intel: false },
];

function LabeledInput({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <div className="grow">
      <Label>{label}</Label>
      <Input value={value} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

/** The setup wizard. Step 1 proves we can SSH in; step 2 lets the operator
 *  pick boards and, per device, run the guided HardwareDetector (plug it
 *  in, we find the one that newly appeared). Provisioning works with zero
 *  boards too - a shuttle can be set up now and have boards attached
 *  later. Step 3 runs the playbook with a live log. */
function ProvisionWizard({
  shuttle,
  onClose,
  onDone,
}: {
  shuttle: Shuttle | null;
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const { showError } = useToast();
  const [step, setStep] = useState(1);

  const [sshUser, setSshUser] = useState("root");
  const [sshPassword, setSshPassword] = useState("");
  const [sshHost, setSshHost] = useState("");

  const [connecting, setConnecting] = useState(false);
  const [connectMsg, setConnectMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [boards, setBoards] = useState<string[]>([]);
  const [usbBlaster, setUsbBlaster] = useState("/dev/usb-blaster");
  const [magewell, setMagewell] = useState("/dev/magewell");
  const [video0, setVideo0] = useState("/dev/video0");
  const [video1, setVideo1] = useState("/dev/video1");
  const [artyUsbBus, setArtyUsbBus] = useState("/dev/bus/usb");
  const [editPaths, setEditPaths] = useState(false);
  const [uart, setUart] = useState<Record<string, { host: string; port: string }>>({});
  const [networkDevices, setNetworkDevices] = useState<FoundNetworkDevice[]>([]);
  const [piProvisionHost, setPiProvisionHost] = useState<string | null>(null);
  const [manualPiHost, setManualPiHost] = useState("");

  const [quartusPath, setQuartusPath] = useState("");
  const [installerMode, setInstallerMode] = useState<"upload" | "path">("upload");
  const [uploading, setUploading] = useState(false);
  const [uploadPct, setUploadPct] = useState(0);

  // Network: "dhcp" needs nothing else. "manual" is required on a
  // network with no DHCP server - confirmed in practice on this fleet's
  // own lab VLAN (a DHCPDISCOVER there gets no DHCPOFFER at all), so
  // there is no sane default to silently fall back to.
  const [networkMode, setNetworkMode] = useState<"dhcp" | "manual">("dhcp");
  const [labIp, setLabIp] = useState("");
  const [agentIp, setAgentIp] = useState("");
  const [networkGateway, setNetworkGateway] = useState("10.30.70.1");
  // Independent of DHCP vs manual - a network can hand out a working
  // lease and still refuse actual DNS lookups to public resolvers
  // (confirmed separately here: 8.8.8.8/1.1.1.1/9.9.9.9 all refused on
  // port 53). Leave blank to keep whatever the container gets by default.
  const [dnsNameservers, setDnsNameservers] = useState("");
  const [weblabPassword, setWeblabPassword] = useState("");

  const [jobId, setJobId] = useState<string | null>(null);
  const [status, setStatus] = useState<ProvisionJobStatus | null>(null);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    if (!shuttle) return;
    setStep(1);
    setSshUser("root");
    setSshPassword("");
    setSshHost(shuttle.address ?? "");
    setConnecting(false);
    setConnectMsg(null);
    setBoards([]);
    setUsbBlaster("/dev/usb-blaster");
    setMagewell("/dev/magewell");
    setVideo0("/dev/video0");
    setVideo1("/dev/video1");
    setArtyUsbBus("/dev/bus/usb");
    setEditPaths(false);
    setUart({});
    setNetworkDevices([]);
    setManualPiHost("");
    setQuartusPath("");
    setInstallerMode("upload");
    setUploading(false);
    setUploadPct(0);
    setNetworkMode("dhcp");
    setLabIp("");
    setAgentIp("");
    setNetworkGateway("10.30.70.1");
    setDnsNameservers("");
    setWeblabPassword("");
    setJobId(null);
    setStatus(null);
    setStarting(false);
  }, [shuttle]);

  const creds = () => ({ ssh_user: sshUser.trim(), ssh_password: sshPassword, ssh_host: sshHost.trim() || null });
  const needsQuartus = boards.some((b) => PROV_BOARDS.find((x) => x.value === b)?.intel);
  const artySelected = boards.includes("arty");

  async function connect() {
    if (!shuttle) return;
    setConnecting(true);
    setConnectMsg(null);
    try {
      const res = await api.checkSsh(shuttle.id, creds());
      setConnectMsg({ ok: res.ok, text: res.message });
    } catch (err) {
      setConnectMsg({ ok: false, text: err instanceof api.ApiError ? err.message : "Connection failed" });
    } finally {
      setConnecting(false);
    }
  }

  useEffect(() => {
    if (!shuttle || !jobId) return;
    let active = true;
    let handle: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      try {
        const s = await api.getProvisionStatus(shuttle.id, jobId);
        if (!active) return;
        setStatus(s);
        if (s.status === "succeeded" || s.status === "failed") {
          if (s.status === "succeeded") onDone();
          return;
        }
        handle = setTimeout(tick, 1500);
      } catch (err) {
        if (active) showError(err instanceof api.ApiError ? err.message : "Lost track of the provisioning job");
      }
    };
    tick();
    return () => {
      active = false;
      if (handle) clearTimeout(handle);
    };
  }, [shuttle, jobId]);

  function toggleBoard(v: string) {
    setBoards((prev) => (prev.includes(v) ? prev.filter((x) => x !== v) : [...prev, v]));
  }

  function setUartField(board: string, field: "host" | "port", value: string) {
    setUart((prev) => {
      const current = prev[board] ?? { host: "", port: "20000" };
      return { ...prev, [board]: { ...current, [field]: value } };
    });
  }

  async function handleInstallerPick(f: File | null) {
    if (!f || !shuttle) return;
    setUploading(true);
    setUploadPct(0);
    setQuartusPath("");
    try {
      const res = await api.uploadInstaller(shuttle.id, creds(), f, (p) => setUploadPct(p));
      setQuartusPath(res.path);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }

  async function start() {
    if (!shuttle) return;
    setStarting(true);
    try {
      const board_uart: Record<string, { host: string; port: number }> = {};
      for (const b of boards) {
        const u = uart[b];
        if (u && u.host.trim()) board_uart[b] = { host: u.host.trim(), port: Number(u.port) || 20000 };
      }
      const payload: ProvisionRequest = {
        ssh_user: sshUser.trim(),
        ssh_password: sshPassword,
        ssh_host: sshHost.trim() || null,
        boards,
        device_map: {
          usb_blaster: usbBlaster.trim(),
          magewell: magewell.trim(),
          video0: video0.trim(),
          video1: video1.trim(),
          arty_usb_bus: artyUsbBus.trim(),
        },
        board_uart,
        quartus_installer_path: quartusPath.trim(),
        network_mode: networkMode,
        lab_ip: labIp.trim(),
        agent_ip: agentIp.trim(),
        network_gateway: networkGateway.trim(),
        dns_nameservers: dnsNameservers.trim(),
        weblab_password: weblabPassword,
      };
      const started = await api.provisionShuttle(shuttle.id, payload);
      setStatus(null);
      setJobId(started.job_id);
      setStep(3);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not start provisioning");
    } finally {
      setStarting(false);
    }
  }

  const phase = status?.status ?? (jobId ? "pending" : "idle");
  const running = phase === "pending" || phase === "running";
  const finished = phase === "succeeded" || phase === "failed";

  function requestClose() {
    onClose();
    if (phase === "succeeded") onDone();
  }

  return (
    <Dialog open={shuttle !== null} onOpenChange={(o) => !o && requestClose()}>
      <DialogContent className="max-w-2xl">
        {shuttle && (
          <>
            <h2 className="text-lg font-semibold">Provision {shuttle.name}</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Builds the lab and agent containers on this machine over SSH. Everything is pulled fresh — no image is copied.
            </p>

            <div className="mt-3 flex gap-2 text-xs">
              {["SSH access", "Hardware", "Install"].map((label, i) => (
                <span
                  key={label}
                  className={
                    "rounded-full px-2 py-0.5 " +
                    (step === i + 1
                      ? "bg-primary text-primary-foreground"
                      : step > i + 1
                        ? "bg-muted text-foreground"
                        : "bg-muted text-muted-foreground")
                  }
                >
                  {i + 1}. {label}
                </span>
              ))}
            </div>

            {step === 1 && (
              <div className="mt-4 space-y-3">
                <p className="text-sm text-muted-foreground">
                  The machine must already run Proxmox VE and be reachable over SSH. Credentials are used only for
                  provisioning and never stored. We test the connection before going further.
                </p>
                <div>
                  <Label htmlFor="prov-host">Address (SSH)</Label>
                  <Input id="prov-host" value={sshHost} onChange={(e) => { setSshHost(e.target.value); setConnectMsg(null); }} placeholder="10.30.70.13" />
                </div>
                <div className="flex gap-2">
                  <div className="grow">
                    <Label htmlFor="prov-user">SSH user</Label>
                    <Input id="prov-user" value={sshUser} onChange={(e) => { setSshUser(e.target.value); setConnectMsg(null); }} placeholder="root" />
                  </div>
                  <div className="grow">
                    <Label htmlFor="prov-pass">SSH password</Label>
                    <Input id="prov-pass" type="password" value={sshPassword} onChange={(e) => { setSshPassword(e.target.value); setConnectMsg(null); }} />
                  </div>
                </div>
                {connectMsg && (
                  <p className={"text-sm " + (connectMsg.ok ? "text-muted-foreground" : "text-destructive")}>
                    {connectMsg.ok ? `✓ Connected — ${connectMsg.text}` : `✕ ${connectMsg.text}`}
                  </p>
                )}
                <div className="flex justify-end gap-2 pt-2">
                  <Button variant="secondary" onClick={requestClose}>Cancel</Button>
                  {connectMsg?.ok ? (
                    <Button onClick={() => setStep(2)}>Next</Button>
                  ) : (
                    <Button disabled={!sshUser.trim() || !sshPassword || !sshHost.trim() || connecting} onClick={connect}>
                      {connecting ? "Connecting…" : "Connect"}
                    </Button>
                  )}
                </div>
              </div>
            )}

            {step === 2 && (
              <div className="mt-4 space-y-4">
                <div>
                  <Label>Boards attached to this shuttle</Label>
                  <p className="text-xs text-muted-foreground">None is fine — you can provision now and attach boards later.</p>
                  <div className="mt-1 grid grid-cols-2 gap-2">
                    {PROV_BOARDS.map((b) => (
                      <label key={b.value} className="flex items-center gap-2 rounded-md border p-2 text-sm">
                        <input type="checkbox" checked={boards.includes(b.value)} onChange={() => toggleBoard(b.value)} />
                        {b.label}
                      </label>
                    ))}
                  </div>
                </div>

                {needsQuartus && (
                  <div className="space-y-2 rounded-md border p-3">
                    <Label>Detect attached hardware</Label>
                    <p className="text-xs text-muted-foreground">
                      For each device: click Detect, plug it into the shuttle when prompted, then confirm — we identify the
                      one that newly appeared and save it.
                    </p>
                    <HardwareDetector shuttle={shuttle} creds={creds} kind="usb_blaster" title="USB-Blaster (JTAG programmer)" instruction="Connect the board's USB-Blaster to the shuttle." current={usbBlaster} onDetected={setUsbBlaster} />
                    <HardwareDetector shuttle={shuttle} creds={creds} kind="capture" title="Magewell capture card" instruction="Connect the HDMI capture card to the shuttle." current={magewell} onDetected={setMagewell} />
                    <label className="flex items-center gap-1 text-xs text-muted-foreground">
                      <input type="checkbox" checked={editPaths} onChange={(e) => setEditPaths(e.target.checked)} />
                      Edit paths manually
                    </label>
                    {editPaths && (
                      <div className="space-y-2">
                        <LabeledInput label="USB-Blaster" value={usbBlaster} onChange={setUsbBlaster} />
                        <LabeledInput label="Magewell capture" value={magewell} onChange={setMagewell} />
                        <div className="flex gap-2">
                          <LabeledInput label="video0" value={video0} onChange={setVideo0} />
                          <LabeledInput label="video1" value={video1} onChange={setVideo1} />
                        </div>
                        {artySelected && <LabeledInput label="Arty USB bus" value={artyUsbBus} onChange={setArtyUsbBus} />}
                      </div>
                    )}
                  </div>
                )}

                {needsQuartus && (
                  <div className="space-y-2 rounded-md border p-3">
                    <Label>Quartus installer</Label>
                    <div className="flex gap-4 text-xs">
                      <label className="flex items-center gap-1">
                        <input type="radio" checked={installerMode === "upload"} onChange={() => setInstallerMode("upload")} />
                        Upload from this computer
                      </label>
                      <label className="flex items-center gap-1">
                        <input type="radio" checked={installerMode === "path"} onChange={() => setInstallerMode("path")} />
                        Already on the shuttle
                      </label>
                    </div>
                    {installerMode === "upload" ? (
                      <div className="space-y-1">
                        <input
                          type="file"
                          accept=".run"
                          disabled={uploading}
                          onChange={(e) => handleInstallerPick(e.target.files?.[0] ?? null)}
                          className="block w-full text-xs file:mr-3 file:rounded-md file:border file:bg-muted file:px-3 file:py-1 file:text-xs"
                        />
                        {uploading && (
                          <p className="text-xs text-muted-foreground">
                            {uploadPct < 100 ? `Uploading to the portal… ${uploadPct}%` : "Transferring to the shuttle…"}
                          </p>
                        )}
                        {quartusPath && !uploading && (
                          <p className="text-xs text-muted-foreground">
                            ✓ On the shuttle at <code className="font-mono">{quartusPath}</code>
                          </p>
                        )}
                      </div>
                    ) : (
                      <Input value={quartusPath} onChange={(e) => setQuartusPath(e.target.value)} placeholder="/root/QuartusProgrammerSetup-25.1std.run" />
                    )}
                    <p className="text-xs text-muted-foreground">
                      Intel gates the download behind an account — either upload your licensed installer from your machine,
                      or place it on the shuttle and give its path.
                    </p>
                  </div>
                )}

                {boards.length > 0 && (
                  <div className="space-y-3 rounded-md border p-3">
                    <div>
                      <Label>Detect UART bridges (Raspberry Pi companions)</Label>
                      <p className="text-xs text-muted-foreground">
                        For a Pi that already runs its companion software: click Detect for a baseline, connect it to the
                        shuttle's network, click Detect again — anything new joins the list below, ready to assign to a
                        board. This only finds Pis that already answer on :20000 - a brand new, unconfigured Pi never will,
                        no matter how many times you unplug/replug it. Use "Provision a new Pi" below for that one first.
                      </p>
                    </div>
                    <NetworkDeviceDetector
                      shuttle={shuttle}
                      creds={creds}
                      found={networkDevices}
                      onFoundChange={setNetworkDevices}
                      renderAction={(d) => (
                        <Button size="sm" variant="secondary" onClick={() => setPiProvisionHost(d.ip)}>
                          Provision
                        </Button>
                      )}
                    />

                    <div className="space-y-1 border-t pt-3">
                      <Label>Provision a new Pi</Label>
                      <p className="text-xs text-muted-foreground">
                        A brand new Pi has no companion software yet, so it can never show up in Detect above. Type its IP
                        directly (find it from your router/switch, or from the shuttle: <code className="font-mono">ip neigh show</code>)
                        and install the software on it now.
                      </p>
                      <div className="flex gap-2">
                        <Input value={manualPiHost} onChange={(e) => setManualPiHost(e.target.value)} placeholder="10.30.70.43" className="max-w-[200px]" />
                        <Button size="sm" variant="secondary" disabled={!manualPiHost.trim()} onClick={() => setPiProvisionHost(manualPiHost.trim())}>
                          Provision this Pi
                        </Button>
                      </div>
                    </div>

                    <PiProvisionDialog piHost={piProvisionHost} onClose={() => setPiProvisionHost(null)} />

                    <div className="space-y-2">
                      <Label>Board UART bridge (host : port)</Label>
                      {boards.map((b) => (
                        <div key={b} className="flex items-center gap-2">
                          <span className="w-12 font-mono text-xs">{b}</span>
                          <Input value={uart[b]?.host ?? ""} onChange={(e) => setUartField(b, "host", e.target.value)} placeholder="e.g. 10.30.70.x" />
                          <Input className="w-24" value={uart[b]?.port ?? "20000"} onChange={(e) => setUartField(b, "port", e.target.value)} placeholder="20000" />
                          {networkDevices.length > 0 && (
                            <select
                              value=""
                              onChange={(e) => {
                                const dev = networkDevices.find((d) => d.ip === e.target.value);
                                if (dev) {
                                  setUartField(b, "host", dev.ip);
                                  setUartField(b, "port", "20000");
                                }
                              }}
                              className="h-9 rounded-md border border-input bg-transparent px-2 text-xs"
                            >
                              <option value="">Use detected…</option>
                              {networkDevices.map((d) => (
                                <option key={d.ip} value={d.ip}>{d.label}</option>
                              ))}
                            </select>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <div className="space-y-2 rounded-md border p-3">
                  <Label>Network</Label>
                  <div className="flex gap-4 text-xs">
                    <label className="flex items-center gap-1">
                      <input type="radio" checked={networkMode === "dhcp"} onChange={() => setNetworkMode("dhcp")} />
                      Automatic (DHCP)
                    </label>
                    <label className="flex items-center gap-1">
                      <input type="radio" checked={networkMode === "manual"} onChange={() => setNetworkMode("manual")} />
                      Manual (static IP)
                    </label>
                  </div>
                  {networkMode === "manual" && (
                    <div className="space-y-2">
                      <p className="text-xs text-muted-foreground">
                        Required on a network with no DHCP server to fall back to - confirmed on this fleet's own lab VLAN
                        (a DHCPDISCOVER there gets no DHCPOFFER at all).
                      </p>
                      <div className="flex gap-2">
                        <LabeledInput label="Lab container IP" value={labIp} onChange={setLabIp} />
                        <LabeledInput label="Agent container IP" value={agentIp} onChange={setAgentIp} />
                      </div>
                      <LabeledInput label="Gateway" value={networkGateway} onChange={setNetworkGateway} />
                    </div>
                  )}
                  <div>
                    <Label htmlFor="prov-dns">DNS servers (optional)</Label>
                    <Input id="prov-dns" value={dnsNameservers} onChange={(e) => setDnsNameservers(e.target.value)} placeholder="e.g. 10.122.1.11 10.122.1.12" />
                    <p className="text-xs text-muted-foreground">
                      Independent of DHCP vs manual - leave blank to use whatever the network hands out. Set this if that
                      default refuses public lookups (seen here: 8.8.8.8 / 1.1.1.1 / 9.9.9.9 all blocked on port 53).
                    </p>
                  </div>
                </div>

                <div>
                  <Label htmlFor="prov-weblab">Lab app password</Label>
                  <Input id="prov-weblab" type="password" value={weblabPassword} onChange={(e) => setWeblabPassword(e.target.value)} />
                  <p className="text-xs text-muted-foreground">
                    The HTTP credential nginx/the portal use to reach this shuttle's lab container - must match whatever
                    the portal is configured to send it.
                  </p>
                </div>

                <div className="flex justify-between gap-2 pt-2">
                  <Button variant="secondary" onClick={() => setStep(1)}>Back</Button>
                  <Button
                    disabled={
                      (needsQuartus && !quartusPath.trim()) ||
                      (networkMode === "manual" && (!labIp.trim() || !agentIp.trim())) ||
                      !weblabPassword.trim() ||
                      starting
                    }
                    onClick={start}
                  >
                    {starting ? "Starting…" : "Start provisioning"}
                  </Button>
                </div>
              </div>
            )}

            {step === 3 && (
              <div className="mt-4 space-y-3">
                <div className="flex items-center gap-2 text-sm">
                  <StatusBadge status={phase === "succeeded" ? "online" : phase === "failed" ? "offline" : "never_reported"} />
                  <span className="text-muted-foreground">
                    {running && "Provisioning… a first run can take several minutes."}
                    {phase === "succeeded" && "Done. The agent should report within a minute."}
                    {phase === "failed" && `Failed (exit ${status?.returncode ?? "?"}). See the log below.`}
                  </span>
                </div>
                <pre className="max-h-80 overflow-y-auto whitespace-pre-wrap break-words rounded-md border bg-muted p-3 font-mono text-[11px] leading-relaxed">
                  {(status?.log ?? []).join("\n") || "Starting…"}
                </pre>
                <div className="flex justify-end gap-2">
                  <Button variant="secondary" onClick={requestClose} disabled={running}>
                    {running ? "Running…" : finished ? "Close" : "Cancel"}
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
