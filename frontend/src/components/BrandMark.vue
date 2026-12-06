<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { sigilOf } from "../identity";
import { markCue, type MarkMove } from "../mark";

// The mark is a small figure: a head with a visor (the gap in its second row), a body and two legs.
// `alive` makes it react: it plays the moves asked through markCue, looks around or blinks now and
// then, follows a nearby pointer with its eye, hops when clicked and falls asleep when nobody does
// anything for a while. `waiting` lights the visor while something waits on the person; `offline` dims it.
const props = withDefaults(defineProps<{ size?: number; alive?: boolean; waiting?: boolean; offline?: boolean }>(), {
  size: 20,
  alive: false,
  waiting: false,
  offline: false,
});

const cells = sigilOf("connsect");
const CELL = 24 / 5;
const cell = (i: number) => ({ i, x: 8 + (i % 5) * CELL, y: 8 + Math.floor(i / 5) * CELL });
const on = cells.flatMap((lit, i) => (lit ? [cell(i)] : []));
const body = on.filter((c) => c.i < 20);
const legs = on.filter((c) => c.i >= 20);
// The visor: the three empty cells in the middle of the second row. The eye is one more cell, in its
// middle; looking moves it one cell to each side.
const VISOR = { x: 8 + CELL, y: 8 + CELL, w: CELL * 3, h: CELL };

// How long each move lasts, with a margin so its class goes only after the animation has ended.
const LENGTH: Record<MarkMove, number> = {
  look: 3200,
  blink: 400,
  hop: 700,
  alert: 1300,
  notice: 2600,
  happy: 1700,
  poke: 800,
  wake: 1000,
  sleep: 0,
};
// Moves it makes on its own; anything else (an event, a click) goes first.
const IDLE: MarkMove[] = ["look", "blink"];

const root = ref<SVGSVGElement | null>(null);
const move = ref<MarkMove | null>(null);
const sleeping = ref(false);
let clear: number | undefined;

function play(next: MarkMove) {
  if (next === "sleep") {
    window.clearTimeout(clear);
    move.value = null;
    sleeping.value = true;
    return;
  }
  if (IDLE.includes(next) && move.value) return;
  if (sleeping.value) {
    sleeping.value = false;
    if (IDLE.includes(next)) next = "wake";
  }
  window.clearTimeout(clear);
  move.value = null;
  // A frame without the class restarts the animation when the same move comes twice.
  requestAnimationFrame(() => {
    move.value = next;
    clear = window.setTimeout(() => (move.value = null), LENGTH[next]);
  });
}

watch(markCue, (cue) => {
  if (cue && props.alive) play(cue.move);
});

// The eye follows a pointer that comes within 175 px, a few units towards it. Any move takes over,
// and the eye comes back to the pointer when the move ends.
const NEAR_PX = 175;
const gaze = ref<{ x: number; y: number } | null>(null);
const following = computed(() => !!gaze.value && !move.value && !sleeping.value && !props.offline);
let frame = 0;
let pointer: { x: number; y: number } | null = null;

function follow() {
  frame = 0;
  const el = root.value;
  if (!el || !pointer) return;
  const box = el.getBoundingClientRect();
  const dx = pointer.x - (box.left + box.width / 2);
  const dy = pointer.y - (box.top + box.height / 2);
  const dist = Math.hypot(dx, dy);
  if (dist > NEAR_PX + box.width / 2) {
    gaze.value = null;
    return;
  }
  // Right over the mark it looks ahead; from farther away, towards the pointer's side, never so far
  // that the eye touches the head's sides and stops reading as an eye.
  const reach = Math.min(1, dist / box.width);
  gaze.value = dist ? { x: (dx / dist) * CELL * 0.8 * reach, y: (dy / dist) * 1.3 * reach } : { x: 0, y: 0 };
}

// After five minutes without the person touching anything it falls asleep; any input, or anything
// that makes it move, wakes it.
const SLEEP_AFTER_MS = 5 * 60_000;
let lastInput = Date.now();

function onInput() {
  lastInput = Date.now();
  if (sleeping.value) play("wake");
}
function onPointer(e: PointerEvent) {
  onInput();
  if (e.pointerType !== "mouse") return;
  pointer = { x: e.clientX, y: e.clientY };
  if (!frame) frame = requestAnimationFrame(follow);
}
function onLeave() {
  pointer = null;
  gaze.value = null;
}

// Left alone it looks around or blinks every 10 to 20 s, only while the page is in view.
let idle: number | undefined;
function tick() {
  window.clearTimeout(idle);
  if (!props.alive) return;
  idle = window.setTimeout(() => {
    if (document.visibilityState === "visible" && !props.offline && !sleeping.value) {
      if (Date.now() - lastInput > SLEEP_AFTER_MS && !move.value) sleeping.value = true;
      else if (!gaze.value) play(Math.random() < 0.6 ? "look" : "blink");
    }
    tick();
  }, 10_000 + Math.random() * 10_000);
}

const INPUTS = ["pointerdown", "keydown", "wheel", "touchstart"] as const;
function listen(alive: boolean) {
  const how = { passive: true } as const;
  if (alive) {
    for (const type of INPUTS) window.addEventListener(type, onInput, how);
    window.addEventListener("pointermove", onPointer, how);
    document.documentElement.addEventListener("pointerleave", onLeave);
  } else {
    for (const type of INPUTS) window.removeEventListener(type, onInput);
    window.removeEventListener("pointermove", onPointer);
    document.documentElement.removeEventListener("pointerleave", onLeave);
  }
}

watch(
  () => props.alive,
  (alive) => {
    listen(alive);
    tick();
  },
);
onMounted(() => {
  if (props.alive) listen(true);
  tick();
});
onUnmounted(() => {
  listen(false);
  window.clearTimeout(idle);
  window.clearTimeout(clear);
  cancelAnimationFrame(frame);
});

function poke() {
  if (props.alive) play("poke");
}

defineExpose({ play });
</script>

<template>
  <svg
    ref="root"
    class="brand-mark"
    :class="[
      move && `bm-${move}`,
      { 'bm-waiting': waiting, 'bm-offline': offline, 'bm-sleeping': sleeping, 'bm-following': following },
    ]"
    :style="gaze ? { '--gx': `${gaze.x}px`, '--gy': `${gaze.y}px` } : undefined"
    viewBox="0 0 40 40"
    :width="size"
    :height="size"
    aria-hidden="true"
    @click="poke"
  >
    <rect width="40" height="40" rx="11" fill="currentColor" />
    <g class="bm-figure">
      <rect v-for="c in body" :key="c.i" class="brand-cell" :x="c.x" :y="c.y" :width="CELL + 0.3" :height="CELL + 0.3" rx="0.8" />
      <rect class="bm-glow" :x="VISOR.x + 0.6" :y="VISOR.y + 1" :width="VISOR.w - 0.9" :height="VISOR.h - 1.7" rx="1.2" />
      <rect class="bm-pupil" :x="VISOR.x + CELL" :y="VISOR.y" :width="CELL + 0.3" :height="CELL + 0.3" rx="0.8" />
      <rect class="bm-lid brand-cell" :x="VISOR.x" :y="VISOR.y" :width="VISOR.w + 0.3" :height="VISOR.h + 0.3" />
      <g class="bm-legs">
        <rect v-for="c in legs" :key="c.i" class="brand-cell" :x="c.x" :y="c.y" :width="CELL + 0.3" :height="CELL + 0.3" rx="0.8" />
      </g>
    </g>
  </svg>
</template>
