import { CanvasTexture, SRGBColorSpace } from "three";
import { sigilOf } from "../identity";

// Faces for the figures, drawn the way the avatars draw them (identity.ts), so an agent looks the
// same in the room as in the dock: its sigil in white.

const SIZE = 256;

function canvas(): [HTMLCanvasElement, CanvasRenderingContext2D] {
  const c = document.createElement("canvas");
  c.width = c.height = SIZE;
  return [c, c.getContext("2d")!];
}

function texture(c: HTMLCanvasElement): CanvasTexture {
  const t = new CanvasTexture(c);
  t.colorSpace = SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}

/** The 5×5 sigil in white on a clear ground, laid out as the 40-unit avatar lays it out. */
export function sigilTexture(seed: string): CanvasTexture {
  const [c, ctx] = canvas();
  const unit = SIZE / 40;
  const cell = (24 / 5) * unit;
  ctx.fillStyle = "rgba(255,255,255,0.95)";
  sigilOf(seed).forEach((on, i) => {
    if (!on) return;
    const x = 8 * unit + (i % 5) * cell;
    const y = 8 * unit + Math.floor(i / 5) * cell;
    ctx.beginPath();
    ctx.roundRect(x, y, cell + 0.6, cell + 0.6, unit * 0.8);
    ctx.fill();
  });
  return texture(c);
}

/**
 * A word for the room, `width` by `height` world units, in ink on a clear ground: the board's title,
 * or a station's name on the plate it lies on.
 */
export function wordTexture(text: string, ink: string, width: number, height: number): CanvasTexture {
  const scale = 256;
  const c = document.createElement("canvas");
  c.width = Math.round(width * scale);
  c.height = Math.round(height * scale);
  const ctx = c.getContext("2d")!;
  ctx.fillStyle = ink;
  ctx.font = `760 ${c.height * 0.7}px "Recursive Variable", system-ui, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(text, c.width / 2, c.height / 2 + c.height * 0.04);
  return texture(c);
}

/** A task card's face: its number in ink on paper. */
export function cardTexture(taskId: number, paper: string, ink: string): CanvasTexture {
  const [c, ctx] = canvas();
  ctx.fillStyle = paper;
  ctx.fillRect(0, 0, SIZE, SIZE);
  ctx.fillStyle = ink;
  ctx.font = `760 ${SIZE * 0.42}px "Recursive Variable", system-ui, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(`#${taskId}`, SIZE / 2, SIZE / 2 + SIZE * 0.03);
  return texture(c);
}
