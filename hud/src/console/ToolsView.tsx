import { useEffect, useState } from "react";
import { getMcpStatus, type ServerReport, type ServerStatus } from "./api";

// display names where the yaml key isn't good enough
const DISPLAY_NAMES: Record<string, string> = {
  system_control: "System control",
  tv: "TV",
  gmail: "Gmail",
  spotify: "Spotify",
  filesystem: "Files",
};

function displayName(name: string): string {
  if (DISPLAY_NAMES[name]) return DISPLAY_NAMES[name];
  const words = name.replace(/[_-]+/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const KIND_LABEL: Record<ServerReport["kind"], string> = {
  mesh: "built in",
  stdio: "third party",
  remote: "remote",
};

const STATUS_LABEL: Record<ServerStatus, string> = {
  ready: "Ready",
  needs_setup: "Needs setup",
  unavailable: "Unavailable",
  off: "Off",
};

function StatusMark({ status, progress }: { status: ServerStatus; progress: number }) {
  const r = 8;
  const c = 2 * Math.PI * r;
  const arc = status === "ready" ? c : status === "needs_setup" ? c * progress : c;
  return (
    <svg className="console-tools-mark" viewBox="0 0 20 20" aria-hidden="true" data-status={status}>
      <circle className="console-tools-mark-track" cx="10" cy="10" r={r} />
      {status !== "off" && (
        <circle
          className="console-tools-mark-arc"
          cx="10"
          cy="10"
          r={r}
          strokeDasharray={`${arc} ${c}`}
          transform="rotate(-90 10 10)"
        />
      )}
      {status === "unavailable" && (
        <line className="console-tools-mark-slash" x1="4.5" y1="15.5" x2="15.5" y2="4.5" />
      )}
    </svg>
  );
}

function ServerSection({ server, index }: { server: ServerReport; index: number }) {
  const [open, setOpen] = useState(true);
  const enabled = server.tools.filter((t) => t.enabled);
  const disabled = server.tools.filter((t) => !t.enabled);
  const met = server.requirements.filter((r) => r.satisfied).length;
  const progress = server.requirements.length ? met / server.requirements.length : 1;
  const attention = server.status === "needs_setup" || server.status === "unavailable";

  const toolsLine =
    server.tools.length === 0
      ? server.status === "off"
        ? "not started"
        : server.status === "unavailable"
          ? "no tools"
          : "no tools"
      : disabled.length
        ? `${enabled.length} of ${server.tools.length} tools on`
        : `${enabled.length} ${enabled.length === 1 ? "tool" : "tools"}`;

  return (
    <section
      className="console-tools-server"
      data-status={server.status}
      data-open={open}
      style={{ animationDelay: `${index * 40}ms` }}
    >
      <button
        type="button"
        className="console-tools-server-head"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="console-tools-server-name">{displayName(server.name)}</span>
        <span className="console-tools-server-meta">
          <span>{toolsLine}</span>
          <span className="console-tools-server-kind">{KIND_LABEL[server.kind]}</span>
        </span>
        <span className="console-tools-status" data-attention={attention}>
          <StatusMark status={server.status} progress={progress} />
          {STATUS_LABEL[server.status]}
        </span>
      </button>

      <div className="console-tools-body">
        <div className="console-tools-body-inner">
          {server.status === "needs_setup" && (
            <ul className="console-tools-reqs">
              {server.requirements.map((req) => (
                <li key={req.label} className="console-tools-req" data-met={req.satisfied}>
                  <span className="console-tools-req-label">{req.label}</span>
                  <span className="console-tools-req-hint">{req.satisfied ? "Done" : req.hint}</span>
                </li>
              ))}
            </ul>
          )}
          {server.status === "unavailable" && server.reason && (
            <div className="console-tools-reason">
              <span className="console-tools-reason-text">{server.reason}</span>
              <span className="console-tools-reason-log">logs/mcp_{server.name}.stderr.log</span>
            </div>
          )}
          {server.status === "off" && server.reason && (
            <div className="console-tools-reason">
              <span className="console-tools-reason-text">{server.reason}</span>
            </div>
          )}
          {server.tools.length > 0 && (
            <ul className="console-tools-list">
              {[...enabled, ...disabled].map((tool) => (
                <li key={tool.name} className="console-tools-tool" data-enabled={tool.enabled}>
                  <span className="console-tools-tool-name">
                    {tool.name}
                    {!tool.enabled && <span className="console-tools-tool-off">off</span>}
                  </span>
                  <span className="console-tools-tool-desc">{tool.description}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}

/*
 * Every available MCP server, it's tools, and
   whether it's configured (usable). 
 * Read top to bottom: what
   needs the user's attention sorts first.
 */
export function ToolsView({ connected }: { connected: boolean }) {
  const [servers, setServers] = useState<ServerReport[] | null>(null);
  const [backendReady, setBackendReady] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getMcpStatus()
      .then((report) => {
        if (cancelled) return;
        setBackendReady(report.ready);
        setServers(report.servers);
        setError(null);
      })
      .catch(() => {
        if (cancelled) return;
        setServers([]);
        setError("Couldn't reach Mesh. Start the backend to see its tools.");
      });
    return () => {
      cancelled = true;
    };
  }, [connected]);

  const order: Record<ServerStatus, number> = { needs_setup: 0, unavailable: 1, ready: 2, off: 3 };
  const sorted = servers ? [...servers].sort((a, b) => order[a.status] - order[b.status]) : [];
  const toolCount = sorted.reduce((n, s) => n + s.tools.filter((t) => t.enabled).length, 0);
  const attention = sorted.filter((s) => s.status === "needs_setup" || s.status === "unavailable").length;

  return (
    <main className="console-main console-main--page">
      <div className="console-page">
        <header className="console-page-head">
          <span className="console-page-eyebrow">MCP</span>
          <h1 className="console-page-title">Tools</h1>
          <p className="console-page-summary">
            {servers === null
              ? "Loading…"
              : error
                ? error
                : !backendReady
                  ? "Mesh is still starting its servers."
                  : `${toolCount} tools across ${sorted.length} servers` +
                    (attention ? ` · ${attention} ${attention === 1 ? "needs" : "need"} attention` : "")}
          </p>
        </header>
        <div className="console-tools">
          {sorted.map((server, i) => (
            <ServerSection key={server.name} server={server} index={i} />
          ))}
        </div>
      </div>
    </main>
  );
}
