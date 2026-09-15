import { useCallback, useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import "./console.css";
import sidebarIcon from "../assets/icons/sidebar.svg";
import insightsIcon from "../assets/icons/insights.svg";
import bookIcon from "../assets/icons/book.svg";
import userIcon from "../assets/icons/user.svg";
import settingsIcon from "../assets/icons/settings.svg";
import { getMessages, listSessions, sendTurn, type SessionSummary } from "./api";
import { useConsoleSocket, type TurnEvent } from "./useConsoleSocket";
import { ChatView, type ChatMessage } from "./ChatView";
import { VoiceOverlay, type VoicePhase } from "./VoiceOverlay";
import { VoiceSphere } from "./VoiceSphere";
import { ToolsView } from "./ToolsView";
import { useSidebar } from "./useSidebar";

// sidebar + default state = Figma "UI/Default" (17:16)

// mcp is built, the rest are blank for now
type View = "chat" | "connections" | "mcp" | "insights" | "logs" | "settings";

const QUICK_ACCESS: { label: string; view: View }[] = [
  { label: "Chat", view: "chat" },
  { label: "Connections", view: "connections" },
  { label: "MCP", view: "mcp" },
];
const USER_NAME = "Mathew Joseph";

// ?page=mcp etc
function initialView(): View {
  const page = new URLSearchParams(window.location.search).get("page");
  const known: View[] = ["chat", "connections", "mcp", "insights", "logs", "settings"];
  return known.includes(page as View) ? (page as View) : "chat";
}

// backend goes idle for a few ms between turns of one conversation, don't close on that
const VOICE_EXIT_DELAY_MS = 900;

function greetingFor(name: string, hour = new Date().getHours()): string {
  const first = name.split(" ")[0];
  if (hour < 5) return `Still up, ${first}?`;
  if (hour < 12) return `Good morning, ${first}`;
  if (hour < 17) return `Good afternoon, ${first}`;
  return `Good evening, ${first}`;
}

interface InputRowProps {
  draft: string;
  onDraft: (value: string) => void;
  onSend: () => void;
  onVoice: () => void;
  busy: boolean;
  hero: boolean;
  voiceState: Parameters<typeof VoiceSphere>[0]["state"];
  voiceButtonRef: React.RefObject<HTMLButtonElement | null>;
  voiceHidden: boolean;
}

// pill + send + the voice button. typing disables voice, empty box disables send
function InputRow({
  draft,
  onDraft,
  onSend,
  onVoice,
  busy,
  hero,
  voiceState,
  voiceButtonRef,
  voiceHidden,
}: InputRowProps) {
  const hasText = draft.trim().length > 0;

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      onSend();
    }
  }

  return (
    <div className={`console-input-dock${hero ? " console-input-dock--hero" : ""}`}>
      <div className="console-input-shell">
        <textarea
          className={`console-input${hero ? "" : " console-input--docked"}`}
          data-node-id={hero ? "19:71" : undefined}
          placeholder={hero ? "What’s on your mind?" : "Ask a follow-up…"}
          value={draft}
          onChange={(event) => onDraft(event.target.value)}
          onKeyDown={onKeyDown}
          spellCheck={false}
          disabled={busy}
          autoFocus={hero}
        />
        <button
          type="button"
          className="console-send"
          aria-label="Send"
          disabled={busy || !hasText}
          onClick={onSend}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 19V5m0 0-6 6m6-6 6 6" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      </div>
      <button
        ref={voiceButtonRef}
        type="button"
        className="console-voice-button"
        aria-label="Talk to Mesh"
        title={hasText ? "Clear the message to use voice" : "Talk to Mesh"}
        disabled={busy || hasText}
        data-hidden={voiceHidden}
        onClick={onVoice}
      >
        <VoiceSphere detail="mini" state={voiceState} className="console-voice-button-sphere" />
      </button>
    </div>
  );
}

export function ConsoleView() {
  const [view, setView] = useState<View>(initialView);
  const sidebar = useSidebar();
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [activity, setActivity] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [voicePhase, setVoicePhase] = useState<VoicePhase | "off">("off");
  const [voiceOrigin, setVoiceOrigin] = useState<DOMRect | null>(null);
  const [voiceTranscript, setVoiceTranscript] = useState<string | null>(null);
  const [voiceActivity, setVoiceActivity] = useState<string | null>(null);
  // sphere minimized while the conversation is still going
  const [voiceMinimized, setVoiceMinimized] = useState(false);
  // current reply has an on-screen part
  const [voiceHasScreen, setVoiceHasScreen] = useState(false);
  const voiceButtonRef = useRef<HTMLButtonElement | null>(null);
  const voicePhaseRef = useRef<VoicePhase | "off">("off");
  voicePhaseRef.current = voicePhase;
  const voiceMinimizedRef = useRef(false);
  voiceMinimizedRef.current = voiceMinimized;
  // session id of the current voice conversation
  const voiceSessionRef = useRef<string | null>(null);
  // full text of the voice reply so far, in case the chat joins mid-stream
  const voiceDraftRef = useRef("");
  // session to open once the sphere has closed
  const voiceLandRef = useRef<string | null>(null);
  // sphere coming back, not a new conversation
  const voiceReturningRef = useRef(false);
  const originWindowRef = useRef<{ w: number; h: number } | null>(null);

  // new chat: adopt the first session id the server sends
  const activeRef = useRef<string | null>(null);
  const adoptNextRef = useRef(false);

  const onTurn = useCallback((event: TurnEvent) => {
    const sid = event.session_id;
    const voiceUp = voicePhaseRef.current !== "off" || voiceMinimizedRef.current;

    if (voiceUp && sid && sid !== activeRef.current && voiceSessionRef.current === null) {
      voiceSessionRef.current = sid;
    }
    const fromVoice = sid !== null && sid === voiceSessionRef.current;

    if (fromVoice) {
      if (event.event === "tool") setVoiceActivity(`Using ${event.text}…`);
      else setVoiceActivity(null);
      if (event.event === "delta") voiceDraftRef.current += event.text;
      if (event.event === "screen") {
        voiceDraftRef.current = voiceDraftRef.current.trimEnd() + "\n\n";
        setVoiceHasScreen(true);
      }
      if (event.event === "done" || event.event === "error") voiceDraftRef.current = "";
      // sphere is up, subtitles handle it
      if (sid !== activeRef.current) return;
    } else if (sid !== activeRef.current) {
      if (!adoptNextRef.current || !sid) return;
      activeRef.current = sid;
      adoptNextRef.current = false;
      setActiveSessionId(sid);
    }

    if (event.event === "screen") return;
    if (event.event === "tool") {
      setActivity(`Using ${event.text}…`);
      return;
    }
    if (event.event === "error") {
      setActivity(null);
      setMessages((prev) => [...prev, { role: "assistant", text: event.text, error: true }]);
      return;
    }
    setActivity(null);
    const draft = fromVoice && event.event === "delta" ? voiceDraftRef.current : null;
    setMessages((prev) => {
      const last = prev[prev.length - 1];
      if (last?.role === "assistant" && last.pending) {
        const updated = [...prev];
        updated[updated.length - 1] =
          event.event === "done"
            ? { role: "assistant", text: event.text }
            : { role: "assistant", text: draft ?? last.text + event.text, pending: true };
        return updated;
      }
      return [
        ...prev,
        { role: "assistant", text: draft ?? event.text, pending: event.event !== "done" },
      ];
    });
  }, []);

  const {
    state,
    stateText,
    stateSource,
    spokenText,
    sessionsVersion,
    connected,
    startListening,
    stopSpeaking,
  } = useConsoleSocket(onTurn);

  useEffect(() => {
    listSessions().then(setSessions).catch(() => setSessions([]));
  }, [sessionsVersion]);

  const openSession = useCallback(async (id: string) => {
    setView("chat");
    activeRef.current = id;
    adoptNextRef.current = false;
    setActiveSessionId(id);
    setActivity(null);
    let stored: ChatMessage[] = [];
    try {
      stored = (await getMessages(id)).map((m) => ({ role: m.role, text: m.text }));
    } catch {
      stored = [];
    }
    // joined a voice reply mid-stream
    if (id === voiceSessionRef.current && voiceDraftRef.current) {
      stored = [...stored, { role: "assistant", text: voiceDraftRef.current, pending: true }];
    }
    setMessages(stored);
  }, []);

  // ---- voice mode ----
  const voiceBackendActive = state !== "idle" && state !== "error" && stateSource === "voice";

  const measureVoiceOrigin = useCallback(() => {
    const button = voiceButtonRef.current;
    const rect = button?.getBoundingClientRect() ?? null;
    // size from layout so the hover scale doesn't skew the zoom
    const size = button?.offsetWidth ?? 0;
    return rect && size > 0
      ? new DOMRect(rect.left + rect.width / 2 - size / 2, rect.top + rect.height / 2 - size / 2, size, size)
      : null;
  }, []);

  const leaveVoice = useCallback(() => {
    // window resized, the saved button position is stale: fade instead
    const same =
      originWindowRef.current &&
      originWindowRef.current.w === window.innerWidth &&
      originWindowRef.current.h === window.innerHeight;
    if (!same) setVoiceOrigin(null);
    setVoicePhase("exiting");
  }, []);

  useEffect(() => {
    if (voiceBackendActive) {
      if (voiceMinimized) return;
      if (voicePhase === "off" || voicePhase === "exiting") {
        // measure before the sidebar collapses
        setVoiceOrigin(measureVoiceOrigin());
        originWindowRef.current = { w: window.innerWidth, h: window.innerHeight };
        if (!voiceReturningRef.current) {
          voiceSessionRef.current = null;
          voiceDraftRef.current = "";
          setVoiceHasScreen(false);
        }
        voiceReturningRef.current = false;
        setVoiceTranscript(null);
        setVoiceActivity(null);
        setVoicePhase("entering");
      }
      return;
    }
    // idle: close only if it stays idle
    if (voicePhase === "exiting" || (voicePhase === "off" && !voiceMinimized)) return;
    const timer = setTimeout(() => {
      if (voicePhaseRef.current !== "off") {
        voiceLandRef.current = voiceSessionRef.current;
        leaveVoice();
      }
      setVoiceMinimized(false);
      voiceSessionRef.current = null;
      voiceDraftRef.current = "";
      setVoiceHasScreen(false);
    }, VOICE_EXIT_DELAY_MS);
    return () => clearTimeout(timer);
  }, [voiceBackendActive, voicePhase, voiceMinimized, measureVoiceOrigin, leaveVoice]);

  const minimizeVoice = useCallback(() => {
    if (voicePhaseRef.current !== "active") return;
    setVoiceMinimized(true);
    leaveVoice();
    const id = voiceSessionRef.current;
    if (id) void openSession(id);
  }, [leaveVoice, openSession]);

  const expandVoice = useCallback(() => {
    voiceReturningRef.current = true;
    setVoiceMinimized(false);
  }, []);

  // first "thinking" text is the transcript, later ones are tool notes
  useEffect(() => {
    if (state === "listening") {
      setVoiceTranscript(null);
      setVoiceActivity(null);
    } else if (state === "thinking" && stateText && !stateText.startsWith("Using ")) {
      setVoiceTranscript(stateText);
    }
  }, [state, stateText]);

  const onVoiceEntered = useCallback(() => setVoicePhase("active"), []);
  const onVoiceExited = useCallback(() => {
    setVoicePhase("off");
    const id = voiceLandRef.current;
    voiceLandRef.current = null;
    if (id) void openSession(id);
  }, [openSession]);

  // ---- typed turns ----
  function newChat() {
    setView("chat");
    activeRef.current = null;
    adoptNextRef.current = false;
    setActiveSessionId(null);
    setMessages([]);
    setActivity(null);
    setDraft("");
  }

  async function send() {
    const text = draft.trim();
    if (!text || busy) return;
    setDraft("");
    setBusy(true);
    setActivity("Thinking…");
    setMessages((prev) => [...prev, { role: "user", text }]);
    if (activeRef.current === null) adoptNextRef.current = true;
    try {
      const result = await sendTurn(text, activeRef.current);
      activeRef.current = result.session_id;
      adoptNextRef.current = false;
      setActiveSessionId(result.session_id);
      setMessages((prev) => {
        const last = prev[prev.length - 1];
        if (last?.role === "assistant" && last.text === result.text && !last.pending) return prev;
        if (last?.role === "assistant") {
          const updated = [...prev];
          updated[updated.length - 1] = { role: "assistant", text: result.text };
          return updated;
        }
        return [...prev, { role: "assistant", text: result.text }];
      });
    } catch (error) {
      // TypeError = fetch never reached the server
      const text =
        error instanceof TypeError
          ? "Couldn't reach Mesh. Make sure the backend is running, then send again."
          : error instanceof Error
            ? error.message
            : "Something went wrong.";
      setMessages((prev) => [...prev, { role: "assistant", text, error: true }]);
    } finally {
      setActivity(null);
      setBusy(false);
    }
  }

  const inVoice = voicePhase !== "off";
  const inChat = messages.length > 0 || activeSessionId !== null;
  const voiceAside = voiceMinimized && voiceBackendActive && !inVoice;
  const inputRow = (hero: boolean) => (
    <InputRow
      draft={draft}
      onDraft={setDraft}
      onSend={() => void send()}
      onVoice={voiceAside ? expandVoice : startListening}
      busy={busy}
      hero={hero}
      voiceState={state}
      voiceButtonRef={voiceButtonRef}
      voiceHidden={inVoice}
    />
  );
  const voiceBar = voiceAside && (
    <div className="console-voice-bar" role="status">
      <span className="console-voice-bar-dot" data-state={state} />
      <span className="console-voice-bar-text">
        {state === "speaking"
          ? "Mesh is speaking"
          : state === "listening"
            ? "Listening for a follow-up"
            : "Thinking"}
      </span>
      {state === "speaking" && (
        <button type="button" className="console-voice-bar-action" onClick={stopSpeaking}>
          Stop
        </button>
      )}
      <button type="button" className="console-voice-bar-action" onClick={expandVoice}>
        Show sphere
      </button>
    </div>
  );

  const sidebarShown = sidebar.open && !inVoice;
  const blankPage = <main className="console-main console-main--blank" data-view={view} />;

  return (
    <div
      className="console"
      data-node-id="17:16"
      data-voice={inVoice}
      data-resizing={sidebar.dragging}
      style={{ "--sidebar-w": `calc(${sidebar.widthU} * var(--u))` } as React.CSSProperties}
    >
      <aside
        className={`console-sidebar${sidebarShown ? "" : " console-sidebar--collapsed"}`}
        data-node-id="19:73"
        aria-hidden={!sidebarShown}
      >
        <div className="console-sidebar-inner">
          <header className="console-header" data-node-id="19:82">
            <span className="console-wordmark">Mesh</span>
            <button
              type="button"
              className="console-sidebar-toggle"
              aria-label="Hide sidebar"
              onClick={sidebar.toggle}
            >
              <img src={sidebarIcon} alt="" />
            </button>
          </header>

          <div className="console-items" data-node-id="22:132">
            <section className="console-section" data-node-id="21:126">
              <span className="console-section-label">Quick Access</span>
              <div className="console-list">
                {QUICK_ACCESS.map(({ label, view: target }) => (
                  <button
                    key={label}
                    type="button"
                    className="console-item"
                    data-active={view === target && (target !== "chat" || activeSessionId === null)}
                    onClick={target === "chat" ? newChat : () => setView(target)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </section>

            <section className="console-section console-section--chats" data-node-id="21:114">
              <span className="console-section-label">Chats</span>
              <div className="console-list">
                {sessions.map((session) => (
                  <button
                    key={session.id}
                    type="button"
                    className="console-item console-item--chat"
                    data-active={session.id === activeSessionId}
                    title={session.title}
                    onClick={() => void openSession(session.id)}
                  >
                    {session.title || "Untitled"}
                  </button>
                ))}
                {sessions.length === 0 && <div className="console-list-empty">No chats yet</div>}
              </div>
            </section>
          </div>

          <footer className="console-footer" data-node-id="26:135">
            <button
              type="button"
              className="console-footer-row console-footer-row--insights"
              data-active={view === "insights"}
              onClick={() => setView("insights")}
            >
              <span className="console-footer-icon">
                <img src={insightsIcon} alt="" />
              </span>
              <span className="console-footer-label">Insights</span>
            </button>
            <button
              type="button"
              className="console-footer-row console-footer-row--logs"
              data-active={view === "logs"}
              onClick={() => setView("logs")}
            >
              <span className="console-footer-icon">
                <img src={bookIcon} alt="" />
              </span>
              <span className="console-footer-label">Logs</span>
            </button>
            <div className="console-footer-row console-footer-row--user">
              <span className="console-footer-icon">
                <img src={userIcon} alt="" />
              </span>
              <span className="console-footer-name">{USER_NAME}</span>
              <button
                type="button"
                className="console-footer-icon console-icon-button"
                aria-label="Settings"
                data-active={view === "settings"}
                onClick={() => setView("settings")}
              >
                <img src={settingsIcon} alt="" />
              </button>
            </div>
          </footer>
        </div>
      </aside>

      {sidebarShown && (
        <div
          className="console-sidebar-resizer"
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize sidebar"
          title="Drag to resize · double-click to reset"
          {...sidebar.handleProps}
        />
      )}
      {!sidebar.open && !inVoice && (
        <button
          type="button"
          className="console-sidebar-reveal"
          aria-label="Show sidebar"
          onClick={sidebar.toggle}
        >
          <img src={sidebarIcon} alt="" />
        </button>
      )}

      {view === "mcp" ? (
        <ToolsView connected={connected} />
      ) : view !== "chat" ? (
        blankPage
      ) : inChat ? (
        <main className="console-main console-main--chat">
          <ChatView messages={messages} activity={activity} />
          {voiceBar}
          {inputRow(false)}
        </main>
      ) : (
        <main className="console-main" data-node-id="19:67">
          <h1 className="console-greet" data-node-id="19:68">
            {greetingFor(USER_NAME)}
          </h1>
          {voiceBar}
          {inputRow(true)}
        </main>
      )}

      {inVoice && (
        <VoiceOverlay
          phase={voicePhase}
          state={state}
          transcript={voiceTranscript}
          spokenText={spokenText}
          activity={voiceActivity}
          origin={voiceOrigin}
          hasScreenAnswer={voiceHasScreen}
          onEntered={onVoiceEntered}
          onExited={onVoiceExited}
          onStopListening={startListening}
          onMinimize={minimizeVoice}
        />
      )}
    </div>
  );
}
