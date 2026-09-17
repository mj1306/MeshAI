import { useEffect, useState } from "react";
import type { ChangeEvent } from "react";
import { ConfirmButton } from "./ConfirmButton";
import { deleteSkill, getSkill, listSkills, saveSkill, type SkillMeta } from "./api";

const TEMPLATE = `---
description: One line saying when Mesh should use this.
---

Write the instructions here, the way you'd brief a person.
`;

export function SkillsView() {
  const [items, setItems] = useState<SkillMeta[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      setItems(await listSkills());
      setError(null);
    } catch {
      setItems([]);
      setError("Couldn't reach Mesh.");
    }
  }
  useEffect(() => {
    void load();
  }, []);

  const list = items ?? [];
  const current = list.find((s) => s.name === selected) ?? list[0] ?? null;

  return (
    <main className="console-main console-main--page">
      <div className="console-page console-page--wide">
        <header className="console-page-head">
          <span className="console-page-eyebrow">Mesh</span>
          <h1 className="console-page-title">Skills</h1>
          <p className="console-page-summary">
            {items === null ? "Loading…" : error ?? "Markdown files that tell Mesh how to do a particular kind of work. It loads one when a request matches its description."}
          </p>
        </header>

        <div className="console-review">
          <aside className="console-review-list">
            <button type="button" className="console-button console-review-add" onClick={() => setAdding(true)}>
              Add skill
            </button>
            {list.map((s) => (
              <button
                key={s.name}
                type="button"
                className="console-review-row"
                data-active={current?.name === s.name && !adding}
                onClick={() => { setAdding(false); setSelected(s.name); }}
              >
                <span className="console-review-row-top">
                  <span className="console-review-row-to">{s.name}</span>
                  <span className="console-review-row-when">{s.source === "user" ? "yours" : "built in"}</span>
                </span>
                <span className="console-review-row-meta">{s.description}</span>
              </button>
            ))}
          </aside>

          {adding ? (
            <SkillEditor key="new" name={null} onDone={async (name) => { setAdding(false); await load(); setSelected(name); }} onCancel={() => setAdding(false)} />
          ) : current ? (
            <SkillEditor key={current.name} name={current.name} builtin={current.source === "builtin"} onDone={async () => { await load(); }} onCancel={() => undefined} />
          ) : (
            <div className="console-review-empty" />
          )}
        </div>
      </div>
    </main>
  );
}

function SkillEditor({
  name,
  builtin,
  onDone,
  onCancel,
}: {
  name: string | null;
  builtin?: boolean;
  onDone: (name: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [newName, setNewName] = useState("");
  const [content, setContent] = useState(name ? "" : TEMPLATE);
  const [loaded, setLoaded] = useState(name === null);
  const [saved, setSaved] = useState(name ? "" : TEMPLATE);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!name) return;
    getSkill(name).then((s) => { setContent(s.content); setSaved(s.content); setLoaded(true); }).catch(() => setMessage("Couldn't load."));
  }, [name]);

  function onFile(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    if (!newName) setNewName(f.name.replace(/\.md$/i, "").toLowerCase().replace(/[^a-z0-9-]+/g, "-"));
    void f.text().then(setContent);
  }

  const target = name ?? newName.trim();
  const dirty = content !== saved;

  async function save() {
    setBusy(true); setMessage(null);
    try {
      await saveSkill(target, content);
      setSaved(content);
      await onDone(target);
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  if (!loaded) return <div className="console-review-empty" />;
  return (
    <section className="console-review-editor">
      <div className="console-review-editor-head">
        <span className="console-review-status">{name ? (builtin ? "Built in · read only" : "Yours") : "New skill"}</span>
      </div>
      {!name && (
        <label className="console-field">
          <span className="console-field-label">Name</span>
          <input className="console-field-input" value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="job-outreach" spellCheck={false} />
        </label>
      )}
      <label className="console-field console-field--grow">
        <span className="console-field-label">Skill</span>
        <textarea
          className="console-field-input console-field-textarea console-artifact-source"
          value={content}
          onChange={(e) => setContent(e.target.value)}
          disabled={builtin}
          spellCheck
        />
      </label>
      {message && <p className="console-review-result console-review-result--error">{message}</p>}
      <div className="console-review-actions">
        {!builtin && (
          <button type="button" className="console-button console-button--primary" disabled={busy || !target || !dirty} onClick={() => void save()}>
            {busy ? "Saving…" : "Save"}
          </button>
        )}
        {!name && (
          <>
            <label className="console-button">
              Pick a file
              <input type="file" accept=".md" onChange={onFile} hidden />
            </label>
            <span className="console-review-actions-spacer" />
            <button type="button" className="console-button console-button--quiet" onClick={onCancel}>Cancel</button>
          </>
        )}
        {name && !builtin && (
          <>
            <span className="console-review-actions-spacer" />
            <ConfirmButton label="Delete" disabled={busy} onConfirm={() => void deleteSkill(name).then(() => onDone(""))} />
          </>
        )}
      </div>
    </section>
  );
}
