import { useEffect, useRef, useState } from "react";
import { EditorContent, useEditor } from "@tiptap/react";
import type { Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Image from "@tiptap/extension-image";
import { Placeholder } from "@tiptap/extensions";
import { Markdown } from "tiptap-markdown";
import type { MarkdownStorage } from "tiptap-markdown";
import {
  Bold,
  Code,
  Heading2,
  Heading3,
  ImagePlus,
  Italic,
  Link as LinkIcon,
  List,
  ListOrdered,
  Loader2,
  Quote,
  Redo2,
  Strikethrough,
  Undo2,
} from "lucide-react";
import { cn } from "@/lib/utils";

// tiptap v3 types editor.storage as a closed interface, and tiptap-markdown
// ships no augmentation for it - without this, editor.storage.markdown does
// not typecheck even though the extension puts it there at runtime.
declare module "@tiptap/core" {
  interface Storage {
    markdown: MarkdownStorage;
  }
}

/** WYSIWYG editor whose value is plain markdown.
 *
 *  The announcement body is stored as markdown (see models.py::Announcement)
 *  and rendered by MarkdownView, so the editor has to hand markdown back out
 *  rather than HTML - tiptap-markdown does that serialization, which is why
 *  this is tiptap rather than a plain contenteditable.
 *
 *  Images are not embedded as base64: dropping or pasting one uploads it via
 *  `onUploadImage` and inserts an ![](url) pointing at the server copy. A
 *  base64 body would make every announcement row megabytes wide and would
 *  break the .md upload path, which has no way to carry binary data.
 */
export interface RichMarkdownEditorProps {
  value: string;
  onChange: (markdown: string) => void;
  /** Uploads one image and resolves to the URL to embed. */
  onUploadImage: (file: File) => Promise<string>;
  onUploadError?: (message: string) => void;
  /** Reported while an image upload is in flight, so the surrounding form
   *  can keep the user from saving a body that still points at nothing. */
  onUploadingChange?: (uploading: boolean) => void;
  placeholder?: string;
  className?: string;
}

const toolbarButtonClass =
  "inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-40";

function ToolbarButton({
  onClick,
  active,
  disabled,
  label,
  children,
}: {
  onClick: () => void;
  active?: boolean;
  disabled?: boolean;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      aria-pressed={active}
      disabled={disabled}
      onClick={onClick}
      className={cn(toolbarButtonClass, active && "bg-muted text-foreground")}
    >
      {children}
    </button>
  );
}

export default function RichMarkdownEditor({
  value,
  onChange,
  onUploadImage,
  onUploadError,
  onUploadingChange,
  placeholder = "Write your announcement...",
  className,
}: RichMarkdownEditorProps) {
  const [uploads, setUploads] = useState(0);
  const [dragActive, setDragActive] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Held in refs so changing a handler never forces the editor - and with
  // it the caret and undo history - to be rebuilt, and so the tiptap
  // callbacks below (created once, on the first render) never call a stale
  // version of a prop.
  const onChangeRef = useRef(onChange);
  const uploadRef = useRef(onUploadImage);
  const uploadErrorRef = useRef(onUploadError);
  const uploadingChangeRef = useRef(onUploadingChange);
  const editorRef = useRef<Editor | null>(null);
  onChangeRef.current = onChange;
  uploadRef.current = onUploadImage;
  uploadErrorRef.current = onUploadError;
  uploadingChangeRef.current = onUploadingChange;

  // The last markdown this editor emitted. The `value` prop is echoed back
  // by the parent on every keystroke; without this we would push it into
  // the document again and drop the caret to the end of the text.
  const lastEmitted = useRef(value);

  const editor = useEditor({
    extensions: [
      StarterKit.configure({
        // Announcements have their own <h1> from the title field, so the
        // body starts at h2 - same reason the toolbar offers h2/h3 only.
        heading: { levels: [2, 3] },
        link: { openOnClick: false, autolink: true },
      }),
      Image.configure({ inline: false, allowBase64: false }),
      Placeholder.configure({ placeholder }),
      Markdown.configure({ html: false, transformPastedText: true, breaks: true }),
    ],
    content: value,
    // The toolbar's active states come straight off the editor, so it has
    // to re-render as the selection moves. This is a single admin form,
    // not a document with thousands of nodes - the cost is irrelevant.
    shouldRerenderOnTransaction: true,
    editorProps: {
      attributes: {
        class: "markdown-body min-h-[320px] px-5 py-4 focus:outline-none",
      },
      handleDrop: (view, event, _slice, moved) => {
        const files = imageFilesFrom(event.dataTransfer?.files);
        if (moved || !files.length) return false;
        event.preventDefault();
        const pos = view.posAtCoords({ left: event.clientX, top: event.clientY })?.pos;
        void insertImages(files, pos);
        return true;
      },
      handlePaste: (_view, event) => {
        const files = imageFilesFrom(event.clipboardData?.files);
        if (!files.length) return false;
        event.preventDefault();
        void insertImages(files);
        return true;
      },
    },
    onUpdate: ({ editor: current }) => {
      const markdown = current.storage.markdown.getMarkdown();
      lastEmitted.current = markdown;
      onChangeRef.current(markdown);
    },
  });

  // Only for changes that did not come from typing here: the parent
  // clearing the form after a post, or loading an existing announcement.
  useEffect(() => {
    if (!editor || value === lastEmitted.current) return;
    lastEmitted.current = value;
    editor.commands.setContent(value);
  }, [editor, value]);

  editorRef.current = editor;

  // A hoisted declaration, because the tiptap drop/paste handlers above
  // reference it while it is still being defined. It only ever touches
  // refs and setState, so the copy those handlers captured stays correct.
  async function insertImages(files: File[], pos?: number) {
    if (!files.length) return;
    setUploads((n) => n + files.length);
    uploadingChangeRef.current?.(true);
    // Sequential rather than Promise.all: the images go in at ascending
    // positions, and awaiting each one keeps them in the order they were
    // dropped instead of whichever upload happened to finish first.
    let at = pos;
    for (const file of files) {
      try {
        const url = await uploadRef.current(file);
        const editorNow = editorRef.current;
        if (!editorNow) return;
        const node = { type: "image", attrs: { src: url, alt: file.name } };
        if (at === undefined) {
          editorNow.chain().focus().insertContent(node).run();
        } else {
          editorNow.chain().focus().insertContentAt(at, node).run();
          at += 1;
        }
      } catch (err) {
        uploadErrorRef.current?.(
          err instanceof Error ? err.message : "That image could not be uploaded",
        );
      } finally {
        setUploads((n) => {
          const left = n - 1;
          if (left === 0) uploadingChangeRef.current?.(false);
          return left;
        });
      }
    }
  }

  function promptForLink() {
    if (!editor) return;
    const existing = editor.getAttributes("link").href as string | undefined;
    const url = window.prompt("Link URL", existing ?? "https://");
    if (url === null) return;
    if (!url.trim()) {
      editor.chain().focus().unsetLink().run();
      return;
    }
    editor.chain().focus().extendMarkRange("link").setLink({ href: url.trim() }).run();
  }

  const disabled = !editor;

  return (
    <div
      className={cn(
        "overflow-hidden rounded-lg border border-input bg-card shadow-sm transition-colors",
        dragActive && "border-primary ring-2 ring-primary/30",
        className,
      )}
      // Tracked on the wrapper, not the editor: dragging across the text
      // fires dragleave on every child node it crosses, so the highlight
      // would flicker if it were bound to the ProseMirror element.
      onDragEnter={(e) => {
        if (imageFilesFrom(e.dataTransfer?.files).length || e.dataTransfer?.types.includes("Files"))
          setDragActive(true);
      }}
      onDragOver={(e) => {
        if (e.dataTransfer?.types.includes("Files")) e.preventDefault();
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragActive(false);
      }}
      onDrop={() => setDragActive(false)}
    >
      <div className="flex flex-wrap items-center gap-0.5 border-b border-border bg-muted/40 px-2 py-1.5">
        <ToolbarButton
          label="Bold"
          disabled={disabled}
          active={editor?.isActive("bold")}
          onClick={() => editor?.chain().focus().toggleBold().run()}
        >
          <Bold className="h-4 w-4" />
        </ToolbarButton>
        <ToolbarButton
          label="Italic"
          disabled={disabled}
          active={editor?.isActive("italic")}
          onClick={() => editor?.chain().focus().toggleItalic().run()}
        >
          <Italic className="h-4 w-4" />
        </ToolbarButton>
        <ToolbarButton
          label="Strikethrough"
          disabled={disabled}
          active={editor?.isActive("strike")}
          onClick={() => editor?.chain().focus().toggleStrike().run()}
        >
          <Strikethrough className="h-4 w-4" />
        </ToolbarButton>

        <span className="mx-1 h-5 w-px bg-border" />

        <ToolbarButton
          label="Heading"
          disabled={disabled}
          active={editor?.isActive("heading", { level: 2 })}
          onClick={() => editor?.chain().focus().toggleHeading({ level: 2 }).run()}
        >
          <Heading2 className="h-4 w-4" />
        </ToolbarButton>
        <ToolbarButton
          label="Subheading"
          disabled={disabled}
          active={editor?.isActive("heading", { level: 3 })}
          onClick={() => editor?.chain().focus().toggleHeading({ level: 3 }).run()}
        >
          <Heading3 className="h-4 w-4" />
        </ToolbarButton>
        <ToolbarButton
          label="Bullet list"
          disabled={disabled}
          active={editor?.isActive("bulletList")}
          onClick={() => editor?.chain().focus().toggleBulletList().run()}
        >
          <List className="h-4 w-4" />
        </ToolbarButton>
        <ToolbarButton
          label="Numbered list"
          disabled={disabled}
          active={editor?.isActive("orderedList")}
          onClick={() => editor?.chain().focus().toggleOrderedList().run()}
        >
          <ListOrdered className="h-4 w-4" />
        </ToolbarButton>
        <ToolbarButton
          label="Quote"
          disabled={disabled}
          active={editor?.isActive("blockquote")}
          onClick={() => editor?.chain().focus().toggleBlockquote().run()}
        >
          <Quote className="h-4 w-4" />
        </ToolbarButton>
        <ToolbarButton
          label="Code"
          disabled={disabled}
          active={editor?.isActive("code")}
          onClick={() => editor?.chain().focus().toggleCode().run()}
        >
          <Code className="h-4 w-4" />
        </ToolbarButton>

        <span className="mx-1 h-5 w-px bg-border" />

        <ToolbarButton
          label="Link"
          disabled={disabled}
          active={editor?.isActive("link")}
          onClick={promptForLink}
        >
          <LinkIcon className="h-4 w-4" />
        </ToolbarButton>
        <ToolbarButton
          label="Insert image"
          disabled={disabled}
          onClick={() => fileInputRef.current?.click()}
        >
          <ImagePlus className="h-4 w-4" />
        </ToolbarButton>

        <span className="mx-1 h-5 w-px bg-border" />

        <ToolbarButton
          label="Undo"
          disabled={disabled || !editor?.can().undo()}
          onClick={() => editor?.chain().focus().undo().run()}
        >
          <Undo2 className="h-4 w-4" />
        </ToolbarButton>
        <ToolbarButton
          label="Redo"
          disabled={disabled || !editor?.can().redo()}
          onClick={() => editor?.chain().focus().redo().run()}
        >
          <Redo2 className="h-4 w-4" />
        </ToolbarButton>

        {uploads > 0 && (
          <span className="ml-auto flex items-center gap-1.5 pr-1 text-xs text-muted-foreground">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            Uploading {uploads} image{uploads > 1 ? "s" : ""}...
          </span>
        )}
      </div>

      <div className="relative">
        <EditorContent editor={editor} />
        {dragActive && (
          <div className="pointer-events-none absolute inset-2 flex items-center justify-center rounded-md border-2 border-dashed border-primary bg-primary/5 text-sm font-medium text-primary">
            Drop images to add them here
          </div>
        )}
      </div>

      <input
        ref={fileInputRef}
        type="file"
        accept="image/png,image/jpeg,image/gif,image/webp"
        multiple
        className="hidden"
        onChange={(e) => {
          void insertImages(Array.from(e.target.files ?? []));
          e.target.value = "";
        }}
      />
    </div>
  );
}

/** Drops anything that is not an image - a dragged .md file or a text
 *  selection from another tab should fall through to tiptap's own
 *  handling instead of being posted to the image endpoint. */
function imageFilesFrom(list: FileList | null | undefined): File[] {
  return Array.from(list ?? []).filter((file) => file.type.startsWith("image/"));
}
