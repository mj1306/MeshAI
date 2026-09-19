import { useEffect, useRef } from "react";
import type { MeshState } from "../hooks/useMeshSocket";

// the sphere: ~900 nodes in a network with dust around it, 2d canvas with manual 3d projection.
// idle drifts, listening turns amber, thinking spins + shimmers, speaking spikes nodes in and out

const FOCAL = 2.4;
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

const NODE_COUNT = 900;
const NEIGHBORS = 3;
const DUST_COUNT = 260;
// radius as a fraction of the shorter side, same for button and full screen
export const RADIUS_FRACTION = 0.3;
// all drawn sizes are designed at this radius and scaled from it
const REFERENCE_RADIUS = 320;

// full screen sits a bit above centre to leave room for subtitles
const LAYOUT = {
  full: { centerY: 0.45 },
  mini: { centerY: 0.5 },
} as const;
export type SphereDetail = keyof typeof LAYOUT;

// teal front, deep blue back; amber set for listening
const TEAL = {
  front: { r: 138, g: 246, b: 233 },
  back: { r: 28, g: 96, b: 128 },
  edge: { r: 94, g: 231, b: 223 },
  halo: { r: 70, g: 200, b: 210 },
};
const AMBER = {
  front: { r: 255, g: 214, b: 128 },
  back: { r: 150, g: 74, b: 18 },
  edge: { r: 255, g: 186, b: 88 },
  halo: { r: 236, g: 150, b: 52 },
};
type RGB = { r: number; g: number; b: number };
const mix = (a: RGB, b: RGB, t: number): RGB => ({ r: lerp(a.r, b.r, t), g: lerp(a.g, b.g, t), b: lerp(a.b, b.b, t) });
const rgb = (c: RGB) => `${Math.round(c.r)}, ${Math.round(c.g)}, ${Math.round(c.b)}`;
// how far a node punches out/in of the surface while speaking, as a fraction of radius
const SPIKE = 0.17;

const ENERGY_TARGET: Record<MeshState, number> = {
  idle: 0.14,
  listening: 0.32,
  thinking: 0.5, // Thinking threshold 
  speaking: 1.0,
  error: 0.14,
};

interface Node {
  x: number;
  y: number;
  z: number;
  phase: number;
}
interface Dust {
  x: number;
  y: number;
  z: number;
  radius: number;
  drift: number;
  phase: number;
}

// fibonacci spiral + jitter, otherwise it looks like a geodesic grid
const JITTER = 0.09;

function fibonacciSphere(count: number): Node[] {
  const nodes: Node[] = [];
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < count; i++) {
    const y = 1 - (i / (count - 1)) * 2;
    const r = Math.sqrt(1 - y * y);
    const theta = golden * i;
    let x = Math.cos(theta) * r + (Math.random() - 0.5) * JITTER;
    let yy = y + (Math.random() - 0.5) * JITTER;
    let z = Math.sin(theta) * r + (Math.random() - 0.5) * JITTER;
    const len = Math.hypot(x, yy, z) || 1;
    x /= len; yy /= len; z /= len;
    nodes.push({ x, y: yy, z, phase: Math.random() * Math.PI * 2 });
  }
  return nodes;
}

// 2-4 nearest neighbours per node so the mesh isn't uniform
function nearestEdges(nodes: Node[], baseK: number): [number, number][] {
  const edges = new Set<string>();
  for (let i = 0; i < nodes.length; i++) {
    const a = nodes[i];
    const dists: { j: number; d: number }[] = [];
    for (let j = 0; j < nodes.length; j++) {
      if (i === j) continue;
      const b = nodes[j];
      const dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z;
      dists.push({ j, d: dx * dx + dy * dy + dz * dz });
    }
    dists.sort((p, q) => p.d - q.d);
    const k = baseK - 1 + Math.floor(Math.random() * 3);
    for (let n = 0; n < k; n++) {
      const j = dists[n].j;
      edges.add(i < j ? `${i}-${j}` : `${j}-${i}`);
    }
  }
  return [...edges].map((key) => key.split("-").map(Number) as [number, number]);
}

function makeDust(count: number): Dust[] {
  const dust: Dust[] = [];
  for (let i = 0; i < count; i++) {
    const u = Math.random() * 2 - 1;
    const t = Math.random() * Math.PI * 2;
    const r = Math.sqrt(1 - u * u);
    dust.push({
      x: Math.cos(t) * r,
      y: u,
      z: Math.sin(t) * r,
      radius: 1.08 + Math.random() * 0.55,
      drift: (Math.random() - 0.5) * 0.25,
      phase: Math.random() * Math.PI * 2,
    });
  }
  return dust;
}

function sprite(size: number, inner: string, outer: string): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const g = c.getContext("2d")!;
  const grad = g.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  grad.addColorStop(0, inner);
  grad.addColorStop(1, outer);
  g.fillStyle = grad;
  g.fillRect(0, 0, size, size);
  return c;
}

export function VoiceSphere({
  state,
  className,
  detail = "full",
}: {
  state: MeshState;
  className?: string;
  detail?: SphereDetail;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stateRef = useRef<MeshState>(state);
  stateRef.current = state;

  useEffect(() => {
    const canvas = canvasRef.current!;
    const ctx = canvas.getContext("2d")!;
    const layout = LAYOUT[detail];
    const nodes = fibonacciSphere(NODE_COUNT);
    const edges = nearestEdges(nodes, NEIGHBORS);
    const dust = makeDust(DUST_COUNT);
    const nodeCount = NODE_COUNT;
    const glowTeal = sprite(64, "rgba(138, 246, 233, 0.55)", "rgba(138, 246, 233, 0)");
    const glowAmber = sprite(64, "rgba(255, 214, 128, 0.55)", "rgba(255, 214, 128, 0)");
    const core = sprite(16, "rgba(255, 255, 255, 1)", "rgba(180, 250, 240, 0)");
    // slow per-node variation on top of the surface waves while speaking
    const freq = new Float32Array(nodeCount);
    for (let i = 0; i < nodeCount; i++) freq[i] = Math.PI * 2 * (0.25 + Math.random() * 0.5);
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let width = 0, height = 0, dpr = 1;
    const resize = () => {
      // offsetWidth not getBoundingClientRect: the fly-in transform would size the bitmap tiny and blurry
      dpr = window.devicePixelRatio || 1;
      width = canvas.offsetWidth;
      height = canvas.offsetHeight;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);

    let energy = ENERGY_TARGET[stateRef.current];
    // 0 = teal, 1 = amber; 0 = smooth surface, 1 = full spikes
    let warmth = stateRef.current === "listening" ? 1 : 0;
    let speak = stateRef.current === "speaking" ? 1 : 0;
    let yaw = 0;
    let last = performance.now();
    let frame = 0;
    const projected = new Float32Array(nodeCount * 4); // x, y, depth(0..1), scale
    const spikes = new Float32Array(nodeCount); // signed, -1..1
    const order = new Uint16Array(nodeCount);

    const draw = (now: number) => {
      frame = requestAnimationFrame(draw);
      const dt = Math.min((now - last) / 1000, 0.05);
      last = now;
      const t = now / 1000;
      const current = stateRef.current;

      energy = lerp(energy, ENERGY_TARGET[current], 1 - Math.exp(-dt * 3.2));
      warmth = lerp(warmth, current === "listening" ? 1 : 0, 1 - Math.exp(-dt * 4));
      speak = lerp(speak, current === "speaking" && !reduceMotion ? 1 : 0, 1 - Math.exp(-dt * 5));
      const FRONT = mix(TEAL.front, AMBER.front, warmth);
      const BACK = mix(TEAL.back, AMBER.back, warmth);
      const EDGE = rgb(mix(TEAL.edge, AMBER.edge, warmth));
      const HALO = rgb(mix(TEAL.halo, AMBER.halo, warmth));

      let amp: number;
      if (current === "speaking") {
        const osc = 0.55 * Math.sin(t * 7.1) + 0.3 * Math.sin(t * 11.3 + 1.2) + 0.15 * Math.sin(t * 2.3 + 2.1);
        amp = energy * (0.7 + 0.2 * osc);
      } else if (current === "listening") {
        amp = energy * (0.6 + 0.4 * Math.sin(t * 2.2));
      } else if (current === "thinking") {
        amp = energy * (0.7 + 0.3 * Math.sin(t * 3.4));
      } else {
        amp = energy * (0.5 + 0.5 * Math.sin(t * 0.9));
      }
      amp = Math.max(0, amp);

      const spin = reduceMotion ? 0 : current === "thinking" ? 0.42 : 0.13;
      yaw += spin * dt;
      const pitch = 0.32 + (reduceMotion ? 0 : Math.sin(t * 0.11) * 0.14);
      const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);

      if (width === 0 || height === 0) return;
      const radius = Math.min(width, height) * RADIUS_FRACTION * (1 + 0.07 * amp);
      const cx = width / 2, cyy = height * layout.centerY;
      // u = 1 at reference size; floor so marks don't vanish in the button
      const u = radius / REFERENCE_RADIUS;
      const markScale = Math.max(u, 0.18);

      // whole bitmap, not width×height: dpr rounding can leave a device-pixel
      // column/row outside that box, and the halo would pile up there
      ctx.save();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.restore();

      // halo
      const haloR = radius * 1.75;
      const halo = ctx.createRadialGradient(cx, cyy, radius * 0.2, cx, cyy, haloR);
      halo.addColorStop(0, `rgba(${HALO}, ${0.10 + 0.22 * amp})`);
      halo.addColorStop(0.55, `rgba(${HALO}, ${0.03 + 0.08 * amp})`);
      halo.addColorStop(1, `rgba(${HALO}, 0)`);
      ctx.fillStyle = halo;
      ctx.fillRect(cx - haloR, cyy - haloR, haloR * 2, haloR * 2);

      for (let i = 0; i < nodeCount; i++) {
        const n = nodes[i];
        const x1 = n.x * cy - n.z * sy;
        const z1 = n.x * sy + n.z * cy;
        const y2 = n.y * cp - z1 * sp;
        const z2 = n.y * sp + z1 * cp;
        const scale = FOCAL / (FOCAL - z2);
        // two slow waves crossing the surface make patches swell and sink together;
        // cubed so most of the surface rests and only the crests move
        let k = 0;
        if (speak > 0.01) {
          const w1 = Math.sin(2.3 * n.x + 1.7 * n.y + t * 1.1);
          const w2 = Math.sin(1.9 * n.z - 1.4 * n.y - t * 0.8);
          const w = w1 * w2 * (0.8 + 0.2 * Math.sin(t * freq[i] + n.phase));
          k = speak * w * w * w;
        }
        spikes[i] = k;
        const rr = radius * (1 + SPIKE * k);
        projected[i * 4] = cx + x1 * rr * scale;
        projected[i * 4 + 1] = cyy + y2 * rr * scale;
        projected[i * 4 + 2] = (z2 + 1) / 2;
        projected[i * 4 + 3] = scale;
        order[i] = i;
      }

      // edges
      ctx.lineWidth = Math.max(0.35, u);
      for (const [a, b] of edges) {
        const depth = (projected[a * 4 + 2] + projected[b * 4 + 2]) / 2;
        const alpha = 0.05 + 0.24 * depth * depth + 0.14 * amp * depth;
        ctx.strokeStyle = `rgba(${EDGE}, ${alpha})`;
        ctx.beginPath();
        ctx.moveTo(projected[a * 4], projected[a * 4 + 1]);
        ctx.lineTo(projected[b * 4], projected[b * 4 + 1]);
        ctx.stroke();
      }

      // dust
      for (const d of dust) {
        const angle = yaw * 0.6 + d.drift * t;
        const ca = Math.cos(angle), sa = Math.sin(angle);
        const x1 = d.x * ca - d.z * sa;
        const z1 = d.x * sa + d.z * ca;
        const y2 = d.y * cp - z1 * sp;
        const z2 = d.y * sp + z1 * cp;
        const breathe = 1 + 0.05 * Math.sin(t * 1.3 + d.phase);
        const rr = radius * d.radius * breathe * (1 + 0.18 * amp);
        const scale = FOCAL / (FOCAL - z2);
        const px = cx + x1 * rr * scale;
        const py = cyy + y2 * rr * scale;
        const depth = (z2 + 1) / 2;
        const alpha = (0.12 + 0.45 * depth) * (0.35 + 0.65 * amp);
        const size = (1.2 + 1.6 * depth) * scale * markScale;
        ctx.fillStyle = `rgba(${EDGE}, ${alpha})`;
        ctx.beginPath();
        ctx.arc(px, py, size, 0, Math.PI * 2);
        ctx.fill();
      }

      // nodes, back to front
      order.sort((a, b) => projected[a * 4 + 2] - projected[b * 4 + 2]);
      for (let k = 0; k < nodeCount; k++) {
        const i = order[k];
        const px = projected[i * 4], py = projected[i * 4 + 1];
        const depth = projected[i * 4 + 2], scale = projected[i * 4 + 3];
        const shimmer = current === "thinking" ? 0.65 + 0.35 * Math.sin(t * 9 + nodes[i].phase) : 1;
        // nodes punching outward light up
        const punch = Math.max(0, spikes[i]);
        const bright = (0.25 + 0.75 * depth * depth) * shimmer * (0.75 + 0.35 * amp) * (1 + 0.9 * punch);
        const r = Math.round(lerp(BACK.r, FRONT.r, depth));
        const g = Math.round(lerp(BACK.g, FRONT.g, depth));
        const b = Math.round(lerp(BACK.b, FRONT.b, depth));
        const size = (1.1 + 2.2 * depth) * scale * markScale * (1 + 0.6 * punch);

        if (depth > 0.55) {
          const gs = size * 7 * (0.8 + 0.5 * amp);
          if (warmth < 0.99) {
            ctx.globalAlpha = bright * 0.55 * (1 - warmth);
            ctx.drawImage(glowTeal, px - gs / 2, py - gs / 2, gs, gs);
          }
          if (warmth > 0.01) {
            ctx.globalAlpha = bright * 0.55 * warmth;
            ctx.drawImage(glowAmber, px - gs / 2, py - gs / 2, gs, gs);
          }
        }
        ctx.globalAlpha = Math.min(1, bright);
        ctx.fillStyle = `rgb(${r}, ${g}, ${b})`;
        ctx.beginPath();
        ctx.arc(px, py, size, 0, Math.PI * 2);
        ctx.fill();
        if (depth > 0.8) {
          const cs = size * 2.2;
          ctx.globalAlpha = bright * 0.9;
          ctx.drawImage(core, px - cs / 2, py - cs / 2, cs, cs);
        }
      }
      ctx.globalAlpha = 1;
    };

    frame = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [detail]);

  return <canvas ref={canvasRef} className={className} aria-hidden="true" />;
}
