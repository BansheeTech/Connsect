import { nextTick, onUnmounted, reactive, watch, type Ref } from "vue";
import type { HubEvent } from "./api";

// A note from someone else that arrives while its topic is on screen comes in as if it were being
// typed: a bubble with a typing dot, then the text word by word while the bubble grows to its size.
// Notes reach the hub whole, so this is only a way to show them, and it never holds one back long.
// Several at once play one after another; past a short queue the rest just appear.

export type Arrival = "waiting" | "typing" | "reveal";

const TYPING_MS = 650;
const QUEUE_MAX = 3;
const WORD_MS = 300;
const REVEAL_MAX_MS = 1100;

interface Options {
  events: Ref<HubEvent[]>;
  timeline: Ref<HTMLElement | null>;
  me: () => string | undefined;
  enabled: () => boolean;
  // Called on every frame while a bubble grows, to keep the end of the timeline in view.
  onGrow: () => void;
}

export function useArrivals({ events, timeline, me, enabled, onGrow }: Options) {
  const arrival = reactive<Record<number, Arrival>>({});
  const queue: number[] = [];
  let seen = Infinity;
  let running = false;
  let stopped = false;

  // Everything in the timeline when the window has loaded it is history, and shows at once.
  function start() {
    seen = Math.max(0, ...events.value.map((e) => e.seq));
  }

  watch(
    () => events.value.length,
    () => {
      for (const e of events.value) {
        if (e.seq <= seen) continue;
        seen = e.seq;
        if (e.type !== "note" || e.actor === me() || !enabled() || document.hidden) continue;
        if (queue.length >= QUEUE_MAX) continue;
        arrival[e.seq] = "waiting";
        queue.push(e.seq);
      }
      void run();
    },
  );

  async function run() {
    if (running) return;
    running = true;
    while (queue.length && !stopped) {
      const seq = queue.shift()!;
      arrival[seq] = "typing";
      await nextTick();
      onGrow();
      await sleep(TYPING_MS);
      if (!stopped) await reveal(seq);
      delete arrival[seq];
    }
    running = false;
  }

  async function reveal(seq: number) {
    const bubble = timeline.value?.querySelector<HTMLElement>(`[data-seq="${seq}"] .bubble`);
    const from = bubble?.getBoundingClientRect();
    arrival[seq] = "reveal";
    await nextTick();
    const text = bubble?.querySelector<HTMLElement>(".note-text");
    if (!bubble || !from || !text) return;
    const to = bubble.getBoundingClientRect();

    const words = wrapWords(text);
    const step = Math.min(40, Math.max(8, REVEAL_MAX_MS / Math.max(1, words.length)));
    words.forEach((w, i) => w.style.setProperty("--d", `${Math.round(i * step)}ms`));
    const duration = Math.max(260, Math.min(REVEAL_MAX_MS, words.length * step));
    text.classList.add("revealing");

    bubble.style.overflow = "hidden";
    const grow = bubble.animate(
      [
        { width: `${from.width}px`, height: `${from.height}px` },
        { width: `${to.width}px`, height: `${to.height}px` },
      ],
      { duration, easing: "cubic-bezier(0.2, 0, 0, 1)" },
    );
    let frame = 0;
    const follow = () => {
      onGrow();
      frame = requestAnimationFrame(follow);
    };
    follow();
    await Promise.all([grow.finished.catch(() => {}), sleep(duration + WORD_MS)]);
    cancelAnimationFrame(frame);
    onGrow();
    bubble.style.overflow = "";
    text.classList.remove("revealing");
  }

  onUnmounted(() => {
    stopped = true;
    queue.length = 0;
  });

  return { arrival, start };
}

// Each word of the rendered note in its own span, so each can fade in on its turn. The spaces stay as
// they were, which keeps code blocks and tables as they are.
function wrapWords(root: HTMLElement): HTMLElement[] {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  while (walker.nextNode()) nodes.push(walker.currentNode as Text);
  const words: HTMLElement[] = [];
  for (const node of nodes) {
    if (!node.data.trim()) continue;
    const frag = document.createDocumentFragment();
    for (const part of node.data.split(/(\s+)/)) {
      if (!part) continue;
      if (/^\s+$/.test(part)) {
        frag.append(part);
      } else {
        const span = document.createElement("span");
        span.className = "w";
        span.textContent = part;
        frag.append(span);
        words.push(span);
      }
    }
    node.replaceWith(frag);
  }
  return words;
}

function sleep(ms: number) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}
