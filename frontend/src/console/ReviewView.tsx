import { useEffect, useMemo, useState } from "react";
import { ConfirmButton } from "./ConfirmButton";
import {
  approveProposal,
  deleteProposal,
  discardProposal,
  editProposal,
  getReview,
  reviseProposal,
  type ArtifactMeta,
  type Proposal,
} from "./api";

const STATUS_LABEL: Record<Proposal["status"], string> = {
  proposed: "To review",
  approved: "Drafted",
  discarded: "Discarded",
  superseded: "Replaced",
};

function when(iso: string): string {
  const d = new Date(iso);
  const today = new Date();
  const sameDay = d.toDateString() === today.toDateString();
  return sameDay
    ? d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function ReviewView({
  reviewVersion,
  onOpenSession,
}: {
  reviewVersion: number;
  onOpenSession: (id: string) => void;
}) {
  const [proposals, setProposals] = useState<Proposal[] | null>(null);
  const [artifacts, setArtifacts] = useState<ArtifactMeta[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      const data = await getReview();
      setProposals(data.proposals);
      setArtifacts(data.artifacts);
      setError(null);
    } catch {
      setProposals([]);
      setError("Couldn't reach Mesh.");
    }
  }

  useEffect(() => {
    void load();
  }, [reviewVersion]);

  const open = useMemo(() => (proposals ?? []).filter((p) => p.status === "proposed"), [proposals]);
  const done = useMemo(() => (proposals ?? []).filter((p) => p.status !== "proposed"), [proposals]);
  const selected = (proposals ?? []).find((p) => p.id === selectedId) ?? open[0] ?? null;

  return (
    <main className="console-main console-main--page">
      <div className="console-page console-page--wide">
        <header className="console-page-head">
          <span className="console-page-eyebrow">Mesh</span>
          <h1 className="console-page-title">Review</h1>
          <p className="console-page-summary">
            {proposals === null
              ? "Loading…"
              : error ?? (open.length ? `${open.length} waiting for you` : "Nothing waiting. Anything Mesh wants to send lands here first.")}
          </p>
        </header>

        <div className="console-review">
          <aside className="console-review-list">
            {open.map((p) => (
              <ProposalRow key={p.id} p={p} active={p.id === selected?.id} onClick={() => setSelectedId(p.id)} />
            ))}
            {done.length > 0 && <div className="console-review-list-label">Done</div>}
            {done.map((p) => (
              <ProposalRow key={p.id} p={p} active={p.id === selected?.id} onClick={() => setSelectedId(p.id)} />
            ))}
          </aside>

          {selected ? (
            <ProposalEditor
              key={selected.id}
              proposal={selected}
              resumes={artifacts.filter((a) => a.kind === "document" && a.status === "approved")}
              onChanged={load}
              onOpenSession={onOpenSession}
            />
          ) : (
            <div className="console-review-empty" />
          )}
        </div>
      </div>
    </main>
  );
}

function ProposalRow({ p, active, onClick }: { p: Proposal; active: boolean; onClick: () => void }) {
  return (
    <button type="button" className="console-review-row" data-active={active} data-status={p.status} onClick={onClick}>
      <span className="console-review-row-top">
        <span className="console-review-row-to">{p.to}</span>
        <span className="console-review-row-when">{when(p.updated_at)}</span>
      </span>
      <span className="console-review-row-subject">{p.subject || "(no subject)"}</span>
      <span className="console-review-row-meta">
        {p.status === "proposed" ? p.note || `#${p.seq}` : STATUS_LABEL[p.status]}
      </span>
    </button>
  );
}

function ProposalEditor({
  proposal,
  resumes,
  onChanged,
  onOpenSession,
}: {
  proposal: Proposal;
  resumes: ArtifactMeta[];
  onChanged: () => Promise<void>;
  onOpenSession: (id: string) => void;
}) {
  const [to, setTo] = useState(proposal.to);
  const [subject, setSubject] = useState(proposal.subject);
  const [body, setBody] = useState(proposal.body);
  const [attachments, setAttachments] = useState<string[]>(proposal.attachments);
  const [revision, setRevision] = useState("");
  const [busy, setBusy] = useState<"approve" | "discard" | "revise" | "save" | "delete" | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const editable = proposal.status === "proposed";
  const dirty = to !== proposal.to || subject !== proposal.subject || body !== proposal.body ||
    attachments.join() !== proposal.attachments.join();

  async function run(kind: NonNullable<typeof busy>, fn: () => Promise<unknown>) {
    setBusy(kind);
    setMessage(null);
    try {
      await fn();
      await onChanged();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(null);
    }
  }

  const edits = { to, subject, body, attachments };

  function copyForOutlook() {
    const text = `To: ${to}\nSubject: ${subject}\n\n${body}`;
    void navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    });
  }

  return (
    <section className="console-review-editor">
      <div className="console-review-editor-head">
        <span className="console-review-status" data-status={proposal.status}>
          {STATUS_LABEL[proposal.status]} · #{proposal.seq}
        </span>
        {proposal.session_id && (
          <button type="button" className="console-link" onClick={() => onOpenSession(proposal.session_id as string)}>
            Open the chat
          </button>
        )}
      </div>
      {proposal.note && <p className="console-review-note">{proposal.note}</p>}

      <label className="console-field">
        <span className="console-field-label">To</span>
        <input className="console-field-input" value={to} onChange={(e) => setTo(e.target.value)} disabled={!editable} spellCheck={false} />
      </label>
      <label className="console-field">
        <span className="console-field-label">Subject</span>
        <input className="console-field-input" value={subject} onChange={(e) => setSubject(e.target.value)} disabled={!editable} />
      </label>
      <label className="console-field console-field--grow">
        <span className="console-field-label">Body</span>
        <textarea className="console-field-input console-field-textarea" value={body} onChange={(e) => setBody(e.target.value)} disabled={!editable} spellCheck />
      </label>

      <div className="console-field">
        <span className="console-field-label">Attach</span>
        <div className="console-review-attach">
          {resumes.length === 0 && <span className="console-review-attach-none">No approved documents yet</span>}
          {resumes.map((a) => {
            const on = attachments.includes(a.id);
            return (
              <button
                key={a.id}
                type="button"
                className="console-review-chip"
                data-on={on}
                disabled={proposal.status !== "proposed" && proposal.status !== "approved"}
                onClick={() => setAttachments(on ? attachments.filter((x) => x !== a.id) : [...attachments, a.id])}
              >
                {a.title}
              </button>
            );
          })}
        </div>
      </div>

      {proposal.result && <p className="console-review-result">{proposal.result.message}</p>}
      {message && <p className="console-review-result console-review-result--error">{message}</p>}

      {editable && (
        <>
          <div className="console-review-actions">
            <button
              type="button"
              className="console-button console-button--primary"
              disabled={busy !== null || !to.trim() || !subject.trim() || !body.trim()}
              onClick={() => void run("approve", () => approveProposal(proposal.id, edits))}
            >
              {busy === "approve" ? "Creating draft…" : "Approve → Gmail draft"}
            </button>
            <button type="button" className="console-button" onClick={copyForOutlook}>
              {copied ? "Copied" : "Copy for Outlook"}
            </button>
            {dirty && (
              <button type="button" className="console-button" disabled={busy !== null} onClick={() => void run("save", () => editProposal(proposal.id, edits))}>
                Save edits
              </button>
            )}
            <span className="console-review-actions-spacer" />
            <button type="button" className="console-button console-button--quiet" disabled={busy !== null} onClick={() => void run("discard", () => discardProposal(proposal.id))}>
              Discard
            </button>
            <ConfirmButton label="Delete" disabled={busy !== null} onConfirm={() => void run("delete", () => deleteProposal(proposal.id))} />
          </div>
          <div className="console-review-revise">
            <input
              className="console-field-input"
              placeholder="Tell Mesh what to change, e.g. shorter, mention the Series A, less formal"
              value={revision}
              onChange={(e) => setRevision(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && revision.trim() && busy === null) {
                  void run("revise", () => reviseProposal(proposal.id, revision.trim()).then(() => setRevision("")));
                }
              }}
            />
            <button
              type="button"
              className="console-button"
              disabled={busy !== null || !revision.trim()}
              onClick={() => void run("revise", () => reviseProposal(proposal.id, revision.trim()).then(() => setRevision("")))}
            >
              {busy === "revise" ? "Revising…" : "Ask Mesh to revise"}
            </button>
          </div>
        </>
      )}
      {!editable && (
        <div className="console-review-actions">
          {proposal.status === "approved" && (
            <button
              type="button"
              className="console-button"
              disabled={busy !== null}
              title="Creates a fresh Gmail draft with the current attachments; delete the old one in Gmail"
              onClick={() => void run("approve", () => approveProposal(proposal.id, { attachments }))}
            >
              {busy === "approve" ? "Creating draft…" : "Draft again"}
            </button>
          )}
          <button type="button" className="console-button" onClick={copyForOutlook}>
            {copied ? "Copied" : "Copy for Outlook"}
          </button>
          <span className="console-review-actions-spacer" />
          <ConfirmButton label="Delete" disabled={busy !== null} onConfirm={() => void run("delete", () => deleteProposal(proposal.id))} />
        </div>
      )}
    </section>
  );
}
