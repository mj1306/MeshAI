import { useCallback, useEffect, useState } from "react";
import type { KeyboardEvent } from "react";
import googleLogo from "../assets/icons/google.svg";
import spotifyLogo from "../assets/icons/spotify.svg";
import {
  connectAccount,
  disconnectAccount,
  getConnection,
  listConnections,
  type Connection,
  type ConnectionDetail,
  type ServerReport,
} from "./api";
import { ConfirmButton } from "./ConfirmButton";
import { ToolToggle } from "./ToolToggle";
import { displayName } from "./ToolsView";

const LOGOS: Record<string, string> = { google: googleLogo, spotify: spotifyLogo };

type Phase = "idle" | "connecting" | "disconnecting";

// sign in / sign out for one account, shared by the card and the detail page
function useAccountActions(name: string, onChanged: () => void) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState<string | null>(null);

  async function signIn() {
    setError(null);
    setPhase("connecting");
    try {
      await connectAccount(name);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Sign-in didn't complete.");
    } finally {
      setPhase("idle");
      onChanged();
    }
  }

  async function signOut() {
    setError(null);
    setPhase("disconnecting");
    try {
      await disconnectAccount(name);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't sign out.");
    } finally {
      setPhase("idle");
      onChanged();
    }
  }

  return { phase, error, signIn, signOut };
}

function AccountAction({
  connection: c,
  phase,
  onSignIn,
  onSignOut,
}: {
  connection: Connection;
  phase: Phase;
  onSignIn: () => void;
  onSignOut: () => void;
}) {
  if (c.signed_in && phase !== "connecting") {
    return (
      <ConfirmButton label="Sign out" confirmLabel="Sign out?" disabled={phase !== "idle"} onConfirm={onSignOut} />
    );
  }
  return (
    <button
      type="button"
      className="console-button console-button--primary"
      disabled={!c.configured || phase !== "idle"}
      onClick={(e) => {
        e.stopPropagation();
        onSignIn();
      }}
    >
      {phase === "connecting" ? "Waiting for browser…" : "Sign in"}
    </button>
  );
}

function Logo({ name }: { name: string }) {
  return (
    <span className="console-conn-logo" data-provider={name}>
      {LOGOS[name] && <img src={LOGOS[name]} alt="" />}
    </span>
  );
}

function ConnectionCard({
  connection: c,
  index,
  onChanged,
  onOpen,
}: {
  connection: Connection;
  index: number;
  onChanged: () => void;
  onOpen: () => void;
}) {
  const { phase, error, signIn, signOut } = useAccountActions(c.name, onChanged);

  // under the name: the account when signed in, otherwise what it unlocks
  const sub =
    phase === "connecting"
      ? "Finish signing in in the browser tab that just opened."
      : c.signed_in && c.account
        ? c.account
        : c.services.join(" · ");
  const note = !c.configured ? c.setup_hint : error;

  function onKey(e: KeyboardEvent<HTMLElement>) {
    if (e.target !== e.currentTarget) return;
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onOpen();
    }
  }

  return (
    <section
      className="console-conn console-conn--card"
      data-signed-in={c.signed_in}
      data-phase={phase}
      role="button"
      tabIndex={0}
      aria-label={`${c.label}: permissions and tools`}
      onClick={onOpen}
      onKeyDown={onKey}
      style={{ animationDelay: `${index * 40}ms` }}
    >
      <div className="console-conn-head">
        <Logo name={c.name} />
        <div className="console-conn-title">
          <span className="console-conn-name">{c.label}</span>
          <span className="console-conn-sub" data-account={c.signed_in && !!c.account && phase === "idle"}>
            {sub}
          </span>
        </div>
        <span className="console-conn-peek" aria-hidden="true">
          Permissions &amp; tools →
        </span>
        <span className="console-conn-action" onClick={(e) => e.stopPropagation()}>
          <AccountAction connection={c} phase={phase} onSignIn={() => void signIn()} onSignOut={() => void signOut()} />
        </span>
      </div>
      {note && (
        <div className="console-conn-note" data-error={!!error}>
          {note}
        </div>
      )}
    </section>
  );
}

function ServerTools({ server, onChanged }: { server: ServerReport; onChanged: () => void }) {
  const usable = server.status === "ready";
  return (
    <div className="console-conn-server">
      <div className="console-conn-server-head">
        <span className="console-conn-server-name">{displayName(server.name)}</span>
        {!usable && (
          <span className="console-conn-server-state">
            {server.status === "needs_setup"
              ? "needs setup"
              : server.status === "unavailable"
                ? "unavailable"
                : "off this session"}
          </span>
        )}
      </div>
      {server.tools.length === 0 ? (
        <div className="console-conn-empty">No tools reported.</div>
      ) : (
        <ul className="console-conn-tools">
          {server.tools.map((tool) => (
            <li key={tool.name} className="console-conn-tool" data-off={!tool.enabled || !tool.on}>
              <div className="console-conn-tool-text">
                <span className="console-conn-tool-name">
                  {tool.name}
                  {!tool.enabled && <span className="console-tools-tool-off">off in config</span>}
                </span>
                <span className="console-conn-tool-desc">{tool.description}</span>
              </div>
              <ToolToggle name={tool.name} on={tool.enabled && tool.on} disabled={!tool.enabled} onChange={onChanged} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ConnectionDetailView({
  name,
  connected,
  onBack,
}: {
  name: string;
  connected: boolean;
  onBack: () => void;
}) {
  const [detail, setDetail] = useState<ConnectionDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    getConnection(name)
      .then((d) => {
        setDetail(d);
        setLoadError(null);
      })
      .catch((e: unknown) => setLoadError(e instanceof Error ? e.message : "Couldn't load this connection."));
  }, [name]);

  useEffect(refresh, [refresh, connected]);

  const { phase, error, signIn, signOut } = useAccountActions(name, refresh);

  const c = detail;
  const toolCount = c ? c.servers.reduce((n, s) => n + s.tools.filter((t) => t.enabled && t.on).length, 0) : 0;
  const note = c && !c.configured ? c.setup_hint : error;

  return (
    <main className="console-main console-main--page">
      <div className="console-page">
        <button type="button" className="console-back" onClick={onBack}>
          ← Connections
        </button>
        {c === null ? (
          <p className="console-page-summary">{loadError ?? "Loading…"}</p>
        ) : (
          <>
            <header className="console-conn-hero">
              <Logo name={c.name} />
              <div className="console-conn-title">
                <h1 className="console-conn-hero-name">{c.label}</h1>
                <span className="console-conn-sub" data-account={c.signed_in && !!c.account}>
                  {phase === "connecting"
                    ? "Finish signing in in the browser tab that just opened."
                    : c.signed_in
                      ? c.account ?? "Signed in"
                      : "Not signed in"}
                </span>
              </div>
              <span className="console-conn-action">
                <AccountAction connection={c} phase={phase} onSignIn={() => void signIn()} onSignOut={() => void signOut()} />
              </span>
            </header>
            {note && (
              <div className="console-conn-note" data-error={!!error}>
                {note}
              </div>
            )}

            <section className="console-conn-section">
              <h2 className="console-conn-group-label">Permissions</h2>
              {c.permissions.length === 0 ? (
                <div className="console-conn-empty">
                  {c.signed_in ? "Nothing recorded for this login." : "Sign in to grant permissions. Each one is listed here afterwards."}
                </div>
              ) : (
                <ul className="console-conn-perms">
                  {c.permissions.map((p) => (
                    <li key={p.scope} className="console-conn-perm">
                      <span className="console-conn-perm-label">{p.label}</span>
                      <span className="console-conn-perm-scope">{p.scope.replace("https://www.googleapis.com/auth/", "")}</span>
                    </li>
                  ))}
                </ul>
              )}
              <p className="console-conn-section-note">
                Granted when you signed in. To take one away, sign out — Mesh asks for all of them together.
              </p>
            </section>

            <section className="console-conn-section">
              <h2 className="console-conn-group-label">Tools</h2>
              <p className="console-conn-section-note console-conn-section-note--lead">
                {toolCount === 0 ? "Nothing is switched on." : `${toolCount} ${toolCount === 1 ? "tool" : "tools"} Mesh can use with this account. Switch one off and the model stops seeing it from the next message.`}
              </p>
              {c.servers.length === 0 ? (
                <div className="console-conn-empty">Mesh is still starting its servers.</div>
              ) : (
                c.servers.map((s) => <ServerTools key={s.name} server={s} onChanged={refresh} />)
              )}
            </section>
          </>
        )}
      </div>
    </main>
  );
}

function initialSelection(): string | null {
  return new URLSearchParams(window.location.search).get("connection");
}

/*
 * Every account Mesh can act as, grouped by whether it's signed in. A
 * sign-in opens the normal browser consent; the tools pick the login up
 * on their next call. Click a card for its permissions and tools.
 */
export function ConnectionsView({ connected }: { connected: boolean }) {
  const [items, setItems] = useState<Connection[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(initialSelection);

  const refresh = useCallback(() => {
    listConnections()
      .then((list) => {
        setItems(list);
        setError(null);
      })
      .catch(() => {
        setItems([]);
        setError("Couldn't reach Mesh. Start the backend to manage connections.");
      });
  }, []);

  useEffect(refresh, [refresh, connected]);

  if (selected) {
    return (
      <ConnectionDetailView
        name={selected}
        connected={connected}
        onBack={() => {
          setSelected(null);
          refresh();
        }}
      />
    );
  }

  const all = items ?? [];
  const signedIn = all.filter((c) => c.signed_in);
  const signedOut = all.filter((c) => !c.signed_in);
  const summary =
    items === null
      ? "Loading…"
      : error
        ? error
        : all.length === 0
          ? "Nothing to connect."
          : signedOut.length === 0
            ? "Everything's signed in."
            : signedIn.length === 0
              ? "Nothing signed in yet. Each sign-in opens in your browser."
              : `${signedIn.length} of ${all.length} signed in`;

  const groups: { label: string; items: Connection[] }[] = [
    { label: "Not connected", items: signedOut },
    { label: "Connected", items: signedIn },
  ].filter((g) => g.items.length > 0);

  return (
    <main className="console-main console-main--page">
      <div className="console-page">
        <header className="console-page-head">
          <span className="console-page-eyebrow">Accounts</span>
          <h1 className="console-page-title">Connections</h1>
          <p className="console-page-summary">{summary}</p>
        </header>
        <div className="console-conn-groups">
          {groups.map((group, g) => (
            <section key={group.label} className="console-conn-group">
              <h2 className="console-conn-group-label">{group.label}</h2>
              <div className="console-conn-list">
                {group.items.map((c, i) => (
                  <ConnectionCard
                    key={c.name}
                    connection={c}
                    index={g * 2 + i}
                    onChanged={refresh}
                    onOpen={() => setSelected(c.name)}
                  />
                ))}
              </div>
            </section>
          ))}
        </div>
      </div>
    </main>
  );
}
