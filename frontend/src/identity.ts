import type { Icon } from "./api";

// ICON_COLORS in hub.py must match its length.
export const HUES = ["#3557d4", "#0e8a7e", "#c2307f", "#c4412b", "#9a6412", "#7a45c4", "#2f7d4a", "#1f78c8", "#8e3a6a", "#4b55a8"];

// FNV-1a, 32 bit.
export function hash(text: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

export function colorIndexOf(id: string, icon?: Icon | null): number {
  return icon?.color != null && icon.color >= 0 && icon.color < HUES.length ? icon.color : hash(id) % HUES.length;
}

export function colorOf(id: string, icon?: Icon | null): string {
  return HUES[colorIndexOf(id, icon)];
}

/** 5×5 cells, row by row; the left three columns mirror to the right. */
export function sigilOf(seed: string): boolean[] {
  let bits = hash(`${seed}:sigil`);
  // Too sparse or too full reads as a dot or a blob: rehash.
  for (let salt = 0; salt < 8; salt++) {
    const on = popcount(bits & 0x7fff);
    if (on >= 6 && on <= 11) break;
    bits = hash(`${seed}:sigil:${salt}`);
  }
  const cells: boolean[] = [];
  for (let row = 0; row < 5; row++) {
    const half = [0, 1, 2].map((col) => ((bits >> (row * 3 + col)) & 1) === 1);
    cells.push(half[0], half[1], half[2], half[1], half[0]);
  }
  return cells;
}

function popcount(n: number): number {
  let c = 0;
  while (n) {
    n &= n - 1;
    c++;
  }
  return c;
}

export function initialsOf(name: string): string {
  const words = name.replace(/[()[\]]/g, " ").trim().split(/[\s._-]+/).filter(Boolean);
  if (!words.length) return "?";
  if (words.length === 1) return words[0][0].toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}
