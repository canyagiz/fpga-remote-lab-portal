import { useState } from "react";
import { Button } from "@/components/ui/button";
import * as api from "../api/client";
import { Shuttle } from "../api/types";

type Creds = { ssh_user: string; ssh_password: string; ssh_host?: string | null };
type Phase = "idle" | "baselining" | "waiting" | "scanning" | "done" | "none";

/** Reusable "plug it in and we'll find it" detector. Deliberately not
 *  tied to the provisioning wizard: it takes a device `kind` the backend
 *  understands, snapshots what is present, asks the operator to connect
 *  the device, rescans, and reports the one that newly appeared. Drop it
 *  anywhere a physical device needs to be identified on a shuttle. */
export function HardwareDetector({
  shuttle,
  creds,
  kind,
  title,
  instruction,
  current,
  onDetected,
}: {
  shuttle: Shuttle;
  creds: () => Creds;
  kind: string;
  title: string;
  instruction: string;
  current: string;
  onDetected: (path: string) => void;
}) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [baseline, setBaseline] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  async function snapshot(): Promise<{ ids: string[]; byId: Record<string, string> }> {
    const res = await api.scanHardware(shuttle.id, { ...creds(), kind });
    const byId: Record<string, string> = {};
    for (const d of res.devices) byId[d.id] = d.path;
    return { ids: res.devices.map((d) => d.id), byId };
  }

  async function begin() {
    setError(null);
    setPhase("baselining");
    try {
      const { ids } = await snapshot();
      setBaseline(ids);
      setPhase("waiting");
    } catch (e) {
      setError(e instanceof api.ApiError ? e.message : "Scan failed");
      setPhase("idle");
    }
  }

  async function detect() {
    setError(null);
    setPhase("scanning");
    try {
      const { ids, byId } = await snapshot();
      const fresh = ids.filter((id) => !baseline.includes(id));
      if (fresh.length >= 1) {
        onDetected(byId[fresh[0]]);
        setPhase("done");
      } else {
        setPhase("none");
      }
    } catch (e) {
      setError(e instanceof api.ApiError ? e.message : "Scan failed");
      setPhase("waiting");
    }
  }

  return (
    <div className="rounded-md border p-2 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium">{title}</span>
        <span className="truncate font-mono text-xs text-muted-foreground">{current}</span>
      </div>

      {phase === "idle" && (
        <Button size="sm" variant="secondary" className="mt-2" onClick={begin}>
          Detect
        </Button>
      )}
      {phase === "baselining" && <p className="mt-1 text-xs text-muted-foreground">Reading current devices…</p>}
      {(phase === "waiting" || phase === "none") && (
        <div className="mt-2 space-y-1">
          <p className="text-xs text-muted-foreground">{instruction} Then click below.</p>
          {phase === "none" && <p className="text-xs text-destructive">Nothing new appeared — is it plugged in?</p>}
          <Button size="sm" onClick={detect}>
            I connected it — detect
          </Button>
        </div>
      )}
      {phase === "scanning" && <p className="mt-1 text-xs text-muted-foreground">Scanning…</p>}
      {phase === "done" && (
        <div className="mt-1 flex items-center gap-2">
          <span className="text-xs text-muted-foreground">✓ Detected and saved.</span>
          <button type="button" className="text-xs text-muted-foreground underline" onClick={() => setPhase("idle")}>
            Re-detect
          </button>
        </div>
      )}
      {error && <p className="mt-1 text-xs text-destructive">{error}</p>}
    </div>
  );
}
