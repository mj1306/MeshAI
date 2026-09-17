import { uploadUrl, type Attachment } from "./api";

export interface PendingAttachment {
  key: string;
  name: string;
  size: number;
  kind: Attachment["kind"] | null;
  preview: string | null;
  uploaded: Attachment | null;
  error: string | null;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function extension(name: string): string {
  const i = name.lastIndexOf(".");
  return i > 0 ? name.slice(i + 1).toUpperCase() : "FILE";
}

export function AttachmentChip({
  name,
  size,
  kind,
  src,
  state,
  error,
  onRemove,
}: {
  name: string;
  size: number;
  kind: Attachment["kind"] | null;
  src: string | null;
  state?: "uploading" | "ready" | "error";
  error?: string | null;
  onRemove?: () => void;
}) {
  const isImage = kind === "image" && src;
  return (
    <div
      className={`console-attachment${isImage ? " console-attachment--image" : ""}`}
      data-state={state ?? "ready"}
      title={error ?? `${name} · ${formatSize(size)}`}
    >
      {isImage ? (
        <img className="console-attachment-thumb" src={src} alt={name} />
      ) : (
        <span className="console-attachment-ext">{extension(name)}</span>
      )}
      {!isImage && (
        <span className="console-attachment-meta">
          <span className="console-attachment-name">{name}</span>
          <span className="console-attachment-size">{error ?? formatSize(size)}</span>
        </span>
      )}
      {isImage && error && <span className="console-attachment-error">{error}</span>}
      {onRemove && (
        <button
          type="button"
          className="console-attachment-remove"
          aria-label={`Remove ${name}`}
          onClick={onRemove}
        >
          <svg viewBox="0 0 12 12" aria-hidden="true">
            <path d="M3 3l6 6M9 3l-6 6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        </button>
      )}
    </div>
  );
}

export function StoredAttachments({ items }: { items: Attachment[] }) {
  if (!items.length) return null;
  return (
    <div className="console-attachments">
      {items.map((a) => (
        <AttachmentChip
          key={a.id}
          name={a.name}
          size={a.size}
          kind={a.kind}
          src={a.kind === "image" ? uploadUrl(a.id) : null}
        />
      ))}
    </div>
  );
}
