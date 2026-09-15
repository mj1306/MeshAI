// ?api=http://host:port overrides the backend address
export const API =
  new URLSearchParams(window.location.search).get("api") ?? "http://127.0.0.1:8765";

export interface SessionSummary {
  id: string;
  source: "voice" | "text";
  title: string;
  started_at: string;
  updated_at: string;
  ended_at: string | null;
  message_count: number;
}

export interface StoredMessage {
  role: "user" | "assistant";
  text: string;
  created_at: string;
}

export async function listSessions(): Promise<SessionSummary[]> {
  const res = await fetch(`${API}/api/sessions`);
  if (!res.ok) throw new Error(`sessions: ${res.status}`);
  return res.json();
}

export async function getMessages(sessionId: string): Promise<StoredMessage[]> {
  const res = await fetch(`${API}/api/sessions/${sessionId}/messages`);
  if (!res.ok) throw new Error(`messages: ${res.status}`);
  return res.json();
}

export async function deleteSession(sessionId: string): Promise<void> {
  await fetch(`${API}/api/sessions/${sessionId}`, { method: "DELETE" });
}

export type ServerStatus = "ready" | "needs_setup" | "unavailable" | "off";

export interface ServerTool {
  name: string;
  description: string;
  // false = server has it but config leaves it out
  enabled: boolean;
}

export interface ServerRequirement {
  label: string;
  satisfied: boolean;
  hint: string;
}

export interface ServerReport {
  name: string;
  kind: "mesh" | "stdio" | "remote";
  status: ServerStatus;
  reason: string | null;
  requirements: ServerRequirement[];
  tools: ServerTool[];
}

export async function getMcpStatus(): Promise<{ ready: boolean; servers: ServerReport[] }> {
  const res = await fetch(`${API}/api/mcp`);
  if (!res.ok) throw new Error(`mcp: ${res.status}`);
  return res.json();
}

// one typed turn. streams over the socket, resolves with the final text + session id
export async function sendTurn(
  text: string,
  sessionId: string | null,
): Promise<{ session_id: string; text: string }> {
  const res = await fetch(`${API}/api/turn`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, session_id: sessionId }),
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail ?? `turn failed: ${res.status}`);
  }
  return res.json();
}
