import { useState } from "react";
import { wipeAllData } from "./api";

export function SettingsView({ onWiped }: { onWiped: () => void }) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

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
          <h1 className="console-page-title">Data</h1>
          <p className="console-page-summary">Everything Mesh keeps lives in one local database and two folders next to it.</p>
        </header>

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
