import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import { getModels, selectModel, type ModelChoice, type ProviderModels } from "./api";

// "claude-haiku-4-5-20251001" -> "Claude Haiku 4.5", until the real label arrives
function prettify(id: string): string {
  const out: string[] = [];
  for (const w of id.replace(/-\d{8}$/, "").split("-")) {
    const last = out[out.length - 1];
    if (/^\d+$/.test(w) && last && /^\d+(\.\d+)*$/.test(last)) out[out.length - 1] = `${last}.${w}`;
    else out.push(/^\d/.test(w) ? w : w.charAt(0).toUpperCase() + w.slice(1));
  }
  return out.join(" ");
}

let cached: ProviderModels[] | null = null;

// current model in the input pill. click for providers, hover one for its models
export function ModelMenu({
  current,
  onChange,
  opens = "up",
}: {
  current: ModelChoice | null;
  onChange: (choice: ModelChoice) => void;
  // which way the menu unfolds from the trigger
  opens?: "up" | "down";
}) {
  const [open, setOpen] = useState(false);
  const [providers, setProviders] = useState<ProviderModels[] | null>(cached);
  const [hovered, setHovered] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open || providers) return;
    getModels()
      .then((r) => {
        cached = r.providers;
        setProviders(r.providers);
      })
      .catch(() => setError("Couldn't load models"));
  }, [open, providers]);

  useEffect(() => {
    if (!open) return;
    function onDown(e: MouseEvent) {
      if (!rootRef.current?.contains(e.target as Node)) close();
    }
    function onKey(e: globalThis.KeyboardEvent) {
      if (e.key === "Escape") close();
    }
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  useEffect(() => {
    if (hovered) {
      setQuery("");
      searchRef.current?.focus({ preventScroll: true });
    }
  }, [hovered]);

  function close() {
    setOpen(false);
    setHovered(null);
    setQuery("");
  }

  async function pick(provider: string, model: string) {
    setError(null);
    setBusy(true);
    try {
      onChange(await selectModel({ provider, model }));
      close();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't switch");
    } finally {
      setBusy(false);
    }
  }

  function onSearchKey(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter" && shown.length === 1 && hovered) {
      e.preventDefault();
      void pick(hovered, shown[0].id);
    }
  }

  const label =
    (current && providers?.find((p) => p.name === current.provider)?.models.find((m) => m.id === current.model)?.label) ??
    (current ? prettify(current.model) : "Model");

  const active = providers?.find((p) => p.name === hovered) ?? null;
  const q = query.trim().toLowerCase();
  const shown = active
    ? active.models.filter((m) => !q || m.label.toLowerCase().includes(q) || m.id.toLowerCase().includes(q))
    : [];

  return (
    <div className="console-model" ref={rootRef} data-open={open} data-opens={opens}>
      <button
        type="button"
        className="console-model-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        title="Change model"
        onClick={() => (open ? close() : setOpen(true))}
      >
        <span className="console-model-trigger-label">{label}</span>
        <svg viewBox="0 0 12 12" aria-hidden="true">
          <path d="M3 4.5 6 7.5 9 4.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>

      {open && (
        <div className="console-model-menu" role="menu">
          <ul className="console-model-providers">
            {(providers ?? []).map((p) => (
              <li
                key={p.name}
                className="console-model-provider"
                role="menuitem"
                aria-disabled={!p.configured}
                data-current={current?.provider === p.name}
                data-open={hovered === p.name}
                tabIndex={p.configured ? 0 : -1}
                onMouseEnter={() => p.configured && setHovered(p.name)}
                onFocus={() => p.configured && setHovered(p.name)}
                onClick={() => p.configured && setHovered(p.name)}
              >
                <span className="console-model-provider-name">{p.label}</span>
                <span className="console-model-provider-meta">
                  {p.configured ? (
                    <svg viewBox="0 0 12 12" aria-hidden="true">
                      <path d="M4.5 3 7.5 6 4.5 9" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  ) : (
                    "no key"
                  )}
                </span>

                {hovered === p.name && active && (
                  <div className="console-model-sub" role="menu" onClick={(e) => e.stopPropagation()}>
                    <input
                      ref={searchRef}
                      className="console-model-search"
                      placeholder={`Search ${active.label} models`}
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      onKeyDown={onSearchKey}
                      spellCheck={false}
                    />
                    <ul className="console-model-list">
                      {shown.map((m) => {
                        const selected = current?.provider === p.name && current.model === m.id;
                        return (
                          <li key={m.id}>
                            <button
                              type="button"
                              role="menuitemradio"
                              className="console-model-item"
                              aria-checked={selected}
                              disabled={busy}
                              onClick={() => (selected ? close() : void pick(p.name, m.id))}
                            >
                              <span className="console-model-item-text">
                                <span className="console-model-item-label">{m.label}</span>
                                <span className="console-model-item-id">{m.id}</span>
                              </span>
                              {selected && (
                                <svg className="console-model-item-check" viewBox="0 0 12 12" aria-hidden="true">
                                  <path d="M2.5 6.5 5 9l4.5-6" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                                </svg>
                              )}
                            </button>
                          </li>
                        );
                      })}
                      {shown.length === 0 && <li className="console-model-none">No match</li>}
                    </ul>
                  </div>
                )}
              </li>
            ))}
            {providers === null && <li className="console-model-none">{error ?? "Loading…"}</li>}
            {providers !== null && providers.every((p) => !p.configured) && (
              <li className="console-model-none">Add an API key to .env</li>
            )}
          </ul>
          {error && providers !== null && <div className="console-model-error">{error}</div>}
        </div>
      )}
    </div>
  );
}
