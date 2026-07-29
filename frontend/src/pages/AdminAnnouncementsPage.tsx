import { FormEvent, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import AdminNav from "../components/AdminNav";
import * as api from "../api/client";
import { Announcement } from "../api/types";
import { useToast } from "../context/ToastContext";

const textareaClass =
  "flex w-full rounded-md border border-input bg-card px-3 py-2 text-sm shadow-sm transition-colors placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

export default function AdminAnnouncementsPage() {
  const { showError, showSuccess } = useToast();

  const [announcements, setAnnouncements] = useState<Announcement[]>([]);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");

  async function refresh() {
    try {
      setAnnouncements(await api.getAllAnnouncements());
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load announcements");
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function run(action: () => Promise<unknown>, success: string) {
    try {
      await action();
      showSuccess(success);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "That did not work");
    }
  }

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    if (!title.trim() || !body.trim()) return;
    const t = title.trim();
    const b = body.trim();
    setTitle("");
    setBody("");
    await run(() => api.createAnnouncement({ title: t, body: b, is_active: true }), "Announcement posted");
  }

  async function handleDelete(a: Announcement) {
    if (!confirm(`Delete "${a.title}"? This cannot be undone.`)) return;
    await run(() => api.deleteAnnouncement(a.id), "Announcement deleted");
  }

  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <AdminNav />

      <div className="mb-6">
        <h1 className="text-2xl font-semibold">Announcements</h1>
        <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
          Shown as a tile on the landing page to every logged-in user, most recent first. Turn one
          off instead of deleting it if you expect to post the same notice again later.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <div className="rounded-lg border border-border bg-card p-4">
          {announcements.length ? (
            <ul className="flex flex-col gap-3">
              {announcements.map((a) => (
                <li key={a.id} className="rounded-md border border-border p-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-[220px] flex-1">
                      <p className="text-sm font-medium">{a.title}</p>
                      <p className="mt-1 whitespace-pre-line text-xs text-muted-foreground">{a.body}</p>
                    </div>
                    <div className="flex shrink-0 items-center gap-3">
                      <label className="flex items-center gap-1 text-xs text-muted-foreground">
                        <input
                          type="checkbox"
                          checked={a.is_active}
                          onChange={(e) =>
                            run(
                              () => api.updateAnnouncement(a.id, { is_active: e.target.checked }),
                              e.target.checked ? "Announcement shown" : "Announcement hidden",
                            )
                          }
                        />
                        Active
                      </label>
                      <Button variant="ghost" size="sm" onClick={() => handleDelete(a)}>
                        Delete
                      </Button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="py-8 text-center text-sm text-muted-foreground">No announcements yet.</p>
          )}
        </div>

        <form onSubmit={handleCreate} className="rounded-lg border border-border bg-card p-4">
          <h2 className="mb-3 text-sm font-semibold">New announcement</h2>
          <label className="mb-3 block text-sm">
            <span className="mb-1 block text-muted-foreground">Title</span>
            <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Scheduled maintenance" />
          </label>
          <label className="mb-4 block text-sm">
            <span className="mb-1 block text-muted-foreground">Message</span>
            <textarea
              className={textareaClass}
              rows={4}
              value={body}
              onChange={(e) => setBody(e.target.value)}
              placeholder="The Cyclone V Lab will be offline for maintenance on..."
            />
          </label>
          <Button type="submit" disabled={!title.trim() || !body.trim()}>
            Post announcement
          </Button>
        </form>
      </div>
    </main>
  );
}
