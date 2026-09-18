import { useState } from "react";
import { wipeAllData, type Me } from "./api";

export function SettingsView({
  me,
  authBusy,
  onSignOut,
  onWiped,
}: {
  me: Me | null;
  authBusy: boolean;
  onSignOut: () => void | Promise<void>;
  onWiped: () => void;
}) {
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
