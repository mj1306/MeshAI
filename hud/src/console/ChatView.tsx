import { useEffect, useRef } from "react";
import { MarkdownMessage } from "./MarkdownMessage";

export interface ChatMessage {
  role: "user" | "assistant";
  text: string;
  pending?: boolean;
  // the turn failed, this is the reason not a reply
  error?: boolean;
}

interface ChatViewProps {
  messages: ChatMessage[];
  activity: string | null;
}

export function ChatView({ messages, activity }: ChatViewProps) {
  const endRef = useRef<HTMLDivElement>(null);
  const lastText = messages[messages.length - 1]?.text;

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length, lastText, activity]);

  return (
    <div className="console-chat">
      <div className="console-chat-column">
        {messages.map((message, index) =>
          message.role === "user" ? (
            <div key={index} className="console-msg console-msg--user">
              {message.text}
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
        <div ref={endRef} />
      </div>
    </div>
  );
}
