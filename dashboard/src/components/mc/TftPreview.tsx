import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";

/**
 * Browser preview of the Pico's ILI9341 low-battery takeover screen.
 *
 * The drawing below is a 1:1 port of `tft_render_low_battery()` in
 * `software/firmware/pico_main.py` (320x240, 4 fps). Standard battery glyph:
 * white rounded outline + nub, red level bar at the left, white bolt. Only the
 * red bar blinks.
 */

const W = 320;
const H = 240;
const ANIM_MS = 250;

const BLACK = "#000000";
const WHITE = "#ffffff";
const RED = "#ff0000";

function disc(ctx: CanvasRenderingContext2D, cx: number, cy: number, r: number, color: string) {
  if (r <= 0) {
    ctx.fillStyle = color;
    ctx.fillRect(cx, cy, 1, 1);
    return;
  }
  ctx.fillStyle = color;
  const r2 = r * r;
  for (let dy = -r; dy <= r; dy++) {
    const dx = Math.trunc(Math.sqrt(r2 - dy * dy));
    ctx.fillRect(cx - dx, cy + dy, 2 * dx + 1, 1);
  }
}

function rrect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  radius: number,
  color: string,
) {
  if (w <= 0 || h <= 0) return;
  let r = radius;
  if (r <= 0) {
    ctx.fillStyle = color;
    ctx.fillRect(x, y, w, h);
    return;
  }
  if (r * 2 > h) r = Math.floor(h / 2);
  if (r * 2 > w) r = Math.floor(w / 2);
  ctx.fillStyle = color;
  ctx.fillRect(x + r, y, w - 2 * r, h);
  ctx.fillRect(x, y + r, w, h - 2 * r);
  disc(ctx, x + r, y + r, r, color);
  disc(ctx, x + w - r - 1, y + r, r, color);
  disc(ctx, x + r, y + h - r - 1, r, color);
  disc(ctx, x + w - r - 1, y + h - r - 1, r, color);
}

function rrectOutline(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
  border: number,
  color: string,
  bg: string,
) {
  rrect(ctx, x, y, w, h, r, color);
  rrect(ctx, x + border, y + border, w - 2 * border, h - 2 * border, r - border, bg);
}

function poly(ctx: CanvasRenderingContext2D, pts: [number, number][], color: string) {
  const n = pts.length;
  if (n < 3) return;
  const ys = pts.map((p) => p[1]);
  const y0 = Math.min(...ys);
  const y1 = Math.max(...ys);
  ctx.fillStyle = color;
  for (let y = y0; y <= y1; y++) {
    const xs: number[] = [];
    for (let i = 0; i < n; i++) {
      const [ax, ay] = pts[i]!;
      const [bx, by] = pts[(i + 1) % n]!;
      if (ay === by) continue;
      if ((ay <= y && y < by) || (by <= y && y < ay)) {
        xs.push(ax + ((bx - ax) * (y - ay)) / (by - ay));
      }
    }
    xs.sort((a, b) => a - b);
    for (let i = 0; i + 1 < xs.length; i += 2) {
      const xa = Math.trunc(xs[i]! + 0.5);
      const xb = Math.trunc(xs[i + 1]! + 0.5);
      if (xb >= xa) ctx.fillRect(xa, y, xb - xa + 1, 1);
    }
  }
}

function drawLowBattery(ctx: CanvasRenderingContext2D, phase: number) {
  ctx.fillStyle = BLACK;
  ctx.fillRect(0, 0, W, H);

  // battery body (rounded outline) + terminal nub
  const bx = 67;
  const by = 84;
  const bw = 172;
  const bh = 72;
  rrectOutline(ctx, bx, by, bw, bh, 14, 6, WHITE, BLACK);
  rrect(ctx, bx + bw, by + Math.floor((bh - 26) / 2), 13, 26, 4, WHITE);

  // low-level bar at the left inside the pack — the only moving part
  const barOn = ((phase >> 1) & 1) === 0;
  if (barOn) {
    ctx.fillStyle = RED;
    ctx.fillRect(bx + 14, by + 11, 11, bh - 22);
  }

  // lightning bolt, centred in the pack
  const cx = bx + Math.floor(bw / 2);
  const cy = by + Math.floor(bh / 2);
  poly(
    ctx,
    [
      [cx + 8, cy - 22],
      [cx - 16, cy + 3],
      [cx - 2, cy + 3],
      [cx - 8, cy + 22],
      [cx + 16, cy - 4],
      [cx + 2, cy - 4],
    ],
    WHITE,
  );
}

export function TftPreview() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [phase, setPhase] = useState(0);
  const [running, setRunning] = useState(true);

  useEffect(() => {
    if (!running) return;
    const iv = setInterval(() => setPhase((p) => (p + 1) % 100000), ANIM_MS);
    return () => clearInterval(iv);
  }, [running]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = W * dpr;
    canvas.height = H * dpr;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.imageSmoothingEnabled = false;
    drawLowBattery(ctx, phase);
  }, [phase]);

  const barOn = ((phase >> 1) & 1) === 0;

  return (
    <div className="grid h-full min-h-0 grid-cols-[1fr_260px] gap-px bg-hairline">
      <div className="relative flex min-w-0 flex-col items-center justify-center gap-4 bg-background p-6">
        <div className="relative">
          <div className="border border-hairline bg-rail p-3 shadow-[0_30px_80px_-20px_oklch(0_0_0/80%)]">
            <canvas
              ref={canvasRef}
              className="block w-[640px] max-w-full bg-black"
              style={{ aspectRatio: `${W} / ${H}`, imageRendering: "pixelated" }}
            />
          </div>
          <div className="mt-2 flex items-center justify-between font-mono text-[10px] tracking-[0.18em] text-muted-foreground uppercase">
            <span>ILI9341 · SPI0</span>
            <span>
              {W} × {H} · {running ? "live" : "paused"}
            </span>
          </div>
        </div>
        <p className="max-w-[560px] text-center font-mono text-[10px] leading-relaxed text-muted-foreground">
          Standard charging glyph. The red level bar blinks at 1 Hz and nothing
          else moves, matching the firmware takeover screen.
        </p>
      </div>

      <aside className="min-h-0 overflow-auto bg-panel">
        <div className="hairline-b flex h-8 items-center bg-chrome px-3">
          <span className="font-mono text-[10px] tracking-[0.18em] text-muted-foreground uppercase">
            Low-battery screen
          </span>
        </div>

        <div className="space-y-5 p-4">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] tracking-[0.14em] text-muted-foreground uppercase">
              Red bar
            </span>
            <span
              className={cn(
                "flex items-center gap-1.5 font-mono text-[10px] uppercase",
                barOn ? "text-danger" : "text-muted-foreground",
              )}
            >
              <span
                className={cn(
                  "size-1.5 rounded-full",
                  barOn ? "bg-danger" : "bg-muted-foreground/40",
                )}
              />
              {barOn ? "on" : "off"}
            </span>
          </div>

          <div className="space-y-2 border-t border-hairline pt-3 font-mono text-[10px]">
            <Row label="state" value="LOW BATTERY" tone="danger" />
            <Row label="enter" value="< 5.00 V" />
            <Row label="clear" value="≥ 6.00 V" />
            <Row label="blink" value="1 Hz" />
            <Row label="phase" value={String(phase)} />
          </div>

          <button
            type="button"
            onClick={() => setRunning((r) => !r)}
            className={cn(
              "w-full border px-3 py-2 font-mono text-[10px] tracking-[0.14em] uppercase",
              running
                ? "border-signal/40 bg-signal/10 text-signal"
                : "border-hairline text-muted-foreground hover:text-foreground",
            )}
          >
            {running ? "Pause animation" : "Resume animation"}
          </button>

          <p className="font-mono text-[9px] leading-relaxed text-muted-foreground/70">
            Hysteresis 5.00 / 6.00 V: the warning stays up while the battery
            charges back to 6 V. The real screen is a full takeover, so it is
            visible from every firmware view.
          </p>
        </div>
      </aside>
    </div>
  );
}

function Row({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "ok" | "danger";
}) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-muted-foreground uppercase tracking-[0.12em]">{label}</span>
      <span
        className={cn(
          "text-right",
          tone === "danger" ? "text-danger" : tone === "ok" ? "text-ok" : "text-foreground/90",
        )}
      >
        {value}
      </span>
    </div>
  );
}
