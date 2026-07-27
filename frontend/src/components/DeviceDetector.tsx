import { ReactNode, useState } from "react";
import { Button } from "@/components/ui/button";
import * as api from "../api/client";
import { Device } from "../api/types";

/** Reusable "plug it in, we'll notice" detector sourced from the fleet's
 *  own inventory - the agent on every shuttle already reports its
 *  hardware every ~30s, so this needs no SSH and no live scan, just a
 *  baseline-then-diff against what the portal already knows. Click
 *  Detect for a baseline, plug the device into the shuttle, click Detect
 *  again once the next report has had time to land - anything new of the
 *  requested kind joins a running list. The network-scan sibling of
 *  this is NetworkDeviceDetector (used by shuttle provisioning, which
 *  runs before an agent exists at all and so has no inventory to read
 *  yet); this one is for an already-provisioned shuttle whose agent is
 *  already running. */
export function DeviceDetector({
  shuttleId,
  kind,
  found,
  onFoundChange,
  renderAction,
}: {
  shuttleId: number;
  kind: string;
  found: Device[];
  onFoundChange: (devices: Device[]) => void;
  renderAction?: (device: Device) => ReactNode;
}) {
  const [lastScanIds, setLastScanIds] = useState<number[] | null>(null);
  const [scanning, setScanning] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  async function detect() {
    setScanning(true);
    setNote(null);
    try {
      const devices = await api.getFleetDevices({ shuttleId });
      const matches = devices.filter((d) => d.kind === kind);
      const ids = matches.map((d) => d.id);
      if (lastScanIds === null) {
        setLastScanIds(ids);
        setNote("Baseline captured. Plug the device into the shuttle, wait ~30s for the next agent report, then click Detect again.");
      } else {
        const fresh = matches.filter((d) => !lastScanIds.includes(d.id));
        setLastScanIds(ids);
        if (fresh.length === 0) {
          setNote("Nothing new yet — the agent reports roughly every 30s, so it may just need another moment.");
        } else {
          const merged = [...found];
          for (const d of fresh) {
            if (!merged.some((m) => m.id === d.id)) merged.push(d);
          }
          onFoundChange(merged);
          setNote(`Detected ${fresh.length} new device${fresh.length > 1 ? "s" : ""}.`);
        }
      }
    } catch (err) {
      setNote(err instanceof api.ApiError ? err.message : "Could not check the fleet's device list");
    } finally {
      setScanning(false);
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <Button size="sm" variant="secondary" disabled={scanning} onClick={detect}>
          {scanning ? "Checking…" : lastScanIds === null ? "Detect" : "Detect again"}
        </Button>
        {note && <span className="text-xs text-muted-foreground">{note}</span>}
      </div>
      {found.length > 0 && (
        <ul className="space-y-1 text-xs">
          {found.map((d) => (
            <li key={d.id} className="flex items-center justify-between gap-2 font-mono">
              <span>
                {d.usb_serial ?? "no serial"} ({d.manufacturer ?? "?"} {d.product ?? ""})
              </span>
              {renderAction?.(d)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
