import { useCallback, useEffect } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWindow } from "@tauri-apps/api/window";

// console <-> widget handoff. the window grows to the work area underneath
// (invisible, the page is transparent) and the black console root flies to
// the widget's rect as a css transform, then the window hides. reverse to restore

interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}
interface Frame {
  from: Rect;
  to: Rect;
}

const inTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
const MS = 420;
const EASE = "cubic-bezier(0.22, 1, 0.36, 1)";
const WIDGET_RADIUS = 20;

function root(): HTMLElement | null {
  return document.querySelector<HTMLElement>(".console");
}

function nextFrame(): Promise<void> {
  return new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r())));
}

function transitionEnd(el: HTMLElement): Promise<void> {
  return new Promise((resolve) => {
    const done = (e: TransitionEvent) => {
      if (e.target !== el || e.propertyName !== "transform") return;
      el.removeEventListener("transitionend", done);
      resolve();
    };
    el.addEventListener("transitionend", done);
    setTimeout(() => {
      el.removeEventListener("transitionend", done);
      resolve();
    }, MS + 120);
  });
}

// pin the root to where the content was, in the now-bigger window, and freeze
// the design unit so nothing reflows while the window is expanded
function pin(el: HTMLElement, frame: Frame) {
  el.style.setProperty("--u", `${frame.from.w / 2560}px`);
  el.style.inset = "auto";
  el.style.left = `${frame.from.x}px`;
  el.style.top = `${frame.from.y}px`;
  el.style.width = `${frame.from.w}px`;
  el.style.height = `${frame.from.h}px`;
  el.style.transformOrigin = "0 0";
  el.style.willChange = "transform, clip-path, opacity";
}

function unpin(el: HTMLElement) {
  for (const p of ["--u", "inset", "left", "top", "width", "height", "transform-origin", "will-change", "transition", "transform", "clip-path", "opacity"]) {
    el.style.removeProperty(p);
  }
}

const HOME = { transform: "none", clipPath: "inset(0 0 0 0 round 0px)", opacity: "1" };

function landed(frame: Frame) {
  const s = frame.to.w / frame.from.w;
  return {
    transform: `translate(${frame.to.x - frame.from.x}px, ${frame.to.y - frame.from.y}px) scale(${s})`,
    // keep just the strip that lands on the widget, rounded like it
    clipPath: `inset(0 0 ${frame.from.h - frame.to.h / s}px 0 round ${WIDGET_RADIUS / s}px)`,
    opacity: "0",
  };
}

function setStyles(el: HTMLElement, s: { transform: string; clipPath: string; opacity: string }) {
  el.style.transform = s.transform;
  el.style.clipPath = s.clipPath;
  el.style.opacity = s.opacity;
}

const TRANSITION = `transform ${MS}ms ${EASE}, clip-path ${MS}ms ${EASE}, opacity ${MS * 0.35}ms ease-in ${MS * 0.65}ms`;
const TRANSITION_IN = `transform ${MS}ms ${EASE}, clip-path ${MS}ms ${EASE}, opacity ${MS * 0.3}ms ease-out`;

export function useHudHandoff() {
  const minimizeToHud = useCallback(async () => {
    const el = root();
    if (!el || !inTauri) return getCurrentWindow().minimize();
    const frame = await invoke<Frame>("hud_handoff_begin");
    el.style.transition = "none";
    pin(el, frame);
    setStyles(el, HOME);
    await nextFrame();
    el.style.transition = TRANSITION;
    setStyles(el, landed(frame));
    await transitionEnd(el);
    // stays collapsed + invisible while hidden, so the restore's first frame is blank
    await invoke("hud_handoff_end");
  }, []);

  useEffect(() => {
    if (!inTauri) return;
    let off: (() => void) | null = null;
    void listen<Frame>("hud:restore", async (event) => {
      const el = root();
      if (!el) return;
      const frame = event.payload;
      el.style.transition = "none";
      pin(el, frame);
      setStyles(el, { ...landed(frame), opacity: "1" });
      await nextFrame();
      // collapsed console is now painted over the widget: swap them
      void invoke("hud_restore_started");
      el.style.transition = TRANSITION_IN;
      setStyles(el, HOME);
      await transitionEnd(el);
      await invoke("hud_restore_end");
      unpin(el);
    }).then((fn) => (off = fn));
    return () => off?.();
  }, []);

  return { minimizeToHud };
}
