import { FormEvent, useEffect, useRef, useState } from "react";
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
  const [mode, setMode] = useState<"write" | "upload">("write");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [mdFile, setMdFile] = useState<File | null>(null);
  const [image, setImage] = useState<File | null>(null);
  const [saving, setSaving] = useState(false);
  const imageInputRef = useRef<HTMLInputElement>(null);
  // Which existing announcement's hidden "replace image" file input is
  // being clicked - lets one hidden <input> per row stay keyed to the
  // right announcement without a ref array.
  const replaceImageInputs = useRef<Record<number, HTMLInputElement | null>>({});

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
    if (mode === "write" && (!title.trim() || !body.trim())) return;
    if (mode === "upload" && !mdFile) return;
    setSaving(true);
    try {
      await api.createAnnouncement({
        title: title.trim() || undefined,
        body: mode === "write" ? body.trim() : undefined,
        mdFile: mode === "upload" ? mdFile ?? undefined : undefined,
        image: image ?? undefined,
        is_active: true,
      });
      showSuccess("Announcement posted");
      setTitle("");
      setBody("");
      setMdFile(null);
      setImage(null);
      if (imageInputRef.current) imageInputRef.current.value = "";
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "That did not work");
    } finally {
      setSaving(false);
    }
  }

  async function handleReplaceImage(a: Announcement, file: File | undefined) {
    if (!file) return;
    await run(() => api.uploadAnnouncementImage(a.id, file), "Image updated");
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
          Shown as tiles on the landing page to every logged-in user, most recent first. The body
          is markdown, so links and inline images work with standard <code>![alt](url)</code>{" "}
          syntax. Turn one off instead of deleting it if you expect to post the same notice again
          later.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_380px]">
        <div className="rounded-lg border border-border bg-card p-4">
          {announcements.length ? (
            <ul className="flex flex-col gap-3">
              {announcements.map((a) => (
                <li key={a.id} className="flex gap-3 rounded-md border border-border p-3">
                  <div className="h-16 w-16 shrink-0 overflow-hidden rounded-md bg-muted">
                    {a.has_image && (
                      <img
                        src={api.announcementImageUrl(a.id)}
                        alt=""
                        className="h-full w-full object-cover"
                      />
                    )}
                  </div>
                  <div className="min-w-[220px] flex-1">
                    <p className="text-sm font-medium">{a.title}</p>
                    <p className="mt-1 line-clamp-2 whitespace-pre-line text-xs text-muted-foreground">
                      {a.body}
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-2">
                    <div className="flex items-center gap-3">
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
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => replaceImageInputs.current[a.id]?.click()}
                    >
                      {a.has_image ? "Replace image" : "Add image"}
                    </Button>
                    <input
                      ref={(el) => {
                        replaceImageInputs.current[a.id] = el;
                      }}
                      type="file"
                      accept="image/png,image/jpeg,image/gif,image/webp"
                      className="hidden"
                      onChange={(e) => handleReplaceImage(a, e.target.files?.[0])}
                    />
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

          <div className="mb-4 flex gap-2">
            <Button
              type="button"
              size="sm"
              variant={mode === "write" ? "default" : "secondary"}
              onClick={() => setMode("write")}
            >
              Write
            </Button>
            <Button
              type="button"
              size="sm"
              variant={mode === "upload" ? "default" : "secondary"}
              onClick={() => setMode("upload")}
            >
              Upload .md
            </Button>
          </div>

          <label className="mb-3 block text-sm">
            <span className="mb-1 block text-muted-foreground">
              Title{mode === "upload" && " (optional - taken from the file's # heading otherwise)"}
            </span>
            <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Scheduled maintenance" />
          </label>

          {mode === "write" ? (
            <label className="mb-4 block text-sm">
              <span className="mb-1 block text-muted-foreground">Message (markdown)</span>
              <textarea
                className={textareaClass}
                rows={5}
                value={body}
                onChange={(e) => setBody(e.target.value)}
                placeholder="The Cyclone V Lab will be offline for maintenance on..."
              />
            </label>
          ) : (
            <label className="mb-4 block text-sm">
              <span className="mb-1 block text-muted-foreground">.md file</span>
              <input
                type="file"
                accept=".md,text/markdown"
                onChange={(e) => setMdFile(e.target.files?.[0] ?? null)}
                className="block w-full text-sm"
              />
            </label>
          )}

          <label className="mb-4 block text-sm">
            <span className="mb-1 block text-muted-foreground">Cover image (optional)</span>
            <input
              ref={imageInputRef}
              type="file"
              accept="image/png,image/jpeg,image/gif,image/webp"
              onChange={(e) => setImage(e.target.files?.[0] ?? null)}
              className="block w-full text-sm"
            />
          </label>

          <Button
            type="submit"
            disabled={saving || (mode === "write" ? !title.trim() || !body.trim() : !mdFile)}
          >
            {saving ? "Posting…" : "Post announcement"}
          </Button>
        </form>
      </div>
    </main>
  );
}
