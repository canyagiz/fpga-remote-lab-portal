import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import MarkdownView from "../components/MarkdownView";
import * as api from "../api/client";
import { Announcement } from "../api/types";

export default function AnnouncementDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [announcement, setAnnouncement] = useState<Announcement | null>(null);
  const [notFound, setNotFound] = useState(false);

  useEffect(() => {
    if (!id) return;
    api
      .getAnnouncement(Number(id))
      .then(setAnnouncement)
      .catch(() => setNotFound(true));
  }, [id]);

  if (notFound) {
    return (
      <main className="mx-auto max-w-3xl px-6 py-16 text-center">
        <p className="text-muted-foreground">That announcement doesn't exist, or was removed.</p>
        <Link to="/" className="mt-4 inline-block text-sm text-primary underline">
          Back to home
        </Link>
      </main>
    );
  }

  if (!announcement) return null;

  return (
    <main className="mx-auto max-w-3xl px-6 py-8">
      <Link to="/" className="text-sm text-muted-foreground hover:text-foreground">
        &larr; Back
      </Link>

      {announcement.has_image && (
        <img
          src={api.announcementImageUrl(announcement.id)}
          alt=""
          className="mt-4 max-h-96 w-full rounded-lg border border-border object-cover"
        />
      )}

      <h1 className="mt-6 text-2xl font-bold tracking-tight">{announcement.title}</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        {new Date(announcement.created_at).toLocaleDateString(undefined, {
          year: "numeric",
          month: "long",
          day: "numeric",
        })}
      </p>

      <MarkdownView text={announcement.body} className="markdown-body mt-6" />
    </main>
  );
}
