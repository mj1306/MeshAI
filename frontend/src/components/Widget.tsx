import { getCurrentWindow } from "@tauri-apps/api/window";
import { useEffect, useState } from "react";
import type { MeshState } from "../hooks/useMeshSocket";
import { useProgressiveText } from "../hooks/useProgressiveText";

interface WidgetProps {
  state: MeshState;
  text: string | null;
  onToggleListen: () => void;
}

const DOT_ANIMATION_CLASS: Record<MeshState, string> = {
  idle: "dot-idle",
  listening: "dot-listening",
  thinking: "dot-thinking",
  speaking: "dot-speaking",
  error: "",
};

const DOT_DELAYS_MS: Record<MeshState, number[]> = {
  idle: [0, 400, 800],
  listening: [0, 120, 240],
  thinking: [0, 150, 300],
  speaking: [0, 200, 400],
  error: [0, 0, 0],
};

function NetworkMark() {
  return (
    <svg
      className="relative z-10 h-[18px] w-[18px] shrink-0 opacity-90"
      viewBox="0 0 20 20"
      fill="none"
      aria-hidden="true"
    >
      <circle cx="10" cy="4.5" r="1.7" fill="white" />
      <circle cx="4.3" cy="15" r="1.7" fill="white" />
      <circle cx="15.7" cy="15" r="1.7" fill="white" />
      <path
        d="M10 4.5 L4.3 15 M10 4.5 L15.7 15 M4.3 15 L15.7 15"
        stroke="white"
        strokeOpacity="0.55"
        strokeWidth="1"
      />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
      <path
        d="M1.5 1.5L8.5 8.5M8.5 1.5L1.5 8.5"
        stroke="white"
        strokeWidth="1.4"
        strokeLinecap="round"
      />
    </svg>
  );
}

function Chevron({ expanded }: { expanded: boolean }) {
  return (
    <svg
      width="12"
      height="12"
      viewBox="0 0 12 12"
      fill="none"
      className="transition-transform duration-300 ease-[cubic-bezier(0.34,1.15,0.4,1)]"
      style={{ transform: expanded ? "rotate(180deg)" : "rotate(0deg)" }}
    >
      <path
        d="M3 4.5L6 7.5L9 4.5"
        stroke="white"
        strokeWidth="1.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function Widget({ state, text, onToggleListen }: WidgetProps) {
  const [expanded, setExpanded] = useState(false);
  const { partial, done } = useProgressiveText(text);

  useEffect(() => {
    setExpanded(false);
  }, [state]);

  const hasText = partial.length > 0;
  const previewLabel = hasText ? partial + (done ? "" : " …") : "";
  const dotColor = state === "listening" ? "bg-system-orange" : "bg-widget-content";
  const canToggleListen = state === "idle" || state === "listening";

  return (
    <div
      className="relative flex flex-col overflow-hidden rounded-[20px] bg-widget-ink shadow-[0_1px_2px_rgba(0,0,0,0.06),0_12px_28px_-8px_rgba(0,0,0,0.22)] transition-[width,border-radius] duration-[460ms] ease-[cubic-bezier(0.34,1.15,0.4,1)]"
      style={{ width: hasText ? 300 : 220 }}
    >
      <div className="relative flex h-11 flex-none items-center gap-2.5 pl-4 pr-2.5">
        <div data-tauri-drag-region className="absolute inset-0 cursor-grab" />

        <span className="relative z-10 flex-none text-sm font-bold tracking-tight text-widget-content">
          Mesh
        </span>

        <button
          type="button"
          onClick={onToggleListen}
          disabled={!canToggleListen}
          aria-label={state === "listening" ? "Stop listening" : "Start listening"}
          className={`relative z-10 flex h-4 flex-1 items-center gap-1 rounded pl-0.5 -ml-0.5 transition-colors duration-150 ${
            canToggleListen ? "cursor-pointer hover:bg-white/8" : "cursor-default"
          }`}
        >
          {DOT_DELAYS_MS[state].map((delayMs, i) => (
            <span
              key={i}
              className={`h-1.5 w-1.5 rounded-full ${dotColor} ${DOT_ANIMATION_CLASS[state]}`}
              style={{ animationDelay: `${delayMs}ms` }}
            />
          ))}
        </button>

        <NetworkMark />

        <button
          type="button"
          onClick={() => setExpanded((e) => !e)}
          aria-label="Show full text"
          aria-expanded={expanded}
          disabled={!hasText}
          className={`relative z-10 grid h-[22px] w-[22px] flex-none place-items-center rounded-md transition-all duration-200 ${
            hasText ? "pointer-events-auto scale-100 opacity-100 hover:bg-white/8" : "pointer-events-none scale-80 opacity-0"
          }`}
        >
          <Chevron expanded={expanded} />
        </button>

        <button
          type="button"
          onClick={() => void getCurrentWindow().close()}
          aria-label="Quit Mesh"
          className="relative z-10 grid h-[22px] w-[22px] flex-none place-items-center rounded-md opacity-40 transition-all duration-150 hover:bg-white/8 hover:opacity-100"
        >
          <CloseIcon />
        </button>
      </div>

      <div
        data-tauri-drag-region
        className="grid cursor-grab transition-[grid-template-rows] duration-300 ease-in-out"
        style={{ gridTemplateRows: hasText && !expanded ? "1fr" : "0fr" }}
      >
        <div className="overflow-hidden">
          <div className="truncate px-4 pb-3 font-mono text-[11px] text-widget-content-faint">
            {previewLabel}
          </div>
        </div>
      </div>

      <div
        className="grid transition-[grid-template-rows] duration-[340ms] ease-[cubic-bezier(0.34,1,0.4,1)]"
        style={{ gridTemplateRows: expanded ? "1fr" : "0fr" }}
      >
        <div className="overflow-hidden">
          <div className="mesh-scroll max-h-[140px] overflow-y-auto px-4 py-3 font-mono text-xs leading-relaxed text-widget-content-dim">
            {previewLabel}
          </div>
        </div>
      </div>
    </div>
  );
}
