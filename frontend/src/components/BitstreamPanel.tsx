import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import * as api from "../api/client";
import { BitstreamPage, Lab, PlagiarismReport } from "../api/types";
import { useToast } from "../context/ToastContext";

const PAGE_SIZE = 50;

function formatMoment(iso: string): string {
  return new Date(`${iso}Z`).toLocaleString();
}

/**
 * The archive of bitstreams users programmed onto the boards, and the
 * report of identical ones.
 *
 * A bitstream lives in the FPGA's configuration RAM, which is erased by a
 * power cycle and overwritten by the next upload - so unless it is copied
 * here as it goes past, what a session actually ran is unrecoverable
 * minutes later.
 */
export default function BitstreamPanel({ scope }: { scope: "admin" | "instructor" }) {
  const { showError } = useToast();
  const [page, setPage] = useState<BitstreamPage | null>(null);
  const [report, setReport] = useState<PlagiarismReport | null>(null);
  const [labs, setLabs] = useState<Lab[]>([]);
  const [labId, setLabId] = useState("");
  const [sha, setSha] = useState("");
  const [offset, setOffset] = useState(0);
  const [showReport, setShowReport] = useState(false);

  const fetchList = scope === "admin" ? api.getBitstreams : api.getInstructorBitstreams;
  const fetchReport = scope === "admin" ? api.getPlagiarismReport : api.getInstructorPlagiarism;

  useEffect(() => {
    api.getLabs().then(setLabs).catch(() => setLabs([]));
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchList({
      lab_id: labId ? Number(labId) : undefined,
      sha256: sha || undefined,
      limit: PAGE_SIZE,
      offset,
    })
      .then((data) => {
        if (!cancelled) setPage(data);
      })
      .catch((err) => showError(err instanceof api.ApiError ? err.message : "Failed to load the archive"));
    return () => {
      cancelled = true;
    };
  }, [labId, sha, offset, scope]);

  useEffect(() => {
    if (!showReport) return;
    fetchReport(labId ? Number(labId) : undefined)
      .then(setReport)
      .catch((err) => showError(err instanceof api.ApiError ? err.message : "Failed to build the report"));
  }, [showReport, labId, scope]);

  const nameFor = (userId: number) =>
    report?.nodes.find((node) => node.user_id === userId)?.username ?? `#${userId}`;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2">
        <select
          className="h-9 rounded-md border border-border bg-card px-2 text-sm"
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
        <Input
          value={sha}
          onChange={(e) => {
            setSha(e.target.value);
            setOffset(0);
          }}
          placeholder="Filter by hash (prefix)"
          className="h-9 w-64 font-mono"
        />
        <Button variant={showReport ? "default" : "outline"} size="sm" onClick={() => setShowReport(!showReport)}>
          {showReport ? "Hide" : "Show"} identical-upload report
        </Button>
      </div>

      {showReport && (
        <section className="rounded-lg border border-border bg-card p-4">
          <h3 className="text-sm font-semibold">Identical uploads</h3>
          <p className="mb-3 mt-1 text-xs text-muted-foreground">
            Files that are byte-for-byte the same and were submitted by more than one person. Quartus does
            not produce reproducible output, so two people who compiled the same design independently get
            different files - a match here means the same <em>file</em> was shared. Whether that was
            collaboration, a common starting point, or copying is not something this page can tell you.
            Files a staff account uploaded first are excluded, since those are handed to the class on
            purpose.
          </p>

          {report === null && <p className="text-sm text-muted-foreground">Building report...</p>}

          {report && !report.clusters.length && (
            <p className="text-sm text-muted-foreground">No identical uploads between different people.</p>
          )}

          {report && report.clusters.length > 0 && (
            <div className="space-y-4">
              <div className="space-y-3">
                {report.clusters.map((cluster) => (
                  <div key={cluster.sha256} className="rounded border border-border p-3">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <span className="font-medium">{cluster.filename}</span>
                      <span className="font-mono text-xs text-muted-foreground">
                        {cluster.sha256.slice(0, 24)}… · {(cluster.size_bytes / 1024).toFixed(0)} kB ·{" "}
                        {cluster.lab_name}
                      </span>
                    </div>
                    <ol className="mt-2 space-y-1 text-sm">
                      {cluster.uploads.map((upload, index) => (
                        <li key={upload.user_id} className="flex items-center gap-2">
                          <span className="w-24 shrink-0 text-xs text-muted-foreground">
                            {index === 0 ? "first" : `+${index}`}
                          </span>
                          <span className="font-medium">{upload.username}</span>
                          <span className="text-xs text-muted-foreground">
                            {formatMoment(upload.uploaded_at)}
                          </span>
                        </li>
                      ))}
                    </ol>
                  </div>
                ))}
              </div>

              {report.edges.length > 0 && (
                <div>
                  <h4 className="mb-2 text-sm font-semibold">Who shares files with whom</h4>
                  <ul className="space-y-1 text-sm">
                    {report.edges.map((edge) => (
                      <li key={`${edge.source_user_id}-${edge.target_user_id}`}>
                        <span className="font-medium">{nameFor(edge.source_user_id)}</span>
                        <span className="text-muted-foreground"> → </span>
                        <span className="font-medium">{nameFor(edge.target_user_id)}</span>
                        <span className="text-muted-foreground">
                          {" "}
                          — {edge.weight} shared file{edge.weight === 1 ? "" : "s"}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      <div className="rounded-lg border border-border bg-card">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>File</TableHead>
              <TableHead>User</TableHead>
              <TableHead>Board</TableHead>
              <TableHead>Size</TableHead>
              <TableHead>Hash</TableHead>
              <TableHead>Result</TableHead>
              <TableHead>Uploaded</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {page?.rows.map((row) => (
              <TableRow key={row.id}>
                <TableCell className="font-medium">{row.filename}</TableCell>
                <TableCell>{row.username}</TableCell>
                <TableCell className="text-muted-foreground">{row.lab_name}</TableCell>
                <TableCell className="text-muted-foreground">
                  {(row.size_bytes / 1024).toFixed(0)} kB
                </TableCell>
                <TableCell>
                  <button
                    type="button"
                    className="font-mono text-xs text-primary hover:underline"
                    title="Find every copy of this exact file"
                    onClick={() => {
                      setSha(row.sha256);
                      setOffset(0);
                    }}
                  >
                    {row.sha256.slice(0, 12)}…
                  </button>
                </TableCell>
                <TableCell>
                  <span
                    className={`rounded px-1.5 py-0.5 text-xs font-medium ${
                      row.programmed_ok === true
                        ? "bg-emerald-100 text-emerald-800"
                        : row.programmed_ok === false
                          ? "bg-red-100 text-red-800"
                          : "bg-slate-100 text-slate-700"
                    }`}
                  >
                    {row.programmed_ok === true
                      ? "programmed"
                      : row.programmed_ok === false
                        ? "rejected"
                        : "unknown"}
                  </span>
                </TableCell>
                <TableCell className="text-muted-foreground">{formatMoment(row.uploaded_at)}</TableCell>
                <TableCell className="text-right">
                  {row.has_file ? (
                    <a
                      href={api.bitstreamDownloadUrl(row.id, scope)}
                      className="text-sm text-primary hover:underline"
                    >
                      Download
                    </a>
                  ) : (
                    <span className="text-xs text-muted-foreground" title="Only the record remains">
                      no file
                    </span>
                  )}
                </TableCell>
              </TableRow>
            ))}
            {page && !page.rows.length && (
              <TableRow>
                <TableCell colSpan={8} className="py-8 text-center text-muted-foreground">
                  Nothing archived yet. Bitstreams appear here once someone uploads one in Lab mode.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      {page && page.total > PAGE_SIZE && (
        <div className="flex items-center justify-between text-sm text-muted-foreground">
          <span>
            {page.offset + 1}–{Math.min(page.offset + page.limit, page.total)} of {page.total}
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
    </div>
  );
}
