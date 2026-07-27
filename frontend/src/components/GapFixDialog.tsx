import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import * as api from "../api/client";
import { Device } from "../api/types";
import { useToast } from "../context/ToastContext";
import { DeviceDetector } from "./DeviceDetector";

export type GapFix = {
  shuttleId: number;
  shuttleName: string;
  // Which requirement this is fixing - drives which action "Use this"
  // takes. "gpio" is deliberately not handled here: it is a network
  // endpoint (a Pi), not a USB device the inventory ever reports, so it
  // keeps using the existing Discovery-based picker (Set GPIO) instead.
  type: "fpga" | "programmer" | "video_capture";
  message: string;
  boardId: number | null;
  boardLabel: string | null;
  family: string | null;
};

/** What "Fix" on a non-satisfied lab-readiness result opens. Every case
 *  reads from the same place the gap check itself did - the fleet's
 *  already-reported inventory - via DeviceDetector, so there is never a
 *  question of whether this dialog is looking at fresher data than the
 *  report that sent you here. */
export function GapFixDialog({
  gap,
  onClose,
  onDone,
}: {
  gap: GapFix | null;
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const { showError, showSuccess } = useToast();
  const [found, setFound] = useState<Device[]>([]);
  const [selected, setSelected] = useState<Device | null>(null);
  const [label, setLabel] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setFound([]);
    setSelected(null);
    setLabel("");
    setSaving(false);
  }, [gap]);

  async function apply(device: Device) {
    if (!gap) return;
    setSaving(true);
    try {
      if (gap.type === "video_capture" && gap.boardId != null) {
        await api.updateBoard(gap.boardId, { video_capture_serial: device.usb_serial ?? "" });
        showSuccess(`${gap.boardLabel ?? "Board"} updated`);
      } else if (gap.type === "fpga") {
        if (!label.trim()) return; // button is disabled for this case anyway
        await api.registerBoard({
          label: label.trim(),
          family: gap.family ?? "",
          programmer_serial: device.usb_serial ?? "",
        });
        showSuccess(`${label.trim()} registered`);
      } else {
        // "programmer": satisfied by presence alone, nothing to bind it
        // to - detecting it is the whole fix.
        showSuccess("Detected — re-checking readiness");
      }
      await onDone();
      onClose();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not apply the fix");
    } finally {
      setSaving(false);
    }
  }

  const kind = gap?.type === "video_capture" ? "video_capture" : "programmer";

  return (
    <Dialog open={gap !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        {gap && (
          <>
            <h2 className="text-lg font-semibold">Fix: {gap.shuttleName}</h2>
            <p className="mt-1 text-sm text-muted-foreground">{gap.message}</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Reads this shuttle's own agent reports — no SSH needed here, just the same inventory the readiness check
              itself used.
            </p>

            <div className="mt-4">
              <DeviceDetector
                shuttleId={gap.shuttleId}
                kind={kind}
                found={found}
                onFoundChange={setFound}
                renderAction={(d) =>
                  gap.type === "fpga" ? (
                    <Button size="sm" variant={selected?.id === d.id ? "default" : "secondary"} onClick={() => setSelected(d)}>
                      {selected?.id === d.id ? "Selected ✓" : "Select"}
                    </Button>
                  ) : (
                    <Button size="sm" disabled={saving} onClick={() => apply(d)}>
                      Use this
                    </Button>
                  )
                }
              />
            </div>

            {gap.type === "fpga" && selected && (
              <div className="mt-3 space-y-2 rounded-md border p-3">
                <Label htmlFor="fix-board-label">Board label</Label>
                <Input
                  id="fix-board-label"
                  value={label}
                  onChange={(e) => setLabel(e.target.value)}
                  placeholder={`e.g. ${gap.family ?? "New"} Board`}
                />
                <div className="flex justify-end">
                  <Button size="sm" disabled={saving || !label.trim()} onClick={() => apply(selected)}>
                    {saving ? "Registering…" : "Register this board"}
                  </Button>
                </div>
              </div>
            )}

            <div className="mt-4 flex justify-end">
              <Button variant="secondary" onClick={onClose}>
                Close
              </Button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
