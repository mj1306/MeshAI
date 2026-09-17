import { useEffect, useRef } from "react";
import { MarkdownMessage } from "./MarkdownMessage";
import { StoredAttachments } from "./AttachmentChip";
import type { Attachment } from "./api";

export interface ChatMessage {
  role: "user" | "assistant";
  text: string;
  attachments?: Attachment[];
  pending?: boolean;
  // the turn failed, this is the reason not a reply
  error?: boolean;
}

interface ChatViewProps {
  messages: ChatMessage[];
  activity: string | null;
}

export function ChatView({ messages, activity }: ChatViewProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickRef = useRef(true);
  const lastText = messages[messages.length - 1]?.text;

  function onScroll() {
    const el = scrollRef.current;
    if (!el) return;
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  }

  useEffect(() => {
    stickRef.current = true;
  }, [messages.length]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  }, [messages.length, lastText, activity]);

  return (
    <div className="console-chat" ref={scrollRef} onScroll={onScroll}>
      <div className="console-chat-column">
        {messages.map((message, index) =>
          message.role === "user" ? (
            <div key={index} className="console-msg-user-wrap">
              {message.attachments && <StoredAttachments items={message.attachments} />}
              {message.text && <div className="console-msg console-msg--user">{message.text}</div>}
            </div>
          ) : message.error ? (
            <div key={index} className="console-msg console-msg--error" role="alert">
              {message.text}
            </div>
          ) : (
            <div key={index} className="console-msg console-msg--assistant">
              <MarkdownMessage text={message.text} />
            </div>
          ),
        )}
        {activity && <div className="console-activity">{activity}</div>}
      </div>
    </div>
  );
}
