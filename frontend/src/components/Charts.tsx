/**
 * Small hand-rolled SVG charts for the admin dashboard.
 *
 * No charting library: the four shapes below are the only ones this panel
 * needs, and each is a few dozen lines of SVG - not worth ~150 kB of
 * bundle, a build-time dependency, and a styling layer to override.
 *
 * Colour comes from a validated categorical palette (blue, orange, aqua,
 * yellow - in that fixed order, never cycled) and a single-hue blue ramp
 * for magnitude. The order is the colour-blind-safety mechanism, not a
 * preference: it was chosen because every adjacent pair stays separable
 * under protanopia/deuteranopia. Three of the four sit below 3:1 contrast
 * against a white surface, so identity is never carried by colour alone -
 * every chart here ships a legend, and the dashboard pairs them with the
 * same numbers in table form.
 */
import { ReactNode, useState } from "react";

// Categorical slots, in fixed assignment order.
export const SERIES_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"];

// Single-hue sequential ramp (blue 100 -> 700), light = near zero.
const SEQUENTIAL = ["#cde2fb", "#9ec5f4", "#5598e7", "#2a78d6", "#1c5cab", "#0d366b"];

const AXIS = "#94a3b8";
const GRID = "#e2e8f0";

/** Stable colour for an entity, so filtering the chart never repaints the
 *  survivors - the colour follows the lab, not its current rank. */
export function colorForIndex(index: number): string {
  return SERIES_COLORS[index % SERIES_COLORS.length];
}

export function formatDuration(totalSeconds: number | null): string {
  if (totalSeconds === null) return "-";
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  if (minutes < 60) return seconds ? `${minutes}m ${seconds}s` : `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m`;
}

function Tooltip({
  x,
  y,
  children,
}: {
  // Accepts a percentage string as well as pixels: the charts are drawn in
  // a scaled viewBox, so their hover position is only meaningful as a
  // fraction of the rendered width.
  x: number | string;
  y: number | string;
  children: ReactNode;
}) {
  return (
    <div
      className="pointer-events-none absolute z-10 whitespace-nowrap rounded border border-border bg-card px-2 py-1 text-xs shadow-md"
      style={{ left: x, top: y, transform: "translate(-50%, -115%)" }}
    >
      {children}
    </div>
  );
}

export function ChartLegend({ items }: { items: { name: string; color: string }[] }) {
  return (
    <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
      {items.map((item) => (
        <span key={item.name} className="flex items-center gap-1.5">
          <span
            aria-hidden
            className="inline-block h-2.5 w-2.5 rounded-sm"
            style={{ background: item.color }}
          />
          {item.name}
        </span>
      ))}
    </div>
  );
}

export interface Series {
  name: string;
  color: string;
  points: { date: string; count: number }[];
}

/**
 * Sessions over time, one line per lab.
 *
 * Series arrive sparse (a lab with no sessions on a day has no point), so
 * they are aligned onto the union of all dates first - without that, two
 * lines with different point counts would be drawn against different
 * x-scales and simply lie.
 */
export function LineChart({ series, height = 220 }: { series: Series[]; height?: number }) {
  const [hover, setHover] = useState<number | null>(null);

  const dates = Array.from(new Set(series.flatMap((s) => s.points.map((p) => p.date)))).sort();
  if (!dates.length) {
    return <p className="py-8 text-center text-sm text-muted-foreground">No sessions in this period yet.</p>;
  }

  const values = series.map((s) => {
    const byDate = new Map(s.points.map((p) => [p.date, p.count]));
    return dates.map((d) => byDate.get(d) ?? 0);
  });

  const width = 760;
  const padding = { top: 12, right: 16, bottom: 26, left: 34 };
  const plotWidth = width - padding.left - padding.right;
  const plotHeight = height - padding.top - padding.bottom;
  const maxValue = Math.max(1, ...values.flat());

  const xAt = (index: number) =>
    padding.left + (dates.length === 1 ? plotWidth / 2 : (index / (dates.length - 1)) * plotWidth);
  const yAt = (value: number) => padding.top + plotHeight - (value / maxValue) * plotHeight;

  const ticks = [0, Math.round(maxValue / 2), maxValue].filter((v, i, a) => a.indexOf(v) === i);

  return (
    <div className="relative">
      <ChartLegend items={series.map((s) => ({ name: s.name, color: s.color }))} />
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full"
        role="img"
        aria-label="Sessions per day, one line per lab"
        onMouseLeave={() => setHover(null)}
        onMouseMove={(event) => {
          const rect = event.currentTarget.getBoundingClientRect();
          const relative = ((event.clientX - rect.left) / rect.width) * width;
          const ratio = (relative - padding.left) / plotWidth;
          const index = Math.round(ratio * (dates.length - 1));
          setHover(Math.min(Math.max(index, 0), dates.length - 1));
        }}
      >
        {ticks.map((tick) => (
          <g key={tick}>
            <line x1={padding.left} x2={width - padding.right} y1={yAt(tick)} y2={yAt(tick)} stroke={GRID} strokeWidth={1} />
            <text x={padding.left - 6} y={yAt(tick) + 3} textAnchor="end" fontSize={10} fill={AXIS}>
              {tick}
            </text>
          </g>
        ))}

        {series.map((s, seriesIndex) => (
          <path
            key={s.name}
            fill="none"
            stroke={s.color}
            strokeWidth={2}
            strokeLinejoin="round"
            strokeLinecap="round"
            d={values[seriesIndex]
              .map((value, index) => `${index === 0 ? "M" : "L"}${xAt(index)},${yAt(value)}`)
              .join(" ")}
          />
        ))}

        {hover !== null && (
          <>
            <line
              x1={xAt(hover)}
              x2={xAt(hover)}
              y1={padding.top}
              y2={padding.top + plotHeight}
              stroke={AXIS}
              strokeWidth={1}
              strokeDasharray="3 3"
            />
            {series.map((s, seriesIndex) => (
              <circle
                key={s.name}
                cx={xAt(hover)}
                cy={yAt(values[seriesIndex][hover])}
                r={4}
                fill={s.color}
                // A 2px surface ring keeps two coincident dots readable
                // as two, instead of one muddled blob.
                stroke="#ffffff"
                strokeWidth={2}
              />
            ))}
          </>
        )}

        {[0, Math.floor((dates.length - 1) / 2), dates.length - 1]
          .filter((v, i, a) => a.indexOf(v) === i)
          .map((index) => (
            <text
              key={index}
              x={xAt(index)}
              y={height - 8}
              textAnchor={index === 0 ? "start" : index === dates.length - 1 ? "end" : "middle"}
              fontSize={10}
              fill={AXIS}
            >
              {dates[index]}
            </text>
          ))}
      </svg>

      {hover !== null && (
        <Tooltip x={`${(xAt(hover) / width) * 100}%`} y={16}>
          <div className="font-medium">{dates[hover]}</div>
          {series.map((s, seriesIndex) => (
            <div key={s.name} className="flex items-center gap-1.5">
              <span aria-hidden className="inline-block h-2 w-2 rounded-sm" style={{ background: s.color }} />
              <span className="text-muted-foreground">{s.name}</span>
              <span className="ml-auto font-medium">{values[seriesIndex][hover]}</span>
            </div>
          ))}
        </Tooltip>
      )}
    </div>
  );
}

/** Horizontal bars with the value written on each one - a bar list rather
 *  than a pie, because comparing lengths against a shared baseline is the
 *  one thing people read accurately. */
export function BarList({
  items,
}: {
  items: { label: string; value: number; color?: string; hint?: string }[];
}) {
  const max = Math.max(1, ...items.map((item) => item.value));
  if (!items.length) {
    return <p className="py-6 text-center text-sm text-muted-foreground">Nothing recorded yet.</p>;
  }
  return (
    <div className="space-y-2">
      {items.map((item, index) => (
        <div key={item.label} className="flex items-center gap-3 text-sm">
          <span className="w-36 shrink-0 truncate text-muted-foreground" title={item.label}>
            {item.label}
          </span>
          <span className="h-4 flex-1 rounded-sm bg-muted">
            <span
              className="block h-4 rounded-sm"
              style={{
                width: `${Math.max((item.value / max) * 100, 2)}%`,
                background: item.color ?? SERIES_COLORS[index % SERIES_COLORS.length],
              }}
            />
          </span>
          <span className="w-24 shrink-0 text-right font-medium">{item.hint ?? item.value}</span>
        </div>
      ))}
    </div>
  );
}

/** Session-length distribution. One series, so no legend - the title
 *  names it. */
export function Histogram({
  buckets,
}: {
  buckets: { lower_seconds: number; upper_seconds: number; count: number }[];
}) {
  const [hover, setHover] = useState<number | null>(null);
  if (!buckets.length) {
    return <p className="py-6 text-center text-sm text-muted-foreground">No completed sessions yet.</p>;
  }
  const max = Math.max(...buckets.map((b) => b.count));
  return (
    <div className="relative">
      <div className="flex h-32 items-end gap-[2px]">
        {buckets.map((bucket, index) => (
          <div
            key={bucket.lower_seconds}
            className="flex-1 rounded-t-[4px]"
            style={{
              height: `${Math.max((bucket.count / max) * 100, 3)}%`,
              background: SERIES_COLORS[0],
              opacity: hover === null || hover === index ? 1 : 0.55,
            }}
            onMouseEnter={() => setHover(index)}
            onMouseLeave={() => setHover(null)}
          />
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[10px] text-muted-foreground">
        <span>{formatDuration(buckets[0].lower_seconds)}</span>
        <span>{formatDuration(buckets[buckets.length - 1].upper_seconds)}</span>
      </div>
      {hover !== null && (
        <Tooltip x={`${((hover + 0.5) / buckets.length) * 100}%`} y={0}>
          <span className="font-medium">{buckets[hover].count}</span>{" "}
          <span className="text-muted-foreground">
            session(s) lasting {formatDuration(buckets[hover].lower_seconds)}-
            {formatDuration(buckets[hover].upper_seconds)}
          </span>
        </Tooltip>
      )}
    </div>
  );
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** When the boards are actually busy: weekday x hour, shaded by session
 *  count. Sequential (one hue, light to dark) because the quantity is a
 *  magnitude, not an identity. */
export function Heatmap({ cells }: { cells: { weekday: number; hour: number; count: number }[] }) {
  const [hover, setHover] = useState<{ weekday: number; hour: number; count: number } | null>(null);
  const byKey = new Map(cells.map((cell) => [`${cell.weekday}-${cell.hour}`, cell.count]));
  const max = Math.max(1, ...cells.map((cell) => cell.count));

  const shade = (count: number) => {
    if (!count) return "var(--muted)";
    // Steps, not a continuous gradient: a reader can match a cell to a
    // legend step, but not to a point on a gradient.
    const step = Math.min(SEQUENTIAL.length - 1, Math.floor((count / max) * SEQUENTIAL.length));
    return SEQUENTIAL[step];
  };

  return (
    <div className="relative overflow-x-auto">
      <div className="min-w-[560px]">
        <div className="flex">
          <span className="w-8 shrink-0" />
          {Array.from({ length: 24 }, (_, hour) => (
            <span key={hour} className="flex-1 text-center text-[9px] text-muted-foreground">
              {hour % 3 === 0 ? hour : ""}
            </span>
          ))}
        </div>
        {WEEKDAYS.map((label, weekday) => (
          <div key={label} className="flex items-center">
            <span className="w-8 shrink-0 text-[10px] text-muted-foreground">{label}</span>
            {Array.from({ length: 24 }, (_, hour) => {
              const count = byKey.get(`${weekday}-${hour}`) ?? 0;
              return (
                <span
                  key={hour}
                  className="m-[1px] h-4 flex-1 rounded-[2px]"
                  style={{ background: shade(count) }}
                  onMouseEnter={() => setHover({ weekday, hour, count })}
                  onMouseLeave={() => setHover(null)}
                />
              );
            })}
          </div>
        ))}
      </div>
      <div className="mt-2 flex items-center gap-1 text-[10px] text-muted-foreground">
        <span>less</span>
        {SEQUENTIAL.map((color) => (
          <span key={color} className="h-2.5 w-4 rounded-[2px]" style={{ background: color }} />
        ))}
        <span>more</span>
      </div>
      {hover && (
        <div className="mt-1 text-xs text-muted-foreground">
          {WEEKDAYS[hover.weekday]} {String(hover.hour).padStart(2, "0")}:00 -{" "}
          <span className="font-medium text-foreground">{hover.count}</span> session(s)
        </div>
      )}
    </div>
  );
}

export function StatTile({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="rounded-lg border border-border bg-card p-4">
      <p className="text-xs uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold">{value}</p>
      {hint && <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}
