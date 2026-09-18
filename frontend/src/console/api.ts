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

export interface DeletedSessionSummary extends SessionSummary {
  deleted_at: string;
  purge_after: string;
  retention_days: number;
}

export interface Attachment {
  id: string;
  name: string;
  mime: string;
  size: number;
  kind: "image" | "pdf" | "text";
}

export interface StoredMessage {
  role: "user" | "assistant";
  text: string;
  created_at: string;
  attachments: Attachment[];
}

export function uploadUrl(id: string): string {
  return `${API}/api/uploads/${id}`;
}

export async function uploadFile(file: File): Promise<Attachment> {
  const res = await fetch(`${API}/api/uploads?name=${encodeURIComponent(file.name)}`, {
    method: "POST",
    headers: { "Content-Type": file.type || "application/octet-stream" },
    body: file,
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail ?? `upload failed: ${res.status}`);
  }
  return res.json();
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
  const res = await fetch(`${API}/api/sessions/${sessionId}`, { method: "DELETE" });
  if (!res.ok && res.status !== 404) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail ?? `delete failed: ${res.status}`);
  }
}

export async function listDeletedSessions(): Promise<{
  retention_days: number;
  sessions: DeletedSessionSummary[];
}> {
  return json(await fetch(`${API}/api/sessions/deleted`), "deleted sessions");
}

export async function restoreDeletedSessions(ids: string[]): Promise<{
  restored: string[];
  missing: string[];
  expired: string[];
  not_deleted: string[];
  retention_days: number;
}> {
  return json(
    await fetch(`${API}/api/sessions/deleted/restore`, {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ ids }),
    }),
    "restore sessions",
  );
}

export async function purgeDeletedSessions(ids: string[]): Promise<{
  purged: string[];
  skipped: string[];
}> {
  return json(
    await fetch(`${API}/api/sessions/deleted/purge`, {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ ids }),
    }),
    "purge sessions",
  );
}

export type ServerStatus = "ready" | "needs_setup" | "unavailable" | "off";

export interface ServerTool {
  name: string;
  description: string;
  // false = server has it but config leaves it out
  enabled: boolean;
  // the user's switch; the model only sees a tool when both are true
  on: boolean;
}

export async function setToolEnabled(name: string, enabled: boolean): Promise<void> {
  await json(
    await fetch(`${API}/api/tools/${encodeURIComponent(name)}`, {
      method: "PATCH",
      headers: JSON_HEADERS,
      body: JSON.stringify({ enabled }),
    }),
    "tool",
  );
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

export interface ModelChoice {
  provider: string;
  model: string;
}

export interface ProviderModels {
  name: string;
  label: string;
  configured: boolean;
  models: { id: string; label: string }[];
}

export async function getModels(): Promise<{ current: ModelChoice | null; providers: ProviderModels[] }> {
  return json(await fetch(`${API}/api/models`), "models");
}

export async function selectModel(choice: ModelChoice): Promise<ModelChoice> {
  return json(
    await fetch(`${API}/api/model`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify(choice) }),
    "model",
  );
}

export interface Connection {
  name: string;
  label: string;
  services: string[];
  configured: boolean;
  signed_in: boolean;
  account: string | null;
  setup_hint: string;
}

export async function listConnections(): Promise<Connection[]> {
  return json(await fetch(`${API}/api/connections`), "connections");
}

export interface ConnectionDetail extends Connection {
  permissions: { scope: string; label: string }[];
  servers: ServerReport[];
}

export async function getConnection(name: string): Promise<ConnectionDetail> {
  return json(await fetch(`${API}/api/connections/${name}`), "connection");
}

// opens the browser and resolves once the sign-in finishes (or fails)
export async function connectAccount(name: string): Promise<{ account: string | null }> {
  return json(await fetch(`${API}/api/connections/${name}/connect`, { method: "POST" }), "sign in");
}

export async function disconnectAccount(name: string): Promise<void> {
  await json(await fetch(`${API}/api/connections/${name}/disconnect`, { method: "POST" }), "sign out");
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
  attachments: string[] = [],
): Promise<{ session_id: string; text: string }> {
  const res = await fetch(`${API}/api/turn`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, session_id: sessionId, attachments }),
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail ?? `turn failed: ${res.status}`);
  }
  return res.json();
}


export type ProposalStatus = "proposed" | "approved" | "discarded" | "superseded";

export interface Proposal {
  id: string;
  seq: number;
  session_id: string | null;
  status: ProposalStatus;
  to: string;
  subject: string;
  body: string;
  note: string;
  attachments: string[];
  result: { message: string; ok: boolean } | null;
  supersedes: string | null;
  created_at: string;
  updated_at: string;
}

export type ArtifactKind = "document" | "note";
export type ArtifactStatus = "proposed" | "approved" | "discarded";

export interface ArtifactMeta {
  id: string;
  seq: number;
  session_id: string | null;
  kind: ArtifactKind;
  status: ArtifactStatus;
  title: string;
  filename: string;
  note: string;
  parent_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ArtifactFull extends ArtifactMeta {
  content: string;
  parent: (ArtifactMeta & { content: string }) | null;
  is_tex: boolean;
  pdf_ready: boolean;
}

export interface ReviewCounts {
  emails: number;
  artifacts: number;
}

async function json<T>(res: Response, what: string): Promise<T> {
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail ?? `${what}: ${res.status}`);
  }
  return res.json();
}

const JSON_HEADERS = { "Content-Type": "application/json" };

export async function getReview(): Promise<{ counts: ReviewCounts; proposals: Proposal[]; artifacts: ArtifactMeta[] }> {
  return json(await fetch(`${API}/api/review`), "review");
}

export type ProposalEdit = Partial<Pick<Proposal, "to" | "subject" | "body" | "note" | "attachments">>;

export async function editProposal(id: string, edit: ProposalEdit): Promise<Proposal> {
  return json(await fetch(`${API}/api/review/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(edit) }), "edit");
}

export async function approveProposal(id: string, edit: ProposalEdit): Promise<Proposal> {
  return json(await fetch(`${API}/api/review/${id}/approve`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(edit) }), "approve");
}

export async function discardProposal(id: string): Promise<Proposal> {
  return json(await fetch(`${API}/api/review/${id}/discard`, { method: "POST" }), "discard");
}

export async function reviseProposal(id: string, note: string): Promise<{ text: string }> {
  return json(await fetch(`${API}/api/review/${id}/revise`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ note }) }), "revise");
}

export async function getArtifact(id: string): Promise<ArtifactFull> {
  return json(await fetch(`${API}/api/artifacts/${id}`), "artifact");
}

export async function createArtifact(a: { kind: ArtifactKind; title: string; filename: string; content: string; note?: string }): Promise<ArtifactMeta> {
  return json(await fetch(`${API}/api/artifacts`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(a) }), "create artifact");
}

export async function editArtifact(id: string, edit: { title?: string; content?: string; note?: string }): Promise<ArtifactMeta> {
  return json(await fetch(`${API}/api/artifacts/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(edit) }), "edit artifact");
}

export async function setArtifactStatus(id: string, action: "approve" | "discard"): Promise<ArtifactMeta> {
  return json(await fetch(`${API}/api/artifacts/${id}/${action}`, { method: "POST" }), action);
}

export async function deleteProposal(id: string): Promise<void> {
  await json(await fetch(`${API}/api/review/${id}`, { method: "DELETE" }), "delete");
}

export async function deleteArtifact(id: string): Promise<void> {
  await json(await fetch(`${API}/api/artifacts/${id}`, { method: "DELETE" }), "delete");
}

export async function wipeAllData(): Promise<void> {
  await json(await fetch(`${API}/api/data/wipe`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ confirm: "DELETE" }) }), "wipe");
}

export interface SkillMeta {
  name: string;
  description: string;
  body: string;
  source: "builtin" | "user";
  path: string;
}

export async function listSkills(): Promise<SkillMeta[]> {
  return json(await fetch(`${API}/api/skills`), "skills");
}

export async function getSkill(name: string): Promise<{ name: string; content: string }> {
  return json(await fetch(`${API}/api/skills/${encodeURIComponent(name)}`), "skill");
}

export async function saveSkill(name: string, content: string): Promise<SkillMeta> {
  return json(await fetch(`${API}/api/skills/${encodeURIComponent(name)}`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ content }) }), "save skill");
}

export async function deleteSkill(name: string): Promise<void> {
  await json(await fetch(`${API}/api/skills/${encodeURIComponent(name)}`, { method: "DELETE" }), "delete skill");
}

export function artifactDownloadUrl(id: string): string {
  return `${API}/api/artifacts/${id}/download`;
}

export function artifactPdfUrl(id: string): string {
  return `${API}/api/artifacts/${id}/pdf`;
}

export interface Me {
  signed_in: boolean;
  user_id: string | null;
  username: string | null;
  display_name: string | null;
  email: string | null;
  picture_url: string | null;
  auth_provider: "password" | "google" | null;
}

const TOKEN_KEY = "mesh_auth_token";

export function getAuthToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setAuthToken(token: string | null): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    // private mode / blocked storage — session won't persist across reloads
  }
}

function authHeaders(): HeadersInit {
  const token = getAuthToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function getMe(): Promise<Me> {
  const res = await fetch(`${API}/api/me`, { headers: authHeaders() });
  if (!res.ok) throw new Error(`me: ${res.status}`);
  return res.json();
}

export async function getAuthProviders(): Promise<{ password: boolean; google: boolean }> {
  const res = await fetch(`${API}/api/auth/providers`);
  if (!res.ok) throw new Error(`providers: ${res.status}`);
  return res.json();
}

export async function registerAccount(
  username: string,
  password: string,
  displayName: string,
): Promise<Me> {
  const res = await fetch(`${API}/api/auth/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username,
      password,
      display_name: displayName,
    }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body.detail ?? `register failed: ${res.status}`);
  }
  setAuthToken(body.token ?? null);
  return body.me as Me;
}

export async function loginAccount(username: string, password: string): Promise<Me> {
  const res = await fetch(`${API}/api/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body.detail ?? `login failed: ${res.status}`);
  }
  setAuthToken(body.token ?? null);
  return body.me as Me;
}

export async function loginWithGoogle(): Promise<Me> {
  const res = await fetch(`${API}/api/auth/google`, { method: "POST" });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body.detail ?? `Google sign-in failed: ${res.status}`);
  }
  setAuthToken(body.token ?? null);
  return body.me as Me;
}

export async function logoutMe(): Promise<Me> {
  const res = await fetch(`${API}/api/auth/logout`, {
    method: "POST",
    headers: authHeaders(),
  });
  const body = await res.json().catch(() => ({}));
  setAuthToken(null);
  if (!res.ok) {
    throw new Error(body.detail ?? `logout failed: ${res.status}`);
  }
  return body.me as Me;
}
