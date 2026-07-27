import { Link } from "react-router-dom";
import { AdminOverview } from "../api/types";
import {
  BarList,
  ChartLegend,
  Heatmap,
  Histogram,
  LineChart,
  StatTile,
  colorForIndex,
  formatDuration,
} from "./Charts";
import WorldMap from "./WorldMap";

/**
 * The dashboard body. Rendered identically for an admin (all activity)
 * and an instructor (their own groups only) - the two differ in what the
 * server put in `overview`, not in how it is presented, so there is one
 * component rather than two that drift.
 */
export default function OverviewPanel({
  overview,
  scope,
  days,
  onDaysChange,
}: {
  overview: AdminOverview;
  scope: "admin" | "instructor";
  days: number;
  onDaysChange: (days: number) => void;
}) {
  // Colour is keyed on lab id, sorted, so a lab dropping out of the
  // period never repaints the ones that remain.
  const labOrder = [...overview.per_lab].sort((a, b) => a.lab_id - b.lab_id).map((lab) => lab.lab_id);
  const colorForLab = (labId: number) => colorForIndex(Math.max(labOrder.indexOf(labId), 0));

  const series = overview.daily_by_lab.map((entry) => ({
    name: entry.lab_name,
    color: colorForLab(entry.lab_id),
    points: entry.points,
  }));

  const usageHref = scope === "admin" ? "/admin/usage" : "/instructor/usage";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">Activity</h2>
        {/* One filter row, above the charts, driving all of them at once. */}
        <div className="flex gap-1 rounded-md border border-border p-0.5 text-sm">
          {[
            { label: "30 days", value: 30 },
            { label: "90 days", value: 90 },
            { label: "1 year", value: 365 },
            { label: "All time", value: 3650 },
          ].map((option) => (
            <button
              key={option.value}
              type="button"
              onClick={() => onDaysChange(option.value)}
              className={`rounded px-2.5 py-1 ${
                days === option.value ? "bg-muted font-medium" : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <StatTile label="Sessions" value={overview.total_sessions} hint="in the selected period" />
        <StatTile label="Active now" value={overview.active_now} hint="sessions running" />
        <StatTile label="Last 7 days" value={overview.sessions_last_7_days} hint="sessions started" />
        <StatTile
          label="Board time"
          value={formatDuration(overview.total_seconds_used)}
          hint="total occupied"
        />
        <StatTile
          label={scope === "admin" ? "Members" : "Students"}
          value={overview.total_users}
          hint={scope === "admin" ? "registered" : "in your groups"}
        />
      </div>

      <section className="rounded-lg border border-border bg-card p-4">
        <h3 className="mb-1 text-sm font-semibold">Sessions per day</h3>
        <p className="mb-3 text-xs text-muted-foreground">
          One line per board. The same totals are in the table below - several of these hues sit close
          to the page background, so nothing here depends on telling them apart by colour alone.
        </p>
        <LineChart series={series} />
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="rounded-lg border border-border bg-card p-4">
          <h3 className="mb-3 text-sm font-semibold">Sessions per board</h3>
          <BarList
            items={overview.per_lab.map((lab) => ({
              label: lab.lab_name,
              value: lab.count,
              color: colorForLab(lab.lab_id),
            }))}
          />
        </section>

        <section className="rounded-lg border border-border bg-card p-4">
          <h3 className="mb-1 text-sm font-semibold">Session length</h3>
          <p className="mb-3 text-xs text-muted-foreground">
            How long sessions actually ran - a spike at the far right means people are using their whole
            slot, which is the signal that the quota is too short.
          </p>
          <Histogram buckets={overview.duration_histogram} />
        </section>
      </div>

      <section className="rounded-lg border border-border bg-card p-4">
        <h3 className="mb-1 text-sm font-semibold">Where sessions come from</h3>
        <p className="mb-3 text-xs text-muted-foreground">
          The country each session was actually opened from, over the same period as the charts above.
          Addresses are resolved against a local database - no student's IP is sent anywhere.
        </p>
        <WorldMap
          data={overview.geo}
          unlocated={overview.geo_unlocated}
          available={overview.geo_available}
          scope={scope}
          days={days}
        />
      </section>

      <section className="rounded-lg border border-border bg-card p-4">
        <h3 className="mb-1 text-sm font-semibold">When the boards are busy</h3>
        <p className="mb-3 text-xs text-muted-foreground">
          Session starts by weekday and hour (UTC). The dark cells are when hardware contention actually
          happens - which is where an extra board would pay for itself.
        </p>
        <Heatmap cells={overview.heatmap} />
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="rounded-lg border border-border bg-card p-4">
          <h3 className="mb-3 text-sm font-semibold">Most active users</h3>
          <BarList
            items={overview.top_users.map((user) => ({
              label: user.username,
              value: user.total_seconds,
              color: colorForIndex(0),
              hint: `${formatDuration(user.total_seconds)} / ${user.session_count}`,
            }))}
          />
          <p className="mt-2 text-xs text-muted-foreground">Total board time / session count.</p>
        </section>

        <section className="rounded-lg border border-border bg-card p-4">
          <div className="mb-3 flex items-center justify-between">
            <h3 className="text-sm font-semibold">Latest sessions</h3>
            <Link to={usageHref} className="text-xs text-primary hover:underline">
              Full log
            </Link>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-xs text-muted-foreground">
                  <th className="py-1.5 pr-3 font-medium">User</th>
                  <th className="py-1.5 pr-3 font-medium">Board</th>
                  <th className="py-1.5 pr-3 font-medium">Started</th>
                  <th className="py-1.5 font-medium">Length</th>
                </tr>
              </thead>
              <tbody>
                {overview.latest_uses.map((row) => (
                  <tr key={row.reservation_id} className="border-b border-border/50 last:border-0">
                    <td className="py-1.5 pr-3">
                      <Link to={`${usageHref}?reservation=${row.reservation_id}`} className="hover:underline">
                        {row.username}
                      </Link>
                    </td>
                    <td className="py-1.5 pr-3 text-muted-foreground">{row.lab_name}</td>
                    <td className="py-1.5 pr-3 text-muted-foreground">
                      {row.usage_start_time ? new Date(row.usage_start_time + "Z").toLocaleString() : "-"}
                    </td>
                    <td className="py-1.5">{formatDuration(row.duration_seconds)}</td>
                  </tr>
                ))}
                {!overview.latest_uses.length && (
                  <tr>
                    <td colSpan={4} className="py-4 text-center text-muted-foreground">
                      No sessions yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      {/* The table view the chart's colour-contrast relief requires: the
          same per-board totals, readable without relying on hue at all. */}
      <section className="rounded-lg border border-border bg-card p-4">
        <h3 className="mb-3 text-sm font-semibold">Totals by board</h3>
        <ChartLegend
          items={overview.per_lab.map((lab) => ({ name: lab.lab_name, color: colorForLab(lab.lab_id) }))}
        />
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border text-left text-xs text-muted-foreground">
              <th className="py-1.5 pr-3 font-medium">Board</th>
              <th className="py-1.5 pr-3 font-medium">Sessions</th>
              <th className="py-1.5 font-medium">Share</th>
            </tr>
          </thead>
          <tbody>
            {overview.per_lab.map((lab) => (
              <tr key={lab.lab_id} className="border-b border-border/50 last:border-0">
                <td className="py-1.5 pr-3">{lab.lab_name}</td>
                <td className="py-1.5 pr-3">{lab.count}</td>
                <td className="py-1.5 text-muted-foreground">
                  {overview.total_sessions
                    ? `${Math.round((lab.count / overview.total_sessions) * 100)}%`
                    : "-"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
