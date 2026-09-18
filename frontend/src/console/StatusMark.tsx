import type { ServerStatus } from "./api";

// ring that fills as setup completes; slash when broken, dashed when off
export function StatusMark({ status, progress = 1 }: { status: ServerStatus; progress?: number }) {
  const r = 8;
  const c = 2 * Math.PI * r;
  const arc = status === "ready" ? c : status === "needs_setup" ? c * progress : c;
  return (
    <svg className="console-tools-mark" viewBox="0 0 20 20" aria-hidden="true" data-status={status}>
      <circle className="console-tools-mark-track" cx="10" cy="10" r={r} />
      {status !== "off" && (
        <circle
          className="console-tools-mark-arc"
          cx="10"
          cy="10"
          r={r}
          strokeDasharray={`${arc} ${c}`}
          transform="rotate(-90 10 10)"
        />
      )}
      {status === "unavailable" && (
        <line className="console-tools-mark-slash" x1="4.5" y1="15.5" x2="15.5" y2="4.5" />
      )}
    </svg>
  );
}
