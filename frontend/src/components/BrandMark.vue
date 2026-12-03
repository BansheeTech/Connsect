<script setup lang="ts">
import { sigilOf } from "../identity";

withDefaults(defineProps<{ size?: number }>(), { size: 20 });
const cells = sigilOf("connsect");
const CELL = 24 / 5;
</script>

<template>
  <svg class="brand-mark" viewBox="0 0 40 40" :width="size" :height="size" aria-hidden="true">
    <rect width="40" height="40" rx="11" fill="currentColor" />
    <template v-for="(on, i) in cells" :key="i">
      <rect v-if="on" class="brand-cell" :x="8 + (i % 5) * CELL" :y="8 + Math.floor(i / 5) * CELL" :width="CELL + 0.3" :height="CELL + 0.3" rx="0.8" />
    </template>
  </svg>
</template>
