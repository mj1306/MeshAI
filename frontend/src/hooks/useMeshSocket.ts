import { useEffect, useRef, useState } from "react";

export type MeshState = "idle" | "listening" | "thinking" | "speaking" | "error";

export interface MeshEvent {
  type: "state";
  state: MeshState;
  text: string | null;
}

const WS_URL = "ws://127.0.0.1:8765/ws";
const RECONNECT_DELAY_MS = 1500;

export function useMeshSocket() {
  const [event, setEvent] = useState<MeshEvent>({
    type: "state",
    state: "idle",
    text: null,
  });
  const [connected, setConnected] = useState(false);
  const socketRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let cancelled = false;
    let reconnectTimer: ReturnType<typeof setTimeout>;

    function connect() {
      if (cancelled) return;
      const ws = new WebSocket(WS_URL);
      socketRef.current = ws;

      ws.onopen = () => setConnected(true);

      ws.onmessage = (msg) => {
        try {
          const parsed = JSON.parse(msg.data) as MeshEvent;
          if (parsed.type === "state") setEvent(parsed);
        } catch {}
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

  function toggleListen() {
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: "listen_signal" }));
    }
  }

  return { ...event, connected, toggleListen };
}
