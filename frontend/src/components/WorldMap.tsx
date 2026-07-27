import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import * as api from "../api/client";
import { GeoCount, UsageRow } from "../api/types";
import { COUNTRY_NAMES, COUNTRY_PATHS, WORLD_WIDTH } from "../lib/worldMap";
import { formatDuration } from "./Charts";

/**
 * Sessions by country.
 *
 * Sequential shading - one hue, light to dark - because the quantity is a
 * magnitude. A choropleth is the one place a rainbow palette is most
 * tempting and most wrong: hue carries identity, not amount, so a
 * red-to-green scale would have readers ranking countries by which hue
 * they happen to like.
 *
 * Countries with no sessions are filled in a neutral grey rather than the
 * palest step of the ramp, so "none" and "a few" are told apart by hue
 * and not by a shade difference nobody can resolve.
 */
const RAMP = ["#9ec5f4", "#5598e7", "#2a78d6", "#1c5cab", "#0d366b"];
const EMPTY_FILL = "#dbe3ec";
const EMPTY_HOVER = "#c2ccd9";
const OUTLINE = "#94a3b8";
const HOVER_OUTLINE = "#0f172a";
const SELECTED_OUTLINE = "#4f46e5";

// Antarctica and the empty high Arctic are cropped out of the 1000x500
// projection: they are a sixth of the height and will never hold a
// session, and dropping them makes every populated country bigger.
const VIEWBOX = `0 18 ${WORLD_WIDTH} 392`;

function formatMoment(iso: string | null): string {
  if (!iso) return "—";
  return new Date(`${iso}Z`).toLocaleString();
}

export default function WorldMap({
  data,
  unlocated,
  available,
  scope,
  days,
}: {
  data: GeoCount[];
  unlocated: number;
  available: boolean;
  scope: "admin" | "instructor";
  days: number;
}) {
  const [hover, setHover] = useState<{ code: string; x: number; y: number } | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [sessions, setSessions] = useState<UsageRow[] | null>(null);

  // "LOCAL" is a real bucket but not a place - sessions driven from
  // inside the lab's own networks. Shown as a figure beside the map
  // rather than painted onto a country.
  const local = data.find((entry) => entry.country_code === "LOCAL")?.count ?? 0;
  const countries = data.filter((entry) => entry.country_code !== "LOCAL");
  const counts = new Map(countries.map((entry) => [entry.country_code, entry.count]));
  const max = Math.max(1, ...countries.map((entry) => entry.count));

  const fetchUsage = scope === "admin" ? api.getAdminUsage : api.getInstructorUsage;
  const usageHref = scope === "admin" ? "/admin/usage" : "/instructor/usage";

  useEffect(() => {
    if (!selected) {
      setSessions(null);
      return;
    }
    let cancelled = false;
    setSessions(null);
    fetchUsage({ country: selected, limit: 5 })
      .then((page) => {
        if (!cancelled) setSessions(page.rows);
      })
      .catch(() => {
        if (!cancelled) setSessions([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selected, scope, days]);

  // A country that drops out of the selected period must not stay
  // selected with a stale panel under it.
  useEffect(() => {
    if (selected && selected !== "LOCAL" && !counts.has(selected)) setSelected(null);
  }, [days, data]);

  const fillFor = (code: string) => {
    const count = counts.get(code);
    if (!count) return hover?.code === code ? EMPTY_HOVER : EMPTY_FILL;
    // Stepped, not a continuous gradient: a reader can match a country to
    // a legend step; nobody can match a shade to a point on a gradient.
    const step = Math.min(RAMP.length - 1, Math.floor((count / max) * RAMP.length));
    return RAMP[step];
  };

  const nameFor = (code: string) => COUNTRY_NAMES[code] ?? code;
  const selectedCount = selected ? (counts.get(selected) ?? (selected === "LOCAL" ? local : 0)) : 0;

  return (
    <div>
      {!available && (
        <p className="mb-3 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          No IP-to-country database is installed, so sessions cannot be placed on the map. Install one
          with <code>deploy/fetch_geoip_db.py</code> and restart the backend.
        </p>
      )}

      <div className="grid gap-4 lg:grid-cols-[1fr_260px]">
        <div className="relative">
          <svg
            viewBox={VIEWBOX}
            className="w-full overflow-hidden rounded-md border border-border bg-card"
            role="img"
            aria-label="Sessions by country"
            onMouseLeave={() => setHover(null)}
          >
            {Object.entries(COUNTRY_PATHS).map(([code, d]) => {
              const isHovered = hover?.code === code;
              const isSelected = selected === code;
              return (
                <path
                  key={code}
                  d={d}
                  fill={fillFor(code)}
                  // Hover and selection are carried by the outline, not by
                  // repainting the fill of a country that has data: the
                  // fill *is* the value, and changing it would make the
                  // map briefly misreport how busy that country is. The
                  // small brightness nudge below is a cue, not the value.
                  stroke={isSelected ? SELECTED_OUTLINE : isHovered ? HOVER_OUTLINE : OUTLINE}
                  strokeWidth={isSelected ? 1.4 : isHovered ? 1.1 : 0.35}
                  strokeLinejoin="round"
                  className="cursor-pointer"
                  style={{ filter: isHovered ? "brightness(0.92)" : undefined }}
                  onMouseMove={(event) => {
                    const box = event.currentTarget.ownerSVGElement?.getBoundingClientRect();
                    if (!box) return;
                    setHover({ code, x: event.clientX - box.left, y: event.clientY - box.top });
                  }}
                  onClick={() => setSelected(isSelected ? null : code)}
                />
              );
            })}

            {/* Drawn last so the selected outline is never painted over by
                a neighbour that comes later in the list. */}
            {selected && COUNTRY_PATHS[selected] && (
              <path
                d={COUNTRY_PATHS[selected]}
                fill="none"
                stroke={SELECTED_OUTLINE}
                strokeWidth={1.4}
                strokeLinejoin="round"
                pointerEvents="none"
              />
            )}
          </svg>

          {hover && (
            <div
              className="pointer-events-none absolute z-10 whitespace-nowrap rounded border border-border bg-card px-2 py-1 text-xs shadow-md"
              style={{ left: hover.x, top: hover.y, transform: "translate(-50%, -130%)" }}
            >
              <span className="font-medium">{nameFor(hover.code)}</span>{" "}
              <span className="text-muted-foreground">
                {counts.get(hover.code)
                  ? `${counts.get(hover.code)} session${counts.get(hover.code) === 1 ? "" : "s"}`
                  : "no sessions"}
              </span>
            </div>
          )}

          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-muted-foreground">
            <span className="flex items-center gap-1">
              <span
                className="inline-block h-2.5 w-4 rounded-[2px] border border-border"
                style={{ background: EMPTY_FILL }}
              />
              none
            </span>
            <span className="flex items-center gap-1">
              1
              {RAMP.map((color) => (
                <span key={color} className="inline-block h-2.5 w-4 rounded-[2px]" style={{ background: color }} />
              ))}
              {max}
            </span>
            <span className="ml-auto">
              IP-to-country data by{" "}
              <a href="https://db-ip.com" target="_blank" rel="noopener noreferrer" className="underline">
                db-ip.com
              </a>{" "}
              (CC BY 4.0)
            </span>
          </div>
        </div>

        <div className="text-sm">
          {selected ? (
            <div>
              <div className="mb-2 flex items-start justify-between gap-2">
                <div>
                  <h4 className="font-semibold">
                    {selected === "LOCAL" ? "Local network" : nameFor(selected)}
                  </h4>
                  <p className="text-xs text-muted-foreground">
                    {selectedCount} session{selectedCount === 1 ? "" : "s"} in this period
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setSelected(null)}
                  className="shrink-0 text-xs text-muted-foreground hover:text-foreground"
                >
                  clear
                </button>
              </div>

              {sessions === null ? (
                <p className="text-xs text-muted-foreground">Loading sessions…</p>
              ) : sessions.length ? (
                <>
                  <ul className="space-y-2">
                    {sessions.map((row) => (
                      <li key={row.reservation_id} className="rounded border border-border p-2">
                        <div className="flex items-baseline justify-between gap-2">
                          <span className="truncate font-medium">{row.username}</span>
                          <span className="shrink-0 text-xs text-muted-foreground">
                            {formatDuration(row.duration_seconds)}
                          </span>
                        </div>
                        <p className="truncate text-xs text-muted-foreground">{row.lab_name}</p>
                        <p className="text-xs text-muted-foreground">
                          {formatMoment(row.usage_start_time ?? row.created_at)}
                        </p>
                      </li>
                    ))}
                  </ul>
                  <Link
                    to={`${usageHref}?country=${selected}`}
                    className="mt-2 inline-block text-xs text-primary hover:underline"
                  >
                    See every session from here
                  </Link>
                </>
              ) : (
                <p className="text-xs text-muted-foreground">No session has been opened from here yet.</p>
              )}
            </div>
          ) : (
            <>
              <h4 className="mb-2 text-xs uppercase tracking-wide text-muted-foreground">By country</h4>
              {countries.length ? (
                <ol className="space-y-1">
                  {countries.slice(0, 12).map((entry) => (
                    <li key={entry.country_code}>
                      <button
                        type="button"
                        onClick={() => setSelected(entry.country_code)}
                        className="flex w-full items-baseline justify-between gap-2 text-left hover:text-primary"
                      >
                        <span className="truncate" title={nameFor(entry.country_code)}>
                          {nameFor(entry.country_code)}
                        </span>
                        <span className="font-medium">{entry.count}</span>
                      </button>
                    </li>
                  ))}
                </ol>
              ) : (
                <p className="text-muted-foreground">
                  {available
                    ? "No session has been opened from a public address yet."
                    : "Nothing to show without a database."}
                </p>
              )}
              <p className="mt-2 text-xs text-muted-foreground">
                Click a country - on the map or in this list - to see its sessions.
              </p>
            </>
          )}

          {(local > 0 || unlocated > 0) && (
            <dl className="mt-3 space-y-1 border-t border-border pt-2 text-xs text-muted-foreground">
              {local > 0 && (
                <div className="flex justify-between gap-2">
                  <dt>
                    <button
                      type="button"
                      onClick={() => setSelected(selected === "LOCAL" ? null : "LOCAL")}
                      className="hover:text-foreground hover:underline"
                      title="Sessions opened from inside the lab's own network"
                    >
                      Local network
                    </button>
                  </dt>
                  <dd className="font-medium text-foreground">{local}</dd>
                </div>
              )}
              {unlocated > 0 && (
                <div className="flex justify-between gap-2">
                  <dt title="Reservations with no recorded origin - either never accessed, or made before origins were recorded">
                    No origin recorded
                  </dt>
                  <dd className="font-medium text-foreground">{unlocated}</dd>
                </div>
              )}
            </dl>
          )}
        </div>
      </div>
    </div>
  );
}
