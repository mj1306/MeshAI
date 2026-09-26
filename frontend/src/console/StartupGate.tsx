import type { StartupEvent } from "./useConsoleSocket";

/**
 * Covers the console until the backend can actually take a turn.
 *
 * A packaged first run spends a while here: the voice and speech models
 * (~800MB at the default Whisper size) are downloaded on first launch rather
 * than shipped in the installer. Without
 * this the window renders as a normal, fully interactive console whose every
 * request fails.
 */
export function StartupGate({
  startup,
  onOpenSettings,
  logPath,
  onRestart,
}: {
  startup: StartupEvent;
  onOpenSettings: () => void;
  // Set when the packaged backend process has exited (see useBackendProcess).
  logPath?: string;
  onRestart?: () => void;
}) {
  if (startup.phase === "ready") return null;

  const { phase, detail, progress } = startup;

  const title =
    phase === "needs_setup"
      ? "Add an API key to get started"
      : phase === "error"
        ? "Mesh couldn't start"
        : phase === "downloading"
          ? `Downloading the ${detail ?? "models"}`
          : "Starting Mesh";

  const body =
    phase === "needs_setup"
      ? `Mesh needs ${detail ?? "an API key"} before it can answer anything. Add it in Settings and this will continue on its own.`
      : phase === "error"
        ? (detail ?? "Something went wrong during startup. See the logs for details.")
        : phase === "downloading"
          ? "This happens once. The models are kept for next time."
          : detail
            ? `Loading ${detail}…`
            : "One moment…";

  return (
    <div className="startup-gate">
      <div className="startup-gate__panel">
        <h2 className="startup-gate__title">{title}</h2>
        <p className="startup-gate__body">{body}</p>

        {phase === "downloading" && (
          <div
            className="startup-gate__bar"
            role="progressbar"
            aria-valuenow={progress ?? undefined}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label={`Downloading ${detail ?? "models"}`}
          >
            <div
              className="startup-gate__fill"
              style={{ width: `${progress ?? 0}%` }}
            />
          </div>
        )}

        {phase === "needs_setup" && (
          <button type="button" className="startup-gate__action" onClick={onOpenSettings}>
            Open Settings
          </button>
        )}

        {phase === "error" && logPath && (
          <p className="startup-gate__log">
            Details are in <span className="startup-gate__path">{logPath}</span>
          </p>
        )}

        {phase === "error" && onRestart && (
          <button type="button" className="startup-gate__action" onClick={onRestart}>
            Restart Mesh
          </button>
        )}

        {(phase === "starting" || phase === "loading") && (
          <div className="startup-gate__bar startup-gate__bar--indeterminate">
            <div className="startup-gate__fill" />
          </div>
        )}
      </div>
    </div>
  );
}
