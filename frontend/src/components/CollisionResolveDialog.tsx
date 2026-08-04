import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import * as api from "../api/client";
import { Board, DeviceOccurrence, SerialCollision } from "../api/types";
import { useToast } from "../context/ToastContext";

const selectClass =
  "h-8 rounded-md border border-input bg-transparent px-2 text-sm focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-none";

/** Next free hbrs-blaster-NNN, fleet-wide - unlike the CLI tool's own
 *  suggestion (which only sees devices/backups on the host it runs on
 *  and would happily repeat a number another shuttle already owns), this
 *  reads every registered board's serial, which is the one place the
 *  whole fleet's naming actually lives. */
function suggestNextRebrandName(boards: Board[]): string {
  let max = 0;
  for (const b of boards) {
    const m = /^hbrs-blaster-(\d+)$/.exec(b.programmer_serial);
    if (m) max = Math.max(max, parseInt(m[1], 10));
  }
  return `hbrs-blaster-${String(max + 1).padStart(3, "0")}`;
}

/** The exact command sequence a matching real run needed on pc-3vrl07 and
 *  shuttle13: backup, dry-run-then-commit rename, and a shuttle CT300
 *  reboot - the EEPROM rewrite changes the cable's USB device number,
 *  which leaves Docker's device passthrough pointed at a now-stale node
 *  until the container host is restarted. */
function rebrandCommand(sysfsPath: string, name: string): string {
  return [
    `usb-rebrand backup ${sysfsPath}`,
    `usb-rebrand rename ${sysfsPath} ${name} --commit`,
    `pct reboot 300`,
  ].join("\n");
}

/** Resolves a serial collision by elimination: ask for one physical unit
 *  to be unplugged, diff the live device list to see which row vanished,
 *  and let that identify itself as the shuttle it was on. Repeats until
 *  only one occurrence is left standing (which needs no removal - it is
 *  already known by elimination), pinning each as it is identified.
 *
 *  Deliberately does not ask which one to unplug. The point of watching
 *  for a disappearance rather than trusting a label is that a person's
 *  guess about which physical unit is "shuttle13's" is exactly the kind
 *  of mistake this whole feature exists to route around. */
export function CollisionResolveDialog({
  collision,
  boards,
  families,
  onClose,
  onDone,
}: {
  collision: SerialCollision | null;
  boards: Board[];
  families: { value: string; label: string }[];
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const { showError, showSuccess } = useToast();
  const [resolved, setResolved] = useState<Record<number, boolean>>({});
  const [checking, setChecking] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [assigning, setAssigning] = useState<DeviceOccurrence | null>(null);
  const [mode, setMode] = useState<"existing" | "new">("new");
  const [boardId, setBoardId] = useState("");
  const [label, setLabel] = useState("");
  const [family, setFamily] = useState(families[0]?.value ?? "");
  const [saving, setSaving] = useState(false);
  // Which occurrence's rebrand panel is open, and the name typed into it.
  // A completely separate resolution path from the pin ceremony above -
  // rewriting the EEPROM makes the collision disappear on its own once
  // the shuttle reports again, no pin needed.
  const [rebrandingFor, setRebrandingFor] = useState<number | null>(null);
  const [rebrandName, setRebrandName] = useState("");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setResolved({});
    setChecking(false);
    setNote(null);
    setAssigning(null);
    setMode("new");
    setBoardId("");
    setLabel("");
    setFamily(families[0]?.value ?? "");
    setRebrandingFor(null);
    setRebrandName("");
    setCopied(false);
  }, [collision, families]);

  function openRebrand(o: DeviceOccurrence) {
    setRebrandingFor(o.device_id);
    setRebrandName(suggestNextRebrandName(boards));
    setCopied(false);
  }

  async function copyRebrandCommand(sysfsPath: string) {
    try {
      await navigator.clipboard.writeText(rebrandCommand(sysfsPath, rebrandName.trim()));
      setCopied(true);
    } catch {
      showError("Panoya kopyalanamadı - komutu elle seçip kopyalayın");
    }
  }

  if (!collision) return null;

  const unresolved = collision.occurrences.filter((o) => !resolved[o.device_id]);
  // The last occurrence needs no removal to identify - every other one
  // has already been pinned, so whatever is left over is it.
  const lastStanding = unresolved.length === 1 ? unresolved[0] : null;
  const target = assigning ?? lastStanding;

  async function checkForRemoval() {
    if (!collision) return;
    setChecking(true);
    setNote(null);
    try {
      const live = await api.getDevicesBySerial(collision.kind, collision.usb_serial, false);
      const liveIds = new Set(live.map((d) => d.id));
      const vanished = unresolved.filter((o) => !liveIds.has(o.device_id));
      if (vanished.length === 0) {
        setNote("Henüz bir değişiklik yok - cihazlardan birini çıkarıp tekrar deneyin.");
      } else if (vanished.length > 1) {
        setNote(
          `${vanished.length} cihaz aynı anda kayboldu, tek seferde bir tanesini ayırt edebiliriz - lütfen diğerlerini geri takıp tekrar deneyin.`,
        );
      } else {
        setAssigning(vanished[0]);
      }
    } catch (err) {
      setNote(err instanceof api.ApiError ? err.message : "Cihaz listesi kontrol edilemedi");
    } finally {
      setChecking(false);
    }
  }

  async function assign() {
    if (!target || !collision) return;
    setSaving(true);
    try {
      if (mode === "existing") {
        if (!boardId) return;
        await api.pinBoard(Number(boardId), {
          shuttle_id: target.shuttle_id,
          sysfs_path: target.sysfs_path,
        });
      } else {
        if (!label.trim()) return;
        await api.registerBoard({
          label: label.trim(),
          family,
          programmer_serial: collision.usb_serial,
          pinned_shuttle_id: target.shuttle_id,
          pinned_sysfs_path: target.sysfs_path,
        });
      }
      setResolved((prev) => ({ ...prev, [target.device_id]: true }));
      setAssigning(null);
      setMode("new");
      setBoardId("");
      setLabel("");
      setNote(`${target.shuttle_name} eşlendi. ${unresolved.length > 1 ? "Çıkardığınız cihazı geri takıp bir sonrakine geçebilirsiniz." : ""}`);
      showSuccess(`${target.shuttle_name} için eşleme kaydedildi`);
      await onDone();
      if (unresolved.length <= 1) {
        onClose();
      }
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Eşleme kaydedilemedi");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open={collision !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <h2 className="text-lg font-semibold">USB kimlik çakışması: {collision.usb_serial}</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Bu seri numarası şu anda birden fazla fiziksel cihaz tarafından aynı anda raporlanıyor -
          neredeyse her zaman ucuz bir klonun EEPROM'undaki jenerik, tekil olmayan bir üretici
          seri numarasıdır. Hangisinin hangisi olduğunu, cihazları teker teker çıkarıp hangisinin
          kaybolduğunu izleyerek ayırt ediyoruz.
        </p>

        {!target && (
          <>
            <ul className="mt-4 space-y-1.5 text-sm">
              {unresolved.map((o) => (
                <li key={o.device_id} className="rounded-md border px-3 py-2">
                  <div className="flex items-center justify-between gap-2">
                    <span>
                      <span className="font-medium">{o.shuttle_name}</span>{" "}
                      <span className="font-mono text-xs text-muted-foreground">port {o.sysfs_path}</span>
                    </span>
                    {o.rebrandable ? (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => (rebrandingFor === o.device_id ? setRebrandingFor(null) : openRebrand(o))}
                      >
                        {rebrandingFor === o.device_id ? "Kapat" : "Yeniden markala"}
                      </Button>
                    ) : (
                      <span className="text-xs text-muted-foreground" title={o.rebrand_block_reason ?? undefined}>
                        Yeniden markalanamaz
                      </span>
                    )}
                  </div>

                  {rebrandingFor === o.device_id && (
                    <div className="mt-3 space-y-2 border-t pt-3">
                      <p className="text-xs text-muted-foreground">
                        Bu, kablonun kendi EEPROM'una kalıcı bir seri numarası yazar - çakışma bir
                        daha oluşmaz. Komutu {o.shuttle_address ?? o.shuttle_name} üzerinde SSH ile
                        çalıştırın.
                      </p>
                      <div className="space-y-1">
                        <Label htmlFor={`rebrand-name-${o.device_id}`}>Yeni seri</Label>
                        <Input
                          id={`rebrand-name-${o.device_id}`}
                          value={rebrandName}
                          onChange={(e) => {
                            setRebrandName(e.target.value);
                            setCopied(false);
                          }}
                          placeholder="hbrs-blaster-004"
                        />
                      </div>
                      <pre className="overflow-x-auto rounded-md bg-muted p-2 font-mono text-xs">
                        {rebrandCommand(o.sysfs_path, rebrandName.trim() || "…")}
                      </pre>
                      <div className="flex items-center gap-2">
                        <Button
                          size="sm"
                          disabled={!rebrandName.trim()}
                          onClick={() => copyRebrandCommand(o.sysfs_path)}
                        >
                          {copied ? "Kopyalandı" : "Komutu kopyala"}
                        </Button>
                        <span className="text-xs text-muted-foreground">
                          Çalıştırdıktan sonra board'un Programmer Serial alanını da güncelleyin.
                        </span>
                      </div>
                    </div>
                  )}
                </li>
              ))}
            </ul>
            <p className="mt-3 text-sm">
              Bu {unresolved.length} cihazdan birini çıkarın (hangisi olduğu önemli değil), sonra:
            </p>
            <div className="mt-2 flex items-center gap-2">
              <Button size="sm" disabled={checking} onClick={checkForRemoval}>
                {checking ? "Kontrol ediliyor…" : "Kontrol et"}
              </Button>
              {note && <span className="text-xs text-muted-foreground">{note}</span>}
            </div>
          </>
        )}

        {target && (
          <div className="mt-4 space-y-3 rounded-md border p-3">
            <p className="text-sm">
              <span className="font-medium">{target.shuttle_name}</span>{" "}
              <span className="font-mono text-xs text-muted-foreground">port {target.sysfs_path}</span>
              {lastStanding && !assigning ? " - son kalan cihaz, elemeyle belirlendi." : " - kaybolan cihaz bu."}
              {" "}Bu hangi board?
            </p>

            <div className="flex gap-2">
              <Button size="sm" variant={mode === "new" ? "default" : "secondary"} onClick={() => setMode("new")}>
                Yeni board kaydet
              </Button>
              <Button size="sm" variant={mode === "existing" ? "default" : "secondary"} onClick={() => setMode("existing")}>
                Mevcut board'a bağla
              </Button>
            </div>

            {mode === "new" ? (
              <>
                <div className="space-y-1">
                  <Label htmlFor="collision-label">Board etiketi</Label>
                  <Input id="collision-label" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="örn. shuttle13 Cyclone V Board" />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="collision-family">Aile</Label>
                  <select id="collision-family" className={selectClass} value={family} onChange={(e) => setFamily(e.target.value)}>
                    {families.map((f) => (
                      <option key={f.value} value={f.value}>{f.label}</option>
                    ))}
                  </select>
                </div>
              </>
            ) : (
              <div className="space-y-1">
                <Label htmlFor="collision-board">Board</Label>
                <select id="collision-board" className={selectClass} value={boardId} onChange={(e) => setBoardId(e.target.value)}>
                  <option value="">Seçin…</option>
                  {boards.map((b) => (
                    <option key={b.id} value={b.id}>{b.label}</option>
                  ))}
                </select>
              </div>
            )}

            <div className="flex justify-end gap-2">
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  setAssigning(null);
                }}
                disabled={!assigning}
              >
                Vazgeç
              </Button>
              <Button
                size="sm"
                disabled={saving || (mode === "new" ? !label.trim() : !boardId)}
                onClick={assign}
              >
                {saving ? "Kaydediliyor…" : "Onayla"}
              </Button>
            </div>
          </div>
        )}

        <div className="mt-4 flex justify-end">
          <Button variant="secondary" onClick={onClose}>Kapat</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
