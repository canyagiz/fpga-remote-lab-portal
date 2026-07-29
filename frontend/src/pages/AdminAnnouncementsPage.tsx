import { DragEvent, FormEvent, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { ImagePlus, Megaphone, Pencil, Trash2, Upload, X } from "lucide-react";
import AdminNav from "../components/AdminNav";
import RichMarkdownEditor from "../components/RichMarkdownEditor";
import * as api from "../api/client";
import { Announcement } from "../api/types";
import { useToast } from "../context/ToastContext";

/** A leading "# Heading" line is the title, the rest is the body - the same
 *  split routers/announcements.py::_split_md_title does for uploaded files.
 *  Done here as well so importing a .md lands in the editor, where it can be
 *  reviewed and changed, instead of going straight to the database. */
function splitMarkdownTitle(text: string): { title: string; body: string } {
  const lines = text.replace(/^\s+/, "").split("\n");
  if (lines[0]?.startsWith("# ")) {
    return { title: lines[0].slice(2).trim(), body: lines.slice(1).join("\n").trim() };
  }
  return { title: "", body: text.trim() };
}

export default function AdminAnnouncementsPage() {
  const { showError, showSuccess } = useToast();

  const [announcements, setAnnouncements] = useState<Announcement[]>([]);
  const [editing, setEditing] = useState<Announcement | null>(null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [cover, setCover] = useState<File | null>(null);
  const [coverPreview, setCoverPreview] = useState<string | null>(null);
  const [coverDragging, setCoverDragging] = useState(false);
  const [uploadingInline, setUploadingInline] = useState(false);
  const [saving, setSaving] = useState(false);

  const coverInputRef = useRef<HTMLInputElement>(null);
  const mdInputRef = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLFormElement>(null);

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

  // The preview of a not-yet-uploaded cover is a blob URL, which stays
  // allocated until it is revoked explicitly.
  useEffect(() => {
    if (!cover) return;
    const url = URL.createObjectURL(cover);
    setCoverPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [cover]);

  async function run(action: () => Promise<unknown>, success: string) {
    try {
      await action();
      showSuccess(success);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "That did not work");
    }
  }

  function resetComposer() {
    setEditing(null);
    setTitle("");
    setBody("");
    setCover(null);
    setCoverPreview(null);
    if (coverInputRef.current) coverInputRef.current.value = "";
  }

  function startEditing(a: Announcement) {
    setEditing(a);
    setTitle(a.title);
    setBody(a.body);
    setCover(null);
    // Cache-busted: replacing a cover reuses the same URL, so without this
    // the browser would keep showing the previous image.
    setCoverPreview(a.has_image ? `${api.announcementImageUrl(a.id)}?v=${Date.now()}` : null);
    composerRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function handleMdImport(file: File | undefined) {
    if (!file) return;
    const { title: parsedTitle, body: parsedBody } = splitMarkdownTitle(await file.text());
    if (parsedTitle) setTitle(parsedTitle);
    setBody(parsedBody);
    showSuccess(`Loaded ${file.name} into the editor`);
  }

  function acceptCover(file: File | undefined) {
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      showError("The cover has to be an image");
      return;
    }
    setCover(file);
  }

  function handleCoverDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setCoverDragging(false);
    acceptCover(event.dataTransfer.files?.[0]);
  }

  /** Used by the editor for images dropped into the body. These are stored
   *  independently of any announcement so they can be uploaded while the post
   *  is still a draft - see routers/announcements.py::upload_announcement_media. */
  async function uploadInlineImage(file: File): Promise<string> {
    const media = await api.uploadAnnouncementMedia(file);
    return media.url;
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!title.trim() || !body.trim()) return;
    setSaving(true);
    try {
      if (editing) {
        await api.updateAnnouncement(editing.id, { title: title.trim(), body: body.trim() });
        if (cover) await api.uploadAnnouncementImage(editing.id, cover);
        showSuccess("Announcement updated");
      } else {
        await api.createAnnouncement({
          title: title.trim(),
          body: body.trim(),
          image: cover ?? undefined,
          is_active: true,
        });
        showSuccess("Announcement posted");
      }
      resetComposer();
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "That did not work");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(a: Announcement) {
    if (!confirm(`Delete "${a.title}"? This cannot be undone.`)) return;
    if (editing?.id === a.id) resetComposer();
    await run(() => api.deleteAnnouncement(a.id), "Announcement deleted");
  }

  const canSave = Boolean(title.trim() && body.trim()) && !saving && !uploadingInline;

  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <AdminNav />

      <div className="mb-6">
        <h1 className="text-2xl font-semibold">Announcements</h1>
        <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
          Shown as tiles on the landing page to every logged-in user, most recent first. Write the
          post below the way it will read - drag images straight into the text to upload them. Turn
          one off instead of deleting it if you expect to post the same notice again later.
        </p>
      </div>

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
        <form ref={composerRef} onSubmit={handleSubmit} className="min-w-0">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <h2 className="mr-auto text-sm font-semibold">
              {editing ? `Editing "${editing.title}"` : "New announcement"}
            </h2>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => mdInputRef.current?.click()}
            >
              <Upload className="mr-1.5 h-4 w-4" />
              Import .md
            </Button>
            <input
              ref={mdInputRef}
              type="file"
              accept=".md,.markdown,text/markdown"
              className="hidden"
              onChange={(e) => {
                void handleMdImport(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
            {editing && (
              <Button type="button" size="sm" variant="ghost" onClick={resetComposer}>
                Cancel
              </Button>
            )}
          </div>

          {/* Cover image - the picture on the landing-page tile, separate
              from anything placed inside the body text. Square, same as
              HomePage's `aspect-square` tile below, so what is previewed
              here is the crop that actually ships - a wide preview box
              would hide how much of a tall or wide photo the square tile
              cuts off. Capped at 14rem instead of stretching full width so
              it reads as "this is the tile", not as a banner. */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setCoverDragging(true);
            }}
            onDragLeave={() => setCoverDragging(false)}
            onDrop={handleCoverDrop}
            onClick={() => coverInputRef.current?.click()}
            className={`relative mb-3 flex aspect-square w-56 max-w-full cursor-pointer items-center justify-center overflow-hidden rounded-lg border-2 border-dashed transition-colors ${
              coverDragging ? "border-primary bg-primary/5" : "border-border bg-muted/30"
            }`}
          >
            {coverPreview ? (
              <>
                <img src={coverPreview} alt="" className="h-full w-full object-cover" />
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setCover(null);
                    setCoverPreview(null);
                    if (coverInputRef.current) coverInputRef.current.value = "";
                  }}
                  className="absolute right-2 top-2 rounded-full bg-background/90 p-1.5 text-muted-foreground shadow-sm hover:text-foreground"
                  aria-label="Remove cover image"
                >
                  <X className="h-4 w-4" />
                </button>
              </>
            ) : (
              <div className="flex flex-col items-center gap-1 px-3 text-center text-sm text-muted-foreground">
                <ImagePlus className="h-6 w-6" />
                <span>Drop a cover image, or click to choose one</span>
                <span className="text-xs">Optional - PNG, JPG, GIF or WebP, up to 8 MB</span>
              </div>
            )}
            <input
              ref={coverInputRef}
              type="file"
              accept="image/png,image/jpeg,image/gif,image/webp"
              className="hidden"
              onChange={(e) => acceptCover(e.target.files?.[0] ?? undefined)}
            />
          </div>

          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Title"
            maxLength={150}
            className="mb-2 w-full border-0 bg-transparent px-1 text-3xl font-bold tracking-tight placeholder:text-muted-foreground/50 focus:outline-none"
          />

          <RichMarkdownEditor
            value={body}
            onChange={setBody}
            onUploadImage={uploadInlineImage}
            onUploadError={showError}
            onUploadingChange={setUploadingInline}
            placeholder="Tell everyone what is happening. Drag an image in anywhere."
          />

          <div className="mt-3 flex items-center gap-3">
            <Button type="submit" disabled={!canSave}>
              {saving ? (editing ? "Saving..." : "Posting...") : editing ? "Save changes" : "Post announcement"}
            </Button>
            {uploadingInline && (
              <span className="text-xs text-muted-foreground">Waiting for images to finish...</span>
            )}
          </div>
        </form>

        <aside className="rounded-lg border border-border bg-card p-4">
          <h2 className="mb-3 text-sm font-semibold">Posted</h2>
          {announcements.length ? (
            <ul className="flex flex-col gap-2">
              {announcements.map((a) => (
                <li
                  key={a.id}
                  className={`rounded-md border p-3 transition-colors ${
                    editing?.id === a.id ? "border-primary bg-primary/5" : "border-border"
                  }`}
                >
                  <div className="flex gap-3">
                    <div className="flex h-12 w-12 shrink-0 items-center justify-center overflow-hidden rounded-md bg-muted">
                      {a.has_image ? (
                        <img
                          src={api.announcementImageUrl(a.id)}
                          alt=""
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <Megaphone className="h-5 w-5 text-muted-foreground/50" />
                      )}
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium">{a.title}</p>
                      <p className="mt-0.5 text-xs text-muted-foreground">
                        {new Date(a.created_at).toLocaleDateString()}
                      </p>
                    </div>
                  </div>
                  <div className="mt-2 flex items-center justify-between">
                    <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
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
                    <div className="flex items-center gap-1">
                      <Button variant="ghost" size="sm" onClick={() => startEditing(a)}>
                        <Pencil className="mr-1 h-3.5 w-3.5" />
                        Edit
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label={`Delete ${a.title}`}
                        onClick={() => handleDelete(a)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="py-8 text-center text-sm text-muted-foreground">
              Nothing posted yet - the first one you write shows up here.
            </p>
          )}
        </aside>
      </div>
    </main>
  );
}
