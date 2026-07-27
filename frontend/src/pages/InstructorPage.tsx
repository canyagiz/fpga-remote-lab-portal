import { useEffect, useState } from "react";
import BitstreamPanel from "../components/BitstreamPanel";
import OverviewPanel from "../components/OverviewPanel";
import UsageLogPanel from "../components/UsageLogPanel";
import * as api from "../api/client";
import { AdminOverview, Group } from "../api/types";
import { useToast } from "../context/ToastContext";

type Tab = "overview" | "usage" | "bitstreams";

/**
 * The instructor panel: the same three views an admin gets, narrowed by
 * the server to the groups this person teaches. Admins can open it too -
 * they simply see everything, which is what makes it usable for checking
 * what an instructor would see.
 */
export default function InstructorPage() {
  const { showError } = useToast();
  const [tab, setTab] = useState<Tab>("overview");
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [days, setDays] = useState(365);

  useEffect(() => {
    api.getInstructorGroups().then(setGroups).catch(() => setGroups([]));
  }, []);

  useEffect(() => {
    if (tab !== "overview") return;
    let cancelled = false;
    api
      .getInstructorOverview(days)
      .then((data) => {
        if (!cancelled) setOverview(data);
      })
      .catch((err) => showError(err instanceof api.ApiError ? err.message : "Failed to load statistics"));
    return () => {
      cancelled = true;
    };
  }, [days, tab]);

  const tabs: { id: Tab; label: string }[] = [
    { id: "overview", label: "Overview" },
    { id: "usage", label: "Sessions" },
    { id: "bitstreams", label: "Submissions" },
  ];

  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <h1 className="text-xl font-semibold">Instructor panel</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        {groups.length
          ? `Showing activity for ${groups.map((group) => group.name).join(", ")}.`
          : "You are not assigned to any group yet, so there is nothing to show. An admin assigns instructors on the Groups page."}
      </p>

      <nav className="mb-6 mt-4 flex gap-1 border-b border-border">
        {tabs.map((entry) => (
          <button
            key={entry.id}
            type="button"
            onClick={() => setTab(entry.id)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium transition-colors ${
              tab === entry.id
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            {entry.label}
          </button>
        ))}
      </nav>

      {tab === "overview" &&
        (overview ? (
          <OverviewPanel overview={overview} scope="instructor" days={days} onDaysChange={setDays} />
        ) : (
          <p className="text-sm text-muted-foreground">Loading statistics...</p>
        ))}
      {tab === "usage" && <UsageLogPanel scope="instructor" />}
      {tab === "bitstreams" && <BitstreamPanel scope="instructor" />}
    </main>
  );
}
