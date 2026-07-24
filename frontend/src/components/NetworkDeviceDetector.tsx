import { ReactNode, useState } from "react";
import { Button } from "@/components/ui/button";
import * as api from "../api/client";
import { Shuttle } from "../api/types";

type Creds = { ssh_user: string; ssh_password: string; ssh_host?: string | null };
export type FoundNetworkDevice = { ip: string; path: string; label: string };

/** Reusable "plug it in, we'll notice" detector for network-attached
 *  devices (Raspberry Pi UART/GPIO companions) - the network-scan sibling
 *  of HardwareDetector's USB detection. One shared scanner rather than one
 *  per board: click Detect for a baseline, plug in a Pi's ethernet, click
 *  Detect again - anything new joins a running list. Repeat for more than
 *  one Pi in the same session; the list only grows. What each entry is
 *  *for* (which board's UART, a GPIO endpoint, ...) is the caller's call -
 *  this component only finds and lists what is out there. */
export function NetworkDeviceDetector({
  shuttle,
  creds,
  found,
  onFoundChange,
  renderAction,
}: {
  shuttle: Shuttle;
  creds: () => Creds;
  found: FoundNetworkDevice[];
  onFoundChange: (devices: FoundNetworkDevice[]) => void;
  // Optional per-device extra action (e.g. "Provision this Pi"), kept
  // out of this component so it stays usable anywhere a network device
  // just needs finding, not necessarily acting on.
  renderAction?: (device: FoundNetworkDevice) => ReactNode;
}) {
  const [lastScanIds, setLastScanIds] = useState<string[] | null>(null);
  const [scanning, setScanning] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  async function detect() {
    setScanning(true);
    setNote(null);
    try {
      const res = await api.scanHardware(shuttle.id, { ...creds(), kind: "network" });
      const ids = res.devices.map((d) => d.id);
      if (lastScanIds === null) {
        setLastScanIds(ids);
        setNote("Baseline captured. Plug in a Pi's ethernet, then click Detect again.");
      } else {
        const fresh = res.devices.filter((d) => !lastScanIds.includes(d.id));
        setLastScanIds(ids);
        if (fresh.length === 0) {
          setNote("No new device answered on the network — is its ethernet connected?");
        } else {
          const merged = [...found];
          for (const d of fresh) {
            if (!merged.some((m) => m.ip === d.id)) merged.push({ ip: d.id, path: d.path, label: d.label });
          }
          onFoundChange(merged);
          setNote(`Detected ${fresh.length} new device${fresh.length > 1 ? "s" : ""}.`);
        }
      }
    } catch (err) {
      setNote(err instanceof api.ApiError ? err.message : "Network scan failed");
    } finally {
      setScanning(false);
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <Button size="sm" variant="secondary" disabled={scanning} onClick={detect}>
          {scanning ? "Scanning…" : lastScanIds === null ? "Detect" : "Detect again"}
        </Button>
        {note && <span className="text-xs text-muted-foreground">{note}</span>}
      </div>
      {found.length > 0 && (
        <ul className="space-y-1 text-xs">
          {found.map((d) => (
            <li key={d.ip} className="flex items-center justify-between gap-2 font-mono">
              <span>{d.label}</span>
              {renderAction?.(d)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
