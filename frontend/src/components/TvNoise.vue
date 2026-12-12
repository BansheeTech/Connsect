<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";

// Static, as on an analogue television between channels: what a room shows while it is being tuned
// in (loading) and while it is not drawn (another window is in front, or the browser took its 3D
// context back). A plain 2D canvas, coarse and redrawn a few times a second, so it costs next to
// nothing; small enough to ship with the app, so it shows while the room itself is still on its way.

withDefaults(defineProps<{ label?: string }>(), { label: "SIGNAL LOST" });

const W = 160;
const H = 100;
const FPS = 18;

const canvas = ref<HTMLCanvasElement | null>(null);
let raf = 0;
let last = 0;
let roll = 0;

function draw(t: number) {
  raf = requestAnimationFrame(draw);
  if (t - last < 1000 / FPS || document.hidden) return;
  last = t;
  const ctx = canvas.value?.getContext("2d");
  if (!ctx) return;
  const img = ctx.createImageData(W, H);
  const px = img.data;
  // A brighter band drifts down the screen, as the picture rolls.
  roll = (roll + 1.6) % (H + 30);
  for (let y = 0; y < H; y++) {
    const band = Math.max(0, 1 - Math.abs(y - roll + 15) / 15) * 40;
    for (let x = 0; x < W; x++) {
      const v = Math.min(255, Math.random() * 215 + band);
      const i = (y * W + x) * 4;
      px[i] = px[i + 1] = px[i + 2] = v;
      px[i + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
}

onMounted(() => {
  raf = requestAnimationFrame(draw);
});
onUnmounted(() => cancelAnimationFrame(raf));
</script>

<template>
  <div class="tv-noise" aria-hidden="true">
    <canvas ref="canvas" :width="W" :height="H" />
    <span class="tv-noise-label">{{ label }}</span>
  </div>
</template>
