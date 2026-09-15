import { useEffect, useRef, useState } from "react";
import type { MeshState } from "../hooks/useMeshSocket";
import { API } from "./api";

export interface TurnEvent {
  type: "turn";
  session_id: string | null;
  // "screen" = spoken lead is over, written part follows
  event: "delta" | "done" | "tool" | "error" | "screen";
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

type ServerEvent = TurnEvent | StateEvent | SpeechEvent | { type: "sessions_changed" };

const WS_URL = API.replace(/^http/, "ws") + "/ws";
const RECONNECT_DELAY_MS = 1500;

// console socket. turn events go to a callback, not state, so tokens don't re-render everything
export function useConsoleSocket(onTurn: (event: TurnEvent) => void) {
  const [state, setState] = useState<MeshState>("idle");
  const [stateText, setStateText] = useState<string | null>(null);
  const [stateSource, setStateSource] = useState<"voice" | "text">("voice");
  const [spokenText, setSpokenText] = useState<string | null>(null);
  const [sessionsVersion, setSessionsVersion] = useState(0);
  const [connected, setConnected] = useState(false);
  const socketRef = useRef<WebSocket | null>(null);
  const onTurnRef = useRef(onTurn);
  onTurnRef.current = onTurn;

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

  function sendCommand(type: "listen_signal" | "stop_speaking") {
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type }));
    }
  }

  const startListening = () => sendCommand("listen_signal");
  const stopSpeaking = () => sendCommand("stop_speaking");

  return {
    state,
    stateText,
    stateSource,
    spokenText,
    sessionsVersion,
    connected,
    startListening,
    stopSpeaking,
  };
}
