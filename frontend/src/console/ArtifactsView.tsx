import { useEffect, useMemo, useState } from "react";
import type { ChangeEvent } from "react";
import { ConfirmButton } from "./ConfirmButton";
import {
  artifactDownloadUrl,
  deleteArtifact,
  artifactPdfUrl,
  createArtifact,
  editArtifact,
  getArtifact,
  getReview,
  setArtifactStatus,
  type ArtifactFull,
  type ArtifactMeta,
} from "./api";

const STATUS_LABEL: Record<ArtifactMeta["status"], string> = {
  proposed: "To approve",
  approved: "Approved",
  discarded: "Discarded",
};

type DiffLine = { kind: "same" | "add" | "del"; text: string };

function diffLines(a: string, b: string): DiffLine[] {
  const x = a.split("\n");
  const y = b.split("\n");
  const n = x.length, m = y.length;
  const table: number[][] = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      table[i][j] = x[i] === y[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
    }
  }
  const out: DiffLine[] = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (x[i] === y[j]) { out.push({ kind: "same", text: x[i] }); i++; j++; }
    else if (table[i + 1][j] >= table[i][j + 1]) { out.push({ kind: "del", text: x[i] }); i++; }
    else { out.push({ kind: "add", text: y[j] }); j++; }
  }
  while (i < n) out.push({ kind: "del", text: x[i++] });
  while (j < m) out.push({ kind: "add", text: y[j++] });
  return out;
}

export function ArtifactsView({ reviewVersion }: { reviewVersion: number }) {
  const [items, setItems] = useState<ArtifactMeta[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      const data = await getReview();
      setItems(data.artifacts);
      setError(null);
    } catch {
      setItems([]);
      setError("Couldn't reach Mesh.");
    }
  }
  useEffect(() => {
    void load();
  }, [reviewVersion]);

  const list = items ?? [];
  const pending = list.filter((a) => a.status === "proposed");
  const rest = list.filter((a) => a.status !== "proposed");
  const selected = list.find((a) => a.id === selectedId) ?? pending[0] ?? list[0] ?? null;

  return (
    <main className="console-main console-main--page">
      <div className="console-page console-page--wide">
        <header className="console-page-head">
          <span className="console-page-eyebrow">Mesh</span>
          <h1 className="console-page-title">Artifacts</h1>
          <p className="console-page-summary">
            {items === null
              ? "Loading…"
              : error ?? (pending.length ? `${pending.length} to approve` : list.length ? `${list.length} saved` : "Documents Mesh writes, and ones you give it to work from.")}
          </p>
        </header>

        <div className="console-review">
          <aside className="console-review-list">
            <button type="button" className="console-button console-review-add" onClick={() => setAdding(true)}>
              Add artifact
            </button>
            {pending.map((a) => <ArtifactRow key={a.id} a={a} active={a.id === selected?.id && !adding} onClick={() => { setAdding(false); setSelectedId(a.id); }} />)}
            {rest.length > 0 && pending.length > 0 && <div className="console-review-list-label">Saved</div>}
            {rest.map((a) => <ArtifactRow key={a.id} a={a} active={a.id === selected?.id && !adding} onClick={() => { setAdding(false); setSelectedId(a.id); }} />)}
          </aside>

          {adding ? (
            <AddMaster onDone={async (id) => { setAdding(false); await load(); setSelectedId(id); }} onCancel={() => setAdding(false)} />
          ) : selected ? (
            <ArtifactEditor key={selected.id} meta={selected} onChanged={load} />
          ) : (
            <div className="console-review-empty" />
          )}
        </div>
      </div>
    </main>
  );
}

function ArtifactRow({ a, active, onClick }: { a: ArtifactMeta; active: boolean; onClick: () => void }) {
  return (
    <button type="button" className="console-review-row" data-active={active} data-status={a.status} onClick={onClick}>
      <span className="console-review-row-top">
        <span className="console-review-row-to">{a.title}</span>
        <span className="console-review-row-when">{a.kind}</span>
      </span>
      <span className="console-review-row-subject">{a.filename}</span>
      <span className="console-review-row-meta">{a.status === "proposed" ? a.note || "Waiting for approval" : STATUS_LABEL[a.status]}</span>
    </button>
  );
}

function ArtifactEditor({ meta, onChanged }: { meta: ArtifactMeta; onChanged: () => Promise<void> }) {
  const [full, setFull] = useState<ArtifactFull | null>(null);
  const [content, setContent] = useState("");
  const [showDiff, setShowDiff] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    getArtifact(meta.id).then((a) => { setFull(a); setContent(a.content); }).catch(() => setMessage("Couldn't load."));
  }, [meta.id, meta.updated_at]);

  const diff = useMemo(() => (full?.parent ? diffLines(full.parent.content, content) : null), [full, content]);
  const changed = diff ? diff.filter((l) => l.kind !== "same").length : 0;
  const dirty = full !== null && content !== full.content;

  async function run(kind: string, fn: () => Promise<unknown>) {
    setBusy(kind); setMessage(null);
    try { await fn(); await onChanged(); } catch (e) { setMessage(e instanceof Error ? e.message : "Something went wrong."); } finally { setBusy(null); }
  }

  if (!full) return <div className="console-review-empty" />;
  return (
    <section className="console-review-editor">
      <div className="console-review-editor-head">
        <span className="console-review-status" data-status={full.status}>
          {STATUS_LABEL[full.status]} · {full.kind}
          {full.parent && ` · from ${full.parent.title}`}
        </span>
        <span className="console-artifact-links">
          {full.is_tex && (
            <a className="console-link" href={artifactPdfUrl(full.id)} target="_blank" rel="noreferrer">
              {full.pdf_ready ? "PDF" : "PDF (compiles on open)"}
            </a>
          )}
          <a className="console-link" href={artifactDownloadUrl(full.id)} download={full.filename}>Source</a>
        </span>
      </div>
      {full.note && <p className="console-review-note">{full.note}</p>}

      {full.parent && (
        <div className="console-artifact-tabs">
          <button type="button" className="console-review-chip" data-on={showDiff} onClick={() => setShowDiff(true)}>
            Changes{changed ? ` · ${changed} lines` : ""}
          </button>
          <button type="button" className="console-review-chip" data-on={!showDiff} onClick={() => setShowDiff(false)}>
            Edit
          </button>
        </div>
      )}

      {full.parent && showDiff && diff ? (
        <pre className="console-artifact-diff">
          {diff.map((l, i) => (
            <span key={i} className="console-artifact-diff-line" data-kind={l.kind}>
              {l.kind === "add" ? "+ " : l.kind === "del" ? "- " : "  "}{l.text}{"\n"}
            </span>
          ))}
        </pre>
      ) : (
        <textarea
          className="console-field-input console-field-textarea console-artifact-source"
          value={content}
          onChange={(e) => setContent(e.target.value)}
          disabled={full.status === "discarded"}
          spellCheck={false}
        />
      )}

      {message && <p className="console-review-result console-review-result--error">{message}</p>}

      <div className="console-review-actions">
        {full.status === "proposed" && (
          <button type="button" className="console-button console-button--primary" disabled={busy !== null}
            onClick={() => void run("approve", async () => { if (dirty) await editArtifact(full.id, { content }); await setArtifactStatus(full.id, "approve"); })}>
            {busy === "approve" ? "Approving…" : "Approve"}
          </button>
        )}
        {dirty && full.status !== "discarded" && (
          <button type="button" className="console-button" disabled={busy !== null} onClick={() => void run("save", () => editArtifact(full.id, { content }))}>
            Save edits
          </button>
        )}
        <span className="console-review-actions-spacer" />
        {full.status !== "discarded" && (
          <button type="button" className="console-button console-button--quiet" disabled={busy !== null} onClick={() => void run("discard", () => setArtifactStatus(full.id, "discard"))}>
            Discard
          </button>
        )}
        <ConfirmButton label="Delete" disabled={busy !== null} onConfirm={() => void run("delete", () => deleteArtifact(full.id))} />
      </div>
    </section>
  );
}

function AddMaster({ onDone, onCancel }: { onDone: (id: string) => Promise<void>; onCancel: () => void }) {
  const [kind, setKind] = useState<"document" | "note">("document");
  const [title, setTitle] = useState("");
  const [filename, setFilename] = useState("");
  const [content, setContent] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  function onFile(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    setFilename(f.name);
    if (!title) setTitle(f.name.replace(/\.[^.]+$/, ""));
    void f.text().then(setContent);
  }

  const suggestedFilename = kind === "document" ? "document.tex" : "notes.md";

  return (
    <section className="console-review-editor">
      <div className="console-review-editor-head">
        <span className="console-review-status">New artifact</span>
      </div>
      <p className="console-review-note">
        {kind === "document"
          ? "Something Mesh can read and work from. LaTeX compiles to PDF. Paste the source or pick the file."
          : "A note Mesh can read and extend: examples, lists, anything you want it to know."}
      </p>
      <div className="console-field">
        <span className="console-field-label">Kind</span>
        <div className="console-artifact-tabs">
          <button type="button" className="console-review-chip" data-on={kind === "document"} onClick={() => setKind("document")}>Document</button>
          <button type="button" className="console-review-chip" data-on={kind === "note"} onClick={() => setKind("note")}>Note</button>
        </div>
      </div>
      <label className="console-field">
        <span className="console-field-label">Title</span>
        <input className="console-field-input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder={kind === "document" ? "Master resume" : "Writing style examples"} />
      </label>
      <label className="console-field">
        <span className="console-field-label">File name</span>
        <input className="console-field-input" value={filename} onChange={(e) => setFilename(e.target.value)} placeholder={suggestedFilename} spellCheck={false} />
      </label>
      <label className="console-field console-field--grow">
        <span className="console-field-label">Source</span>
        <textarea className="console-field-input console-field-textarea console-artifact-source" value={content} onChange={(e) => setContent(e.target.value)} spellCheck={false} />
      </label>
      {message && <p className="console-review-result console-review-result--error">{message}</p>}
      <div className="console-review-actions">
        <button type="button" className="console-button console-button--primary" disabled={busy || !content.trim() || !title.trim()}
          onClick={() => {
            setBusy(true); setMessage(null);
            createArtifact({ kind, title: title.trim(), filename: filename.trim() || suggestedFilename, content })
              .then((a) => onDone(a.id))
              .catch((e) => setMessage(e instanceof Error ? e.message : "Something went wrong."))
              .finally(() => setBusy(false));
          }}>
          {busy ? "Saving…" : "Save"}
        </button>
        <label className="console-button">
          Pick a file
          <input type="file" accept=".tex,.md,.txt" onChange={onFile} hidden />
        </label>
        <span className="console-review-actions-spacer" />
        <button type="button" className="console-button console-button--quiet" onClick={onCancel}>Cancel</button>
      </div>
    </section>
  );
}
