import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import * as api from "../api/client";
import { ProvisionJobStatus } from "../api/types";

const PI_BOARDS: { value: string; label: string; available: boolean }[] = [
  { value: "civ", label: "Cyclone IV", available: true },
  // A direct copy of Cyclone IV's companion - CT300 speaks the same wire
  // protocol to both (confirmed 2026-07-24). GPIO pin numbers are
  // unverified for this board; the playbook flags that in its own log.
  { value: "cv", label: "Cyclone V", available: true },
  { value: "arty", label: "Arty Z7", available: true },
  { value: "cx", label: "Cyclone 10", available: false },
];

/** Given a Pi that has answered a network scan (found by
 *  NetworkDeviceDetector), install its board companion software: clones
 *  the public pi-companions repo onto the Pi itself and enables the
 *  right io_interface systemd service - the same pull-based, no-golden-
 *  image approach as shuttle provisioning, just aimed at a bare Pi
 *  instead of a Proxmox host. */
export function PiProvisionDialog({
  piHost,
  onClose,
}: {
  piHost: string | null;
  onClose: () => void;
}) {
  const [board, setBoard] = useState("civ");
  const [sshUser, setSshUser] = useState("pi");
  const [sshPassword, setSshPassword] = useState("");
  const [starting, setStarting] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [status, setStatus] = useState<ProvisionJobStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setBoard("civ");
    setSshUser("pi");
    setSshPassword("");
    setStarting(false);
    setJobId(null);
    setStatus(null);
    setError(null);
  }, [piHost]);

  useEffect(() => {
    if (!jobId) return;
    let active = true;
    let handle: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      try {
        const s = await api.getPiProvisionStatus(jobId);
        if (!active) return;
        setStatus(s);
        if (s.status === "succeeded" || s.status === "failed") return;
        handle = setTimeout(tick, 1500);
      } catch (err) {
        if (active) setError(err instanceof api.ApiError ? err.message : "Lost track of the job");
      }
    };
    tick();
    return () => {
      active = false;
      if (handle) clearTimeout(handle);
    };
  }, [jobId]);

  async function start() {
    if (!piHost) return;
    setStarting(true);
    setError(null);
    try {
      const started = await api.provisionPi({ pi_host: piHost, ssh_user: sshUser.trim(), ssh_password: sshPassword, board });
      setJobId(started.job_id);
    } catch (err) {
      setError(err instanceof api.ApiError ? err.message : "Could not start provisioning");
    } finally {
      setStarting(false);
    }
  }

  const phase = status?.status ?? (jobId ? "pending" : "idle");
  const running = phase === "pending" || phase === "running";
  const finished = phase === "succeeded" || phase === "failed";

  return (
    <Dialog open={piHost !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        {piHost && (
          <>
            <h2 className="text-lg font-semibold">Provision {piHost}</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Clones the pi-companions repo onto this Pi and enables the board's io_interface service — nothing is pushed
              from the portal, the Pi pulls its own copy.
            </p>

            {!jobId ? (
              <div className="mt-4 space-y-3">
                <div>
                  <Label>Board</Label>
                  <div className="mt-1 grid grid-cols-2 gap-2">
                    {PI_BOARDS.map((b) => (
                      <label
                        key={b.value}
                        className={"flex items-center gap-2 rounded-md border p-2 text-sm " + (!b.available ? "opacity-50" : "")}
                        title={b.available ? undefined : "No companion script exists yet for this board in the pi-companions repo"}
                      >
                        <input type="radio" name="pi-board" disabled={!b.available} checked={board === b.value} onChange={() => setBoard(b.value)} />
                        {b.label}
                        {!b.available && <span className="text-xs text-muted-foreground">(not written yet)</span>}
                      </label>
                    ))}
                  </div>
                </div>
                <div className="flex gap-2">
                  <div className="grow">
                    <Label htmlFor="pi-user">SSH user</Label>
                    <Input id="pi-user" value={sshUser} onChange={(e) => setSshUser(e.target.value)} placeholder="pi" />
                  </div>
                  <div className="grow">
                    <Label htmlFor="pi-pass">SSH password</Label>
                    <Input id="pi-pass" type="password" value={sshPassword} onChange={(e) => setSshPassword(e.target.value)} />
                  </div>
                </div>
                {error && <p className="text-sm text-destructive">{error}</p>}
                <div className="flex justify-end gap-2 pt-2">
                  <Button variant="secondary" onClick={onClose}>Cancel</Button>
                  <Button disabled={!sshPassword || starting} onClick={start}>
                    {starting ? "Starting…" : "Install"}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="mt-4 space-y-3">
                <p className="text-sm text-muted-foreground">
                  {running && "Installing… this takes a minute or two."}
                  {phase === "succeeded" && "Done. Re-scan on the Hardware step to confirm it now answers on :20000."}
                  {phase === "failed" && `Failed (exit ${status?.returncode ?? "?"}). See the log below.`}
                </p>
                <pre className="max-h-72 overflow-y-auto whitespace-pre-wrap break-words rounded-md border bg-muted p-3 font-mono text-[11px] leading-relaxed">
                  {(status?.log ?? []).join("\n") || "Starting…"}
                </pre>
                <div className="flex justify-end gap-2">
                  <Button variant="secondary" onClick={onClose} disabled={running}>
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
