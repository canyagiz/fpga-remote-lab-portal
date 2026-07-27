import { useEffect, useState } from "react";
import AdminNav from "../components/AdminNav";
import OverviewPanel from "../components/OverviewPanel";
import * as api from "../api/client";
import { AdminOverview } from "../api/types";
import { useToast } from "../context/ToastContext";

export default function AdminDashboardPage() {
  const { showError } = useToast();
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [days, setDays] = useState(365);

  useEffect(() => {
    let cancelled = false;
    api
      .getAdminOverview(days)
      .then((data) => {
        // A slow request for the old range must not overwrite a newer one
        // that already came back - without this, clicking through the
        // range buttons quickly can leave the wrong period on screen.
        if (!cancelled) setOverview(data);
      })
      .catch((err) => showError(err instanceof api.ApiError ? err.message : "Failed to load statistics"));
    return () => {
      cancelled = true;
    };
  }, [days]);

  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <AdminNav />
      {overview ? (
        <OverviewPanel overview={overview} scope="admin" days={days} onDaysChange={setDays} />
      ) : (
        <p className="text-sm text-muted-foreground">Loading statistics...</p>
      )}
    </main>
  );
}
