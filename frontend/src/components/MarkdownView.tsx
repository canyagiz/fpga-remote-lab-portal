import DOMPurify from "dompurify";
import { marked } from "marked";
import { useMemo } from "react";

/** Renders trusted-ish markdown (admin-authored announcement bodies) as
 *  sanitized HTML. Sanitizing even though only admins can write this text -
 *  a compromised or careless admin account shouldn't turn into stored XSS
 *  against every logged-in user who opens the announcement. */
export default function MarkdownView({ text, className }: { text: string; className?: string }) {
  const html = useMemo(() => DOMPurify.sanitize(marked.parse(text, { async: false }) as string), [text]);
  return <div className={className} dangerouslySetInnerHTML={{ __html: html }} />;
}
