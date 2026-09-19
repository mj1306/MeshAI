import { getCurrentWindow } from "@tauri-apps/api/window";
import { useHudHandoff } from "./useHudHandoff";

const inTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

export function WindowChrome() {
  const { minimizeToHud } = useHudHandoff();
  if (!inTauri) return null;
  const win = getCurrentWindow();
  return (
    <div className="console-titlebar" data-tauri-drag-region>
      <div className="console-window-controls">
        <button
          type="button"
          className="console-window-control"
          aria-label="Collapse to widget"
          title="Collapse to widget"
          onClick={() => void minimizeToHud()}
        >
          <svg viewBox="0 0 18 18" aria-hidden="true">
            <path d="M4 14 10 8m0 0H6m4 0v4" fill="none" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round" />
            <rect x="10.5" y="3.5" width="4" height="4" rx="1" fill="none" stroke="currentColor" strokeWidth="1.2" />
          </svg>
        </button>
        <button
          type="button"
          className="console-window-control"
          aria-label="Minimize"
          title="Minimize"
          onClick={() => void win.minimize()}
        >
          <svg viewBox="0 0 18 18" aria-hidden="true">
            <path d="M3 9h12" stroke="currentColor" strokeWidth="1.2" />
          </svg>
        </button>
        <button
          type="button"
          className="console-window-control"
          aria-label="Maximize"
          onClick={() => void win.toggleMaximize()}
        >
          <svg viewBox="0 0 18 18" aria-hidden="true">
            <rect x="3.5" y="3.5" width="11" height="11" rx="1" fill="none" stroke="currentColor" strokeWidth="1.2" />
          </svg>
        </button>
        <button
          type="button"
          className="console-window-control console-window-control--close"
          aria-label="Close"
          onClick={() => void win.close()}
        >
          <svg viewBox="0 0 18 18" aria-hidden="true">
            <path d="M4 4l10 10M14 4L4 14" stroke="currentColor" strokeWidth="1.2" />
          </svg>
        </button>
      </div>
    </div>
  );
}
