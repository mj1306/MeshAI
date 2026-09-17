import { useCallback, useEffect, useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";

// widths in design units (2560-wide frame) so they scale with the window
const DEFAULT_WIDTH_U = 450;
const MIN_WIDTH_U = 340;
const MAX_WIDTH_U = 760;
// release below this closes it
const CLOSE_BELOW_U = 220;
const STORAGE_KEY = "mesh.console.sidebar";

function unit(): number {
  return window.innerWidth / 2560;
}

// soft edge past the bounds
function rubberband(overshoot: number, range: number, constant = 0.55): number {
  return (overshoot * range * constant) / (range + constant * Math.abs(overshoot));
}

function load(): { open: boolean; widthU: number } {
  const forced = new URLSearchParams(window.location.search).get("sidebar");
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      const widthU = Number(parsed.widthU);
      return {
        open: forced ? forced !== "closed" : parsed.open !== false,
        widthU: Number.isFinite(widthU) ? Math.min(MAX_WIDTH_U, Math.max(MIN_WIDTH_U, widthU)) : DEFAULT_WIDTH_U,
      };
    }
  } catch {
  }
  return { open: forced ? forced !== "closed" : true, widthU: DEFAULT_WIDTH_U };
}

// open state + width + the drag handle. tracks the pointer 1:1 while dragging, settles on release
export function useSidebar() {
  const [{ open, widthU }, setState] = useState(load);
  const [dragging, setDragging] = useState(false);
  const [dragWidthU, setDragWidthU] = useState<number | null>(null);
  const dragRef = useRef<{ startX: number; startU: number; pointerId: number } | null>(null);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ open, widthU }));
    } catch {
    }
  }, [open, widthU]);

  const toggle = useCallback(() => setState((s) => ({ ...s, open: !s.open })), []);
  const setOpen = useCallback((value: boolean) => setState((s) => ({ ...s, open: value })), []);
  const reset = useCallback(() => setState({ open: true, widthU: DEFAULT_WIDTH_U }), []);

  const onHandlePointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (event.button !== 0 || dragRef.current) return;
      const target = event.currentTarget;
      target.setPointerCapture(event.pointerId);
      dragRef.current = { startX: event.clientX, startU: widthU, pointerId: event.pointerId };
      setDragging(true);
      setDragWidthU(widthU);
    },
    [widthU],
  );

  const onHandlePointerMove = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || event.pointerId !== drag.pointerId) return;
    const u = unit();
    const raw = drag.startU + (event.clientX - drag.startX) / u;
    let next = raw;
    if (raw > MAX_WIDTH_U) next = MAX_WIDTH_U + rubberband(raw - MAX_WIDTH_U, 200);
    else if (raw < MIN_WIDTH_U) next = MIN_WIDTH_U + rubberband(raw - MIN_WIDTH_U, MIN_WIDTH_U);
    setDragWidthU(Math.max(0, next));
  }, []);

  const endDrag = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || event.pointerId !== drag.pointerId) return;
    dragRef.current = null;
    const u = unit();
    const raw = drag.startU + (event.clientX - drag.startX) / u;
    setDragging(false);
    setDragWidthU(null);
    if (raw < CLOSE_BELOW_U) {
      // dragged shut
      setState((s) => ({ ...s, open: false }));
      return;
    }
    const settled = Math.min(MAX_WIDTH_U, Math.max(MIN_WIDTH_U, Math.round(raw)));
    setState({ open: true, widthU: settled });
  }, []);

  return {
    open,
    dragging,
    widthU: dragWidthU ?? widthU,
    toggle,
    setOpen,
    reset,
    handleProps: {
      onPointerDown: onHandlePointerDown,
      onPointerMove: onHandlePointerMove,
      onPointerUp: endDrag,
      onPointerCancel: endDrag,
      onDoubleClick: reset,
    },
  };
}
