import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { MeshState } from "../hooks/useMeshSocket";
import { VoiceSphere } from "./VoiceSphere";

// must match VoiceSphere's full centerY
const FULL_SPHERE_CENTER_Y = 0.45;

export type VoicePhase = "entering" | "active" | "exiting";

interface VoiceOverlayProps {
  phase: VoicePhase;
  state: MeshState;
  transcript: string | null;
  spokenText: string | null;
  activity: string | null;
  // where the mini button is; null = fade instead of fly
  origin: DOMRect | null;
  hasScreenAnswer: boolean;
  onEntered: () => void;
  onExited: () => void;
  onStopListening: () => void;
  onStopSpeaking: () => void;
  onCancel: () => void;
  onMinimize: () => void;
}

const STATE_LABEL: Record<MeshState, string> = {
  idle: "",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking",
  error: "Something went wrong",
};

// maps the full sphere onto the mini button
function collapsedTransform(origin: DOMRect | null): string {
  if (!origin) return "scale(0.6)";
  const W = window.innerWidth;
  const H = window.innerHeight;
  // both canvases use the same radius fraction, so this is the exact zoom
  const scale = origin.width / Math.min(W, H);
  const originCx = origin.left + origin.width / 2;
  const originCy = origin.top + origin.height / 2;
  const dx = originCx - W / 2;
  const dy = originCy - H * FULL_SPHERE_CENTER_Y;
  return `translate(${dx}px, ${dy}px) scale(${scale})`;
}

// full-screen voice mode. subtitles only, the full answer goes to the chat
export function VoiceOverlay({
  phase,
  state,
  transcript,
  spokenText,
  activity,
  origin,
  hasScreenAnswer,
  onEntered,
  onExited,
  onStopListening,
  onStopSpeaking,
  onCancel,
  onMinimize,
}: VoiceOverlayProps) {
  const [expanded, setExpanded] = useState(false);
  const sphereRef = useRef<HTMLDivElement>(null);
  const onEnteredRef = useRef(onEntered);
  const onExitedRef = useRef(onExited);
  const onMinimizeRef = useRef(onMinimize);
  onEnteredRef.current = onEntered;
  onExitedRef.current = onExited;
  onMinimizeRef.current = onMinimize;

  useEffect(() => {
    if (phase !== "active") return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onMinimizeRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [phase]);

  // mount collapsed, expand next frame so the transition has a start value
  useLayoutEffect(() => {
    if (phase === "entering") {
      setExpanded(false);
      const id = requestAnimationFrame(() => requestAnimationFrame(() => setExpanded(true)));
      return () => cancelAnimationFrame(id);
    }
    if (phase === "exiting") setExpanded(false);
  }, [phase]);

  // fallback timer for reduced-motion, where no transitionend fires
  useEffect(() => {
    const node = sphereRef.current;
    if (!node) return;
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      if (phase === "entering") onEnteredRef.current();
      if (phase === "exiting") onExitedRef.current();
    };
    const onEnd = (event: TransitionEvent) => {
      if (event.target === node && event.propertyName === "transform") finish();
    };
    node.addEventListener("transitionend", onEnd);
    const timer = setTimeout(finish, 650);
    return () => {
      node.removeEventListener("transitionend", onEnd);
      clearTimeout(timer);
    };
  }, [phase]);

  const sphereStyle = expanded ? undefined : { transform: collapsedTransform(origin) };
  const showCaptions = phase === "active";
  const label = STATE_LABEL[state];

  return (
    <div
      className="console-voice"
      data-phase={phase}
      data-expanded={expanded}
      data-origin={origin !== null}
      onClick={
        phase !== "active"
          ? undefined
          : state === "listening"
            ? onStopListening
            : state === "speaking"
              ? onStopSpeaking
              : state === "thinking"
                ? onCancel
                : undefined
      }
    >
      <div ref={sphereRef} className="console-voice-sphere-wrap" style={sphereStyle}>
        <VoiceSphere state={state} className="console-voice-sphere" />
      </div>

      <button
        type="button"
        className="console-voice-minimize"
        data-visible={showCaptions}
        aria-label="Minimize voice mode"
        title="Minimize (Esc)"
        onClick={(event) => {
          event.stopPropagation();
          onMinimize();
        }}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path
            d="M10 4v6H4M14 20v-6h6M4 10l6-6M20 14l-6 6"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </button>

      <div className="console-voice-caption" data-visible={showCaptions}>
        {label && <div className="console-voice-state">{label}</div>}
        {state === "thinking" && transcript && (
          <div className="console-voice-transcript">{transcript}</div>
        )}
        {state === "thinking" && activity && (
          <div className="console-voice-activity">{activity}</div>
        )}
        {spokenText && (
          <div key={spokenText} className="console-voice-subtitle">
            {spokenText}
          </div>
        )}
        <div className="console-voice-actions">
          {(state === "speaking" || state === "thinking") && (
            <button
              type="button"
              className="console-voice-view console-voice-view--quiet"
              onClick={(event) => {
                event.stopPropagation();
                if (state === "speaking") onStopSpeaking();
                else onCancel();
              }}
            >
              Stop
            </button>
          )}
          {hasScreenAnswer && (
            <button
              type="button"
              className="console-voice-view"
              onClick={(event) => {
                event.stopPropagation();
                onMinimize();
              }}
            >
              View the answer
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
