import { useEffect, useMemo, useState } from "react";
import {
  listDeletedSessions,
  purgeDeletedSessions,
  restoreDeletedSessions,
  wipeAllData,
  type DeletedSessionSummary,
  type Me,
} from "./api";

function formatWhen(iso: string): string {
  try {
    return new Date(iso).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

function daysLeft(purgeAfter: string): number {
  const ms = new Date(purgeAfter).getTime() - Date.now();
  if (Number.isNaN(ms)) return 0;
  return Math.max(0, Math.ceil(ms / (24 * 60 * 60 * 1000)));
}

export function SettingsView({
  me,
  authBusy,
  onSignOut,
  onWiped,
  sessionsVersion,
}: {
  me: Me | null;
  authBusy: boolean;
  onSignOut: () => void | Promise<void>;
  onWiped: () => void;
  sessionsVersion: number;
}) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const [trash, setTrash] = useState<DeletedSessionSummary[]>([]);
  const [retentionDays, setRetentionDays] = useState(30);
  const [trashLoading, setTrashLoading] = useState(true);
  const [trashBusy, setTrashBusy] = useState(false);
  const [trashMessage, setTrashMessage] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(() => new Set());

  useEffect(() => {
    let cancelled = false;
    setTrashLoading(true);
    listDeletedSessions()
      .then((res) => {
        if (cancelled) return;
        setTrash(res.sessions);
        setRetentionDays(res.retention_days);
        setSelected((prev) => {
          const alive = new Set(res.sessions.map((s) => s.id));
          return new Set([...prev].filter((id) => alive.has(id)));
        });
      })
      .catch(() => {
        if (!cancelled) setTrash([]);
      })
      .finally(() => {
        if (!cancelled) setTrashLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [sessionsVersion]);

  const allSelected = trash.length > 0 && selected.size === trash.length;
  const selectedIds = useMemo(() => [...selected], [selected]);

  function toggle(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAll() {
    setSelected(allSelected ? new Set() : new Set(trash.map((s) => s.id)));
  }

  async function restoreSelected() {
    if (!selectedIds.length || trashBusy) return;
    setTrashBusy(true);
    setTrashMessage(null);
    try {
      const result = await restoreDeletedSessions(selectedIds);
      const parts: string[] = [];
      if (result.restored.length) parts.push(`Restored ${result.restored.length}.`);
      if (result.expired.length) {
        parts.push(`${result.expired.length} had already expired and were removed.`);
      }
      if (result.missing.length) parts.push(`${result.missing.length} were already gone.`);
      setTrashMessage(parts.join(" ") || "Nothing to restore.");
      setSelected(new Set());
    } catch (e) {
      setTrashMessage(e instanceof Error ? e.message : "Restore failed.");
    } finally {
      setTrashBusy(false);
    }
  }

  async function purgeSelected() {
    if (!selectedIds.length || trashBusy) return;
    setTrashBusy(true);
    setTrashMessage(null);
    try {
      const result = await purgeDeletedSessions(selectedIds);
      setTrashMessage(
        result.purged.length
          ? `Permanently deleted ${result.purged.length}.`
          : "Nothing was permanently deleted.",
      );
      setSelected(new Set());
    } catch (e) {
      setTrashMessage(e instanceof Error ? e.message : "Permanent delete failed.");
    } finally {
      setTrashBusy(false);
    }
  }

  async function wipe() {
    setBusy(true);
    setMessage(null);
    try {
      await wipeAllData();
      setTyped("");
      setMessage("Everything is gone.");
      setTrash([]);
      setSelected(new Set());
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
          <h1 className="console-page-title">Account & data</h1>
          <p className="console-page-summary">
            Manage your Mesh sign-in and the local data Mesh keeps next to the repo.
          </p>
        </header>

        <section className="console-settings-section">
          <h2 className="console-settings-section-title">Account</h2>
          {me?.signed_in ? (
            <>
              <p className="console-settings-section-text">
                Signed in as <strong>{me.display_name}</strong>
                {me.username ? ` (@${me.username})` : ""}
                {me.email ? ` · ${me.email}` : ""}
                {me.auth_provider ? ` · via ${me.auth_provider}` : ""}.
              </p>
              <button
                type="button"
                className="console-button console-button--quiet"
                disabled={authBusy}
                onClick={() => void onSignOut()}
              >
                {authBusy ? "Signing out…" : "Sign out"}
              </button>
            </>
          ) : (
            <p className="console-settings-section-text">
              You’re not signed in. Use <strong>Sign in</strong> in the sidebar footer to create an
              account or connect Google.
            </p>
          )}
        </section>

        <section className="console-settings-section">
          <h2 className="console-settings-section-title">Recently deleted</h2>
          <p className="console-settings-section-text">
            Deleted chats stay here for {retentionDays} days, then Mesh removes them for good.
            Attachments stay with the chat until permanent delete or expiry.
          </p>

          {trashLoading ? (
            <p className="console-settings-section-text">Loading…</p>
          ) : trash.length === 0 ? (
            <p className="console-settings-section-text">No deleted chats.</p>
          ) : (
            <>
              <div className="console-trash-toolbar">
                <label className="console-trash-select-all">
                  <input
                    type="checkbox"
                    checked={allSelected}
                    onChange={toggleAll}
                    disabled={trashBusy}
                  />
                  Select all ({selected.size}/{trash.length})
                </label>
                <div className="console-trash-actions">
                  <button
                    type="button"
                    className="console-button console-button--quiet"
                    disabled={trashBusy || selectedIds.length === 0}
                    onClick={() => void restoreSelected()}
                  >
                    {trashBusy ? "Working…" : "Restore"}
                  </button>
                  <button
                    type="button"
                    className="console-button console-button--danger-solid"
                    disabled={trashBusy || selectedIds.length === 0}
                    onClick={() => void purgeSelected()}
                  >
                    Delete permanently
                  </button>
                </div>
              </div>

              <ul className="console-trash-list">
                {trash.map((session) => {
                  const left = daysLeft(session.purge_after);
                  return (
                    <li key={session.id} className="console-trash-row">
                      <label className="console-trash-row-main">
                        <input
                          type="checkbox"
                          checked={selected.has(session.id)}
                          disabled={trashBusy}
                          onChange={() => toggle(session.id)}
                        />
                        <span className="console-trash-row-body">
                          <span className="console-trash-title">
                            {session.title.trim() || "Untitled chat"}
                          </span>
                          <span className="console-trash-meta">
                            Deleted {formatWhen(session.deleted_at)}
                            {" · "}
                            {session.message_count} message{session.message_count === 1 ? "" : "s"}
                            {" · "}
                            {left === 0
                              ? "Expires today"
                              : left === 1
                                ? "1 day left"
                                : `${left} days left`}
                          </span>
                        </span>
                      </label>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          {trashMessage && <p className="console-review-result">{trashMessage}</p>}
        </section>

        <section className="console-danger">
          <h2 className="console-danger-title">Delete everything</h2>
          <p className="console-danger-text">
            Every chat and its messages (including Recently deleted), every proposed email, every
            artifact and its files, and every file you dropped in. Gmail drafts already created are
            not touched. This can&apos;t be undone.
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
