import AdminNav from "../components/AdminNav";
import UsageLogPanel from "../components/UsageLogPanel";

export default function AdminUsagePage() {
  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <AdminNav />
      <h2 className="mb-1 text-lg font-semibold">Usage log</h2>
      <p className="mb-4 text-sm text-muted-foreground">
        Every reservation ever made, whether or not it turned into a session. Open a row to see where it
        was used from and what was uploaded during it.
      </p>
      <UsageLogPanel scope="admin" />
    </main>
  );
}
