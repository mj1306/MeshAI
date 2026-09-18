import { useEffect, useState, type FormEvent } from "react";
import { getAuthProviders } from "./api";

type Mode = "login" | "register";

interface AuthModalProps {
  busy: boolean;
  onClose: () => void;
  onLogin: (username: string, password: string) => Promise<void>;
  onRegister: (username: string, password: string, displayName: string) => Promise<void>;
  onGoogle: () => Promise<void>;
}

export function AuthModal({ busy, onClose, onLogin, onRegister, onGoogle }: AuthModalProps) {
  const [mode, setMode] = useState<Mode>("login");
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [googleEnabled, setGoogleEnabled] = useState(false);

  useEffect(() => {
    getAuthProviders()
      .then((providers) => setGoogleEnabled(providers.google))
      .catch(() => setGoogleEnabled(false));
  }, []);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      if (mode === "login") {
        await onLogin(username, password);
      } else {
        await onRegister(username, password, displayName || username);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    }
  }

  async function onGoogleClick() {
    setError(null);
    try {
      await onGoogle();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Google sign-in failed");
    }
  }

  return (
    <div className="console-auth-backdrop" role="presentation" onClick={onClose}>
      <div
        className="console-auth-modal"
        role="dialog"
        aria-modal="true"
        aria-label={mode === "login" ? "Sign in to Mesh" : "Create a Mesh account"}
        onClick={(event) => event.stopPropagation()}
      >
        <h2 className="console-auth-title">
          {mode === "login" ? "Sign in to Mesh" : "Create account"}
        </h2>
        <p className="console-auth-copy">
          {mode === "login"
            ? "Use Google or your local Mesh username and password."
            : "Create a local account on this device, or continue with Google."}
        </p>

        <button
          type="button"
          className="console-auth-google"
          disabled={busy || !googleEnabled}
          title={
            googleEnabled
              ? "Sign in with Google"
              : "Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env"
          }
          onClick={() => void onGoogleClick()}
        >
          {busy ? "Waiting for Google…" : "Continue with Google"}
        </button>

        <div className="console-auth-divider" aria-hidden="true">
          <span>or</span>
        </div>

        <form className="console-auth-form" onSubmit={(event) => void onSubmit(event)}>
          <label className="console-auth-field">
            <span>Username</span>
            <input
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              required
              minLength={3}
              maxLength={32}
              pattern="[A-Za-z0-9_]+"
              disabled={busy}
            />
          </label>
          {mode === "register" && (
            <label className="console-auth-field">
              <span>Display name</span>
              <input
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
                autoComplete="name"
                maxLength={64}
                placeholder="How Mesh greets you"
                disabled={busy}
              />
            </label>
          )}
          <label className="console-auth-field">
            <span>Password</span>
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              required
              minLength={8}
              disabled={busy}
            />
          </label>
          {error && <p className="console-auth-error">{error}</p>}
          <button type="submit" className="console-auth-submit" disabled={busy}>
            {busy ? "Working…" : mode === "login" ? "Sign in" : "Create account"}
          </button>
        </form>

        <button
          type="button"
          className="console-auth-switch"
          disabled={busy}
          onClick={() => {
            setError(null);
            setMode((current) => (current === "login" ? "register" : "login"));
          }}
        >
          {mode === "login" ? "Need an account? Create one" : "Have an account? Sign in"}
        </button>

        {!googleEnabled && (
          <p className="console-auth-hint">
            Google sign-in needs GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET in .env and
            redirect http://127.0.0.1:8891/callback in Google Cloud.
          </p>
        )}
      </div>
    </div>
  );
}
