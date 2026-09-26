import { useEffect, useRef, useState } from "react";
import type { MeshState } from "../hooks/useMeshSocket";
import { API } from "./api";

export interface TurnEvent {
  type: "turn";
  session_id: string | null;
  // "screen" = spoken lead is over, written part follows
  event: "delta" | "done" | "tool" | "error" | "screen" | "user";
  text: string;
  // voice replies only
  channel?: "spoken" | "screen";
}

interface StateEvent {
  type: "state";
  state: MeshState;
  text: string | null;
  source?: "voice" | "text";
}

interface SpeechEvent {
  type: "speech";
  // a sentence whose audio just started
  text: string;
}

interface ReviewEvent {
  type: "review_changed";
  counts: { emails: number; artifacts: number };
}

interface ModelEvent {
  type: "model_changed";
  provider: string;
  model: string;
}

// Where the backend is in its startup sequence. It now serves this socket
// while the models are still loading, so the console can connect first and
// show progress instead of failing its first fetch.
export type StartupPhase =
  | "starting"
  | "needs_setup"
  | "downloading"
  | "loading"
  | "ready"
  | "error";

export interface StartupEvent {
  type: "startup";
  phase: StartupPhase;
  detail: string | null;
  progress: number | null;
}

type ServerEvent =
  | TurnEvent
  | StateEvent
  | SpeechEvent
  | ReviewEvent
  | ModelEvent
  | StartupEvent
  | { type: "sessions_changed" };

const WS_URL = API.replace(/^http/, "ws") + "/ws";
const RECONNECT_DELAY_MS = 1500;

// console socket. turn events go to a callback, not state, so tokens don't re-render everything
export function useConsoleSocket(onTurn: (event: TurnEvent) => void) {
  const [state, setState] = useState<MeshState>("idle");
  // Assume the backend is still coming up until it says otherwise; the server
  // replays the current phase on connect, so this resolves immediately when
  // it is already running.
  const [startup, setStartup] = useState<StartupEvent>({
    type: "startup",
    phase: "starting",
    detail: null,
    progress: null,
  });
  const [stateText, setStateText] = useState<string | null>(null);
  const [stateSource, setStateSource] = useState<"voice" | "text">("voice");
  const [spokenText, setSpokenText] = useState<string | null>(null);
  const [sessionsVersion, setSessionsVersion] = useState(0);
  const [reviewCounts, setReviewCounts] = useState({ emails: 0, artifacts: 0 });
  const [reviewVersion, setReviewVersion] = useState(0);
  const [model, setModel] = useState<{ provider: string; model: string } | null>(null);
  const [connected, setConnected] = useState(false);
  const socketRef = useRef<WebSocket | null>(null);
  const onTurnRef = useRef(onTurn);
  onTurnRef.current = onTurn;
  const activeSessionRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let reconnectTimer: ReturnType<typeof setTimeout>;

    function connect() {
      if (cancelled) return;
      const ws = new WebSocket(WS_URL);
      socketRef.current = ws;
      ws.onopen = () => {
        setConnected(true);
        setSessionsVersion((v) => v + 1);
        ws.send(JSON.stringify({ type: "active_session", session_id: activeSessionRef.current }));
      };
      ws.onmessage = (msg) => {
        let parsed: ServerEvent;
        try {
          parsed = JSON.parse(msg.data);
        } catch {
          return;
        }
        if (parsed.type === "state") {
          setState(parsed.state);
          setStateText(parsed.text);
          setStateSource(parsed.source ?? "voice");
          if (parsed.state !== "speaking") setSpokenText(null);
        } else if (parsed.type === "speech") {
          setSpokenText(parsed.text);
        } else if (parsed.type === "turn") {
          onTurnRef.current(parsed);
        } else if (parsed.type === "sessions_changed") {
          setSessionsVersion((v) => v + 1);
        } else if (parsed.type === "review_changed") {
          setReviewCounts(parsed.counts);
          setReviewVersion((v) => v + 1);
        } else if (parsed.type === "model_changed") {
          setModel({ provider: parsed.provider, model: parsed.model });
        } else if (parsed.type === "startup") {
          setStartup(parsed);
        }
      };
      ws.onclose = () => {
        setConnected(false);
        if (!cancelled) reconnectTimer = setTimeout(connect, RECONNECT_DELAY_MS);
      };
      ws.onerror = () => ws.close();
    }

    connect();
    return () => {
      cancelled = true;
      clearTimeout(reconnectTimer);
      socketRef.current?.close();
    };
  }, []);

  function sendCommand(type: "listen_signal" | "stop_speaking" | "cancel_turn") {
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type }));
    }
  }

  const startListening = () => sendCommand("listen_signal");
  const setActiveSession = (id: string | null) => {
    activeSessionRef.current = id;
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: "active_session", session_id: id }));
    }
  };
  const stopSpeaking = () => sendCommand("stop_speaking");
  const cancelTurn = () => sendCommand("cancel_turn");
  // For a backend restart: the last phase heard was from the old process
  // ("ready", or its error), and the new one hasn't connected yet.
  const resetStartup = () =>
    setStartup({ type: "startup", phase: "starting", detail: null, progress: null });

  return {
    startup,
    resetStartup,
    state,
    stateText,
    stateSource,
    spokenText,
    sessionsVersion,
    reviewCounts,
    reviewVersion,
    setReviewCounts,
    model,
    setModel,
    connected,
    startListening,
    stopSpeaking,
    cancelTurn,
    setActiveSession,
  };
}
