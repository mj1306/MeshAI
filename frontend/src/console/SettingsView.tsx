import { useEffect, useMemo, useState } from "react";
import {
  getSettings,
  saveSettings,
  wipeAllData,
  type SecretValue,
  type SettingField,
  type SettingsDoc,
} from "./api";

type Draft = Record<string, string | number | boolean>;

function isSecret(value: SettingField["value"]): value is SecretValue {
  return typeof value === "object" && value !== null && "set" in value;
}

// A slider reads better than a spinner for a bounded, fine-grained value;
// a whole-number cap like "max searches" doesn't need one.
function slidable(field: SettingField): boolean {
  return field.min !== undefined && field.max !== undefined && (field.step ?? 1) < 1;
}

function FieldRow({
  field,
  draft,
  onChange,
}: {
  field: SettingField;
  draft: Draft;
  onChange: (key: string, value: string | number | boolean) => void;
}) {
  const touched = field.key in draft;
  const secret = isSecret(field.value) ? field.value : null;
  const value = touched ? draft[field.key] : field.value;

  // an existing key the person has emptied out is about to be removed
  const clearing = secret?.set && touched && draft[field.key] === "";

  return (
    <div className="console-setting" data-touched={touched}>
      <div className="console-setting-head">
        <label className="console-setting-label" htmlFor={`set-${field.key}`}>
          {field.label}
        </label>
        {!field.live && <span className="console-setting-badge">Needs restart</span>}
      </div>

      <div className="console-setting-control">
        {field.kind === "toggle" && (
          <button
            type="button"
            role="switch"
            id={`set-${field.key}`}
            className="console-switch"
            aria-checked={value === true}
            aria-label={field.label}
            onClick={() => onChange(field.key, !(value === true))}
          >
            <span className="console-switch-knob" />
          </button>
        )}

        {field.kind === "select" && (
          <select
            id={`set-${field.key}`}
            className="console-field-input console-setting-select"
            value={String(value ?? "")}
            onChange={(e) => onChange(field.key, e.target.value)}
          >
            {Object.entries(
              (field.options ?? []).reduce<Record<string, typeof field.options>>((acc, o) => {
                const group = o.group ?? "";
                (acc[group] ??= []).push(o);
                return acc;
              }, {}),
            ).map(([group, options]) =>
              group ? (
                <optgroup key={group} label={group}>
                  {options!.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </optgroup>
              ) : (
                options!.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))
              ),
            )}
          </select>
        )}

        {field.kind === "number" &&
          (slidable(field) ? (
            <div className="console-setting-slider">
              <input
                id={`set-${field.key}`}
                type="range"
                min={field.min}
                max={field.max}
                step={field.step}
                value={Number(value ?? 0)}
                onChange={(e) => onChange(field.key, Number(e.target.value))}
              />
              <span className="console-setting-readout">{Number(value ?? 0).toFixed(2)}</span>
            </div>
          ) : (
            <input
              id={`set-${field.key}`}
              type="number"
              className="console-field-input console-setting-number"
              min={field.min}
              max={field.max}
              step={field.step}
              value={Number(value ?? 0)}
              onChange={(e) => onChange(field.key, Number(e.target.value))}
            />
          ))}

        {field.kind === "secret" && (
          <input
            id={`set-${field.key}`}
            type="password"
            className="console-field-input"
            autoComplete="off"
            spellCheck={false}
            placeholder={secret?.set ? secret.hint : "Not set"}
            value={touched ? String(draft[field.key]) : ""}
            onChange={(e) => onChange(field.key, e.target.value)}
          />
        )}

        {field.kind === "text" && (
          <input
            id={`set-${field.key}`}
            type="text"
            className="console-field-input"
            spellCheck={false}
            value={String(value ?? "")}
            onChange={(e) => onChange(field.key, e.target.value)}
          />
        )}
      </div>

      {(field.help || secret || clearing) && (
        <p className="console-setting-help">
          {clearing
            ? "Saving now removes this key."
            : secret?.set && !touched
              ? `${field.help} Stored already — type a new key to replace it.`
              : field.help}
        </p>
      )}
    </div>
  );
}

export function SettingsView({ onWiped }: { onWiped: () => void }) {
  const [doc, setDoc] = useState<SettingsDoc | null>(null);
  const [draft, setDraft] = useState<Draft>({});
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [pending, setPending] = useState<string[]>([]);
  const [saved, setSaved] = useState(false);

  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    getSettings()
      .then((d) => live && setDoc(d))
      .catch((e) => live && setLoadError(e instanceof Error ? e.message : "Couldn't load settings."));
    return () => {
      live = false;
    };
  }, []);

  const dirty = useMemo(() => Object.keys(draft).length > 0, [draft]);

  function change(key: string, value: string | number | boolean) {
    setSaved(false);
    setSaveError(null);
    setDraft((d) => ({ ...d, [key]: value }));
  }

  async function save() {
    setSaving(true);
    setSaveError(null);
    try {
      const result = await saveSettings(draft);
      setDraft({});
      setPending(result.restart_required);
      setSaved(true);
      setDoc(await getSettings()); // pick up new secret hints
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "Couldn't save.");
    } finally {
      setSaving(false);
    }
  }

  async function wipe() {
    setBusy(true);
    setMessage(null);
    try {
      await wipeAllData();
      setTyped("");
      setMessage("Everything is gone.");
      onWiped();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="console-main console-main--page">
      <div className="console-page">
        <header className="console-page-head">
          <span className="console-page-eyebrow">Settings</span>
          <h1 className="console-page-title">Configuration</h1>
          <p className="console-page-summary">
            These write straight to {doc ? doc.path.split("/").pop() : ".env"}. Comments and
            anything not listed here are left alone.
          </p>
        </header>

        {loadError && <p className="console-review-result">{loadError}</p>}

        {pending.length > 0 && (
          <div className="console-setting-banner">
            Saved. {pending.join(", ")} {pending.length === 1 ? "takes" : "take"} effect the next
            time Mesh starts.
          </div>
        )}

        {doc?.groups.map((group) => (
          <section className="console-conn-section" key={group.title}>
            <h2 className="console-danger-title">{group.title}</h2>
            <p className="console-conn-section-note">{group.summary}</p>
            <div className="console-setting-grid">
              {group.fields.map((field) => (
                <FieldRow key={field.key} field={field} draft={draft} onChange={change} />
              ))}
            </div>
          </section>
        ))}

        {doc && (
          <div className="console-setting-actions">
            <button
              type="button"
              className="console-button console-button--primary"
              disabled={!dirty || saving}
              onClick={() => void save()}
            >
              {saving ? "Saving…" : "Save changes"}
            </button>
            {dirty && (
              <button
                type="button"
                className="console-button console-button--quiet"
                disabled={saving}
                onClick={() => {
                  setDraft({});
                  setSaveError(null);
                }}
              >
                Discard
              </button>
            )}
            {!dirty && saved && <span className="console-setting-saved">Saved</span>}
            {saveError && <span className="console-setting-error">{saveError}</span>}
          </div>
        )}

        <section className="console-danger">
          <h2 className="console-danger-title">Delete everything</h2>
          <p className="console-danger-text">
            Every chat and its messages, every proposed email, every artifact and its files, and every file you dropped in.
            Gmail drafts already created are not touched. This can't be undone.
          </p>
          <div className="console-review-revise">
            <input
              className="console-field-input"
              placeholder="Type DELETE to confirm"
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              spellCheck={false}
            />
            <button
              type="button"
              className="console-button console-button--danger-solid"
              disabled={busy || typed !== "DELETE"}
              onClick={() => void wipe()}
            >
              {busy ? "Deleting…" : "Delete everything"}
            </button>
          </div>
          {message && <p className="console-review-result">{message}</p>}
        </section>
      </div>
    </main>
  );
}
