<script setup lang="ts">
import { computed } from "vue";
import { dismissToast, state } from "../state";

// The newest notice on top. Each one leaves when the bar along its foot runs out, which pauses while
// the pointer is over it; a repeat restarts the bar. Errors stay longer than confirmations.
const shown = computed(() => [...state.toasts].reverse());
const LIFE_MS = { done: 3500, error: 7000 };
</script>

<template>
  <TransitionGroup tag="ol" name="toast" class="toasts" aria-live="polite" aria-label="Notifications">
    <li
      v-for="t in shown"
      :key="t.id"
      class="toast"
      :class="t.kind"
      :role="t.kind === 'error' ? 'alert' : 'status'"
      :style="{ '--life': `${LIFE_MS[t.kind]}ms` }"
    >
      <span class="toast-icon" aria-hidden="true">
        <svg v-if="t.kind === 'done'" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <path d="M3.5 8.4 6.6 11.3 12.5 4.9" />
        </svg>
        <svg v-else width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <path d="M8 3.6v5.2" />
          <path d="M8 12.1v.3" />
        </svg>
      </span>
      <p class="toast-text">{{ t.message }}</p>
      <button type="button" class="toast-close" title="Dismiss" aria-label="Dismiss" @click="dismissToast(t.id)">
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true">
          <path d="M1.5 1.5l7 7M8.5 1.5l-7 7" />
        </svg>
      </button>
      <span :key="t.n" class="toast-life" aria-hidden="true" @animationend="dismissToast(t.id)" />
    </li>
  </TransitionGroup>
</template>
