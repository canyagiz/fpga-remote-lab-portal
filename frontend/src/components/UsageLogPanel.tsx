import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import * as api from "../api/client";
import { Lab, UsageDetail, UsagePage } from "../api/types";
import { useToast } from "../context/ToastContext";
import { COUNTRY_NAMES } from "../lib/worldMap";
import { formatDuration } from "./Charts";

const PAGE_SIZE = 50;

function formatMoment(iso: string | null): string {
  // The API sends naive UTC timestamps; appending Z is what makes the
  // browser render them in the reader's own timezone instead of treating
  // them as local and shifting every time by the UTC offset.
  if (!iso) return "—";
  return new Date(`${iso}Z`).toLocaleString();
}

function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "active"
      ? "bg-emerald-100 text-emerald-800"
      : status === "completed"
        ? "bg-slate-100 text-slate-700"
        : status === "cancelled" || status === "expired"
          ? "bg-amber-100 text-amber-800"
          : "bg-blue-100 text-blue-800";
  return <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${tone}`}>{status}</span>;
}

/** How much of the work the board asked for actually got done.
 *
 * A dash, not a zero, when the board has no criteria configured for that
 * mode: nothing was asked of the session, so it neither passed nor
 * failed. This is the column that answers the question the status badge
 * cannot - a one-second session and a full walkthrough both close as
 * "completed". */
function ProgressCell({ total, done, complete }: { total: number; done: number; complete: boolean }) {
  if (!total) return <span className="text-muted-foreground">—</span>;
  const tone = complete
    ? "bg-emerald-100 text-emerald-800"
    : done > 0
      ? "bg-amber-100 text-amber-800"
      : "bg-slate-100 text-slate-600";
  return (
    <span className={`rounded px-1.5 py-0.5 text-xs font-medium tabular-nums ${tone}`}>
      {done}/{total}
      {complete ? " ✓" : ""}
    </span>
  );
}

/**
 * The filtered session log, and the detail view behind each row.
 *
 * This is the old WebLab admin's "User logs" page and its detail screen,
 * including the "commands and files sent" section - which for this portal
 * means the bitstreams the user actually pushed to the board.
 */
export default function UsageLogPanel({ scope }: { scope: "admin" | "instructor" }) {
  const { showError } = useToast();
  const [searchParams, setSearchParams] = useSearchParams();

  const [page, setPage] = useState<UsagePage | null>(null);
  const [labs, setLabs] = useState<Lab[]>([]);
  const [detail, setDetail] = useState<UsageDetail | null>(null);

  const [search, setSearch] = useState("");
  const [labId, setLabId] = useState<string>("");
  const [status, setStatus] = useState<string>("");
  const [accessType, setAccessType] = useState<string>("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  // Seeded from the URL so the dashboard map can deep-link into a
  // country's sessions; cleared through the chip below, which also drops
  // it from the address bar.
  const [country, setCountry] = useState(searchParams.get("country") ?? "");
  const [offset, setOffset] = useState(0);

  const fetchPage = scope === "admin" ? api.getAdminUsage : api.getInstructorUsage;
  const fetchDetail = scope === "admin" ? api.getAdminUsageDetail : api.getInstructorUsageDetail;

  useEffect(() => {
    api.getLabs().then(setLabs).catch(() => setLabs([]));
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchPage({
      search: search || undefined,
      lab_id: labId ? Number(labId) : undefined,
      status: status || undefined,
      access_type: accessType || undefined,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
      country: country || undefined,
      limit: PAGE_SIZE,
      offset,
    })
      .then((data) => {
        if (!cancelled) setPage(data);
      })
      .catch((err) => showError(err instanceof api.ApiError ? err.message : "Failed to load the usage log"));
    return () => {
      cancelled = true;
    };
  }, [search, labId, status, accessType, dateFrom, dateTo, country, offset, scope]);

  // Deep link from the dashboard's "latest sessions" table.
  useEffect(() => {
    const reservation = searchParams.get("reservation");
    if (reservation) openDetail(Number(reservation));
  }, []);

  async function openDetail(reservationId: number) {
    try {
      setDetail(await fetchDetail(reservationId));
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load that session");
    }
  }

  function closeDetail() {
    setDetail(null);
    if (searchParams.get("reservation")) {
      searchParams.delete("reservation");
      setSearchParams(searchParams, { replace: true });
    }
  }

  function clearCountry() {
    setCountry("");
    setOffset(0);
    if (searchParams.get("country")) {
      searchParams.delete("country");
      setSearchParams(searchParams, { replace: true });
    }
  }

  function resetFilters() {
    setSearch("");
    setLabId("");
    setStatus("");
    setAccessType("");
    setDateFrom("");
    setDateTo("");
    setOffset(0);
    clearCountry();
  }

  const selectClass =
    "h-9 rounded-md border border-border bg-card px-2 text-sm text-foreground";

  return (
    <div className="space-y-4">
      {/* One filter row above the table. Any change resets to the first
          page - staying on page 7 of a result set that now has two pages
          shows an empty table and reads as a bug. */}
      <div className="flex flex-wrap items-center gap-2">
        <Input
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setOffset(0);
          }}
          placeholder="Search user, e-mail, IP or board"
          className="h-9 w-64"
        />
        <select
          className={selectClass}
          value={labId}
          onChange={(e) => {
            setLabId(e.target.value);
            setOffset(0);
          }}
        >
          <option value="">All boards</option>
          {labs.map((lab) => (
            <option key={lab.id} value={lab.id}>
              {lab.name}
            </option>
          ))}
        </select>
        <select
          className={selectClass}
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setOffset(0);
          }}
        >
          <option value="">Any status</option>
          {["pending", "active", "completed", "cancelled", "expired"].map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </select>
        <select
          className={selectClass}
          value={accessType}
          onChange={(e) => {
            setAccessType(e.target.value);
            setOffset(0);
          }}
        >
          <option value="">Demo + Lab</option>
          <option value="demo">Demo only</option>
          <option value="lab">Lab only</option>
        </select>
        <Input
          type="date"
          value={dateFrom}
          onChange={(e) => {
            setDateFrom(e.target.value);
            setOffset(0);
          }}
          className="h-9 w-40"
        />
        <Input
          type="date"
          value={dateTo}
          onChange={(e) => {
            setDateTo(e.target.value);
            setOffset(0);
          }}
          className="h-9 w-40"
        />
        <Button variant="ghost" size="sm" onClick={resetFilters}>
          Clear
        </Button>
        {country && (
          <span className="flex items-center gap-1 rounded-full bg-muted px-2.5 py-1 text-xs">
            From {country === "LOCAL" ? "the local network" : COUNTRY_NAMES[country] ?? country}
            <button
              type="button"
              onClick={clearCountry}
              className="text-muted-foreground hover:text-foreground"
              aria-label="Remove the country filter"
            >
              x
            </button>
          </span>
        )}
      </div>

      <div className="rounded-lg border border-border bg-card">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>User</TableHead>
              <TableHead>Board</TableHead>
              <TableHead>Mode</TableHead>
              <TableHead>Started</TableHead>
              <TableHead>Length</TableHead>
              <TableHead>Origin</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Progress</TableHead>
              <TableHead>Files</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {page?.rows.map((row) => (
              <TableRow key={row.reservation_id}>
                <TableCell className="font-medium">{row.username}</TableCell>
                <TableCell className="text-muted-foreground">{row.lab_name}</TableCell>
                <TableCell>
                  <Badge variant={row.access_type === "lab" ? "default" : "secondary"}>
                    {row.access_type}
                  </Badge>
                </TableCell>
                <TableCell className="text-muted-foreground">{formatMoment(row.usage_start_time)}</TableCell>
                <TableCell>{formatDuration(row.duration_seconds)}</TableCell>
                <TableCell className="font-mono text-xs text-muted-foreground">
                  {row.origin_ip ?? "—"}
                </TableCell>
                <TableCell>
                  <StatusBadge status={row.status} />
                </TableCell>
                <TableCell>
                  <ProgressCell
                    total={row.objectives_total}
                    done={row.objectives_done}
                    complete={row.objectives_complete}
                  />
                </TableCell>
                <TableCell className="text-muted-foreground">
                  {row.bitstream_count || "—"}
                </TableCell>
                <TableCell className="text-right">
                  <Button variant="link" size="sm" onClick={() => openDetail(row.reservation_id)}>
                    Details
                  </Button>
                </TableCell>
              </TableRow>
            ))}
            {page && !page.rows.length && (
              <TableRow>
                <TableCell colSpan={10} className="py-8 text-center text-muted-foreground">
                  No sessions match these filters.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      {page && (
        <div className="flex items-center justify-between text-sm text-muted-foreground">
          <span>
            {page.total === 0
              ? "No results"
              : `${page.offset + 1}–${Math.min(page.offset + page.limit, page.total)} of ${page.total}`}
          </span>
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={page.offset === 0}
              onClick={() => setOffset(Math.max(offset - PAGE_SIZE, 0))}
            >
              Previous
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={page.offset + page.limit >= page.total}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Next
            </Button>
          </div>
        </div>
      )}

      <Dialog open={detail !== null} onOpenChange={(open) => !open && closeDetail()}>
        <DialogContent className="max-w-2xl">
          {detail && (
            <div className="space-y-4">
              <div>
                <h3 className="text-lg font-semibold">
                  {detail.username} on {detail.lab_name}
                </h3>
                <p className="text-sm text-muted-foreground">{detail.email}</p>
              </div>

              <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm">
                {[
                  ["Session", `#${detail.reservation_id}`],
                  ["Mode", detail.access_type],
                  ["Status", detail.status],
                  ["Booked", formatMoment(detail.created_at)],
                  ["Started", formatMoment(detail.usage_start_time)],
                  ["Ended", formatMoment(detail.usage_end_time)],
                  ["Length", formatDuration(detail.duration_seconds)],
                  ["Hardware ready", formatMoment(detail.hardware_started_at)],
                  ["Origin IP", detail.origin_ip ?? "—"],
                  ["Groups", detail.groups.length ? detail.groups.join(", ") : "—"],
                ].map(([label, value]) => (
                  <div key={label}>
                    <dt className="text-xs uppercase tracking-wide text-muted-foreground">{label}</dt>
                    <dd className="font-medium">{value}</dd>
                  </div>
                ))}
              </dl>

              <div>
                <p className="text-xs uppercase tracking-wide text-muted-foreground">Browser</p>
                <p className="break-all text-xs">{detail.user_agent ?? "—"}</p>
              </div>

              {detail.objectives.length > 0 && (
                <div>
                  <h4 className="mb-2 text-sm font-semibold">
                    Objectives ({detail.objectives_done}/{detail.objectives_total})
                  </h4>
                  <ul className="space-y-1 text-sm">
                    {detail.objectives.map((objective) => (
                      <li key={objective.key} className="flex items-center gap-2">
                        <span
                          className={
                            objective.done ? "text-emerald-600" : "text-muted-foreground"
                          }
                        >
                          {objective.done ? "✓" : "○"}
                        </span>
                        <span className={objective.done ? "" : "text-muted-foreground"}>
                          {objective.label}
                          {objective.is_required ? "" : " (optional)"}
                        </span>
                        <span className="ml-auto tabular-nums text-xs text-muted-foreground">
                          {objective.current}/{objective.target}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {detail.events.length > 0 && (
                <div>
                  <h4 className="mb-2 text-sm font-semibold">
                    What happened ({detail.events.length})
                  </h4>
                  {/* The ordered record of what the session did with the
                      board - the part that explains a score rather than
                      just reporting it. Scrolls: a busy session produces
                      dozens of these. */}
                  <ul className="max-h-48 space-y-1 overflow-y-auto rounded border border-border p-2 font-mono text-xs">
                    {detail.events.map((event, index) => (
                      <li key={index} className="flex gap-2">
                        <span className="shrink-0 text-muted-foreground">
                          {new Date(`${event.created_at}Z`).toLocaleTimeString()}
                        </span>
                        <span className="font-medium">{event.kind}</span>
                        <span className="truncate text-muted-foreground">
                          {Object.entries(event.payload)
                            .filter(([, value]) => value !== null && value !== undefined)
                            .map(([key, value]) => `${key}=${value}`)
                            .join(" ")}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div>
                <h4 className="mb-2 text-sm font-semibold">
                  Bitstreams uploaded ({detail.bitstreams.length})
                </h4>
                {detail.bitstreams.length ? (
                  <ul className="space-y-2">
                    {detail.bitstreams.map((bitstream) => (
                      <li
                        key={bitstream.id}
                        className="flex items-center justify-between gap-3 rounded border border-border p-2 text-sm"
                      >
                        <div className="min-w-0">
                          <p className="truncate font-medium">{bitstream.filename}</p>
                          <p className="font-mono text-xs text-muted-foreground">
                            {bitstream.sha256.slice(0, 16)}… · {(bitstream.size_bytes / 1024).toFixed(0)} kB ·{" "}
                            {formatMoment(bitstream.uploaded_at)}
                          </p>
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                          {/* Icon-free but always labelled: the colour is a
                              reinforcement of the word, never the message. */}
                          <span
                            className={`rounded px-1.5 py-0.5 text-xs font-medium ${
                              bitstream.programmed_ok === true
                                ? "bg-emerald-100 text-emerald-800"
                                : bitstream.programmed_ok === false
                                  ? "bg-red-100 text-red-800"
                                  : "bg-slate-100 text-slate-700"
                            }`}
                          >
                            {bitstream.programmed_ok === true
                              ? "programmed"
                              : bitstream.programmed_ok === false
                                ? "rejected"
                                : "unknown"}
                          </span>
                          {bitstream.has_file && (
                            <a
                              href={api.bitstreamDownloadUrl(bitstream.id, scope)}
                              className="text-xs text-primary hover:underline"
                            >
                              Download
                            </a>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-muted-foreground">
                    Nothing was uploaded in this session
                    {detail.access_type === "demo"
                      ? " — demo mode runs pre-built bitstreams, so there is nothing to archive."
                      : "."}
                  </p>
                )}
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
