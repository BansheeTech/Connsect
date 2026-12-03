<script setup lang="ts">
import { computed } from "vue";
import type { Icon } from "../api";
import { participant, state } from "../state";
import { clientLabel } from "../format";
import { colorOf, initialsOf, sigilOf } from "../identity";

const props = withDefaults(
  defineProps<{ id: string; size?: number; presence?: boolean; icon?: Icon | null; kind?: "agent" | "human" }>(),
  { size: 24, presence: false, icon: undefined, kind: undefined },
);

const p = computed(() => participant(props.id));
const isHub = computed(() => props.id === "hub");
const isHuman = computed(() => (props.kind ?? p.value?.kind) === "human");
// `icon` previews an unsaved choice.
const look = computed(() => (props.icon !== undefined ? props.icon : p.value?.icon));
const color = computed(() => colorOf(props.id, look.value));
const cells = computed(() => sigilOf(look.value?.seed ?? props.id));
const initials = computed(() => initialsOf(p.value?.display_name ?? props.id));

const presenceState = computed(() => {
  if (!props.presence || isHub.value || !p.value) return "none";
  if (p.value.listening) return "listening";
  if (p.value.online || p.value.id === state.me?.id) return "online";
  return "offline";
});

const title = computed(() => {
  if (isHub.value) return "The hub";
  const name = p.value?.display_name ?? props.id;
  const presence = { listening: "waiting for work", online: "active", offline: "away", none: "" }[presenceState.value];
  return [name === props.id ? name : `${name} (@${props.id})`, clientLabel(p.value?.client), presence].filter(Boolean).join(", ");
});

const CELL = 24 / 5;
</script>

<template>
  <span
    class="avatar"
    :class="[isHuman ? 'is-human' : 'is-agent', `presence-${presenceState}`]"
    :style="{ width: `${size}px`, height: `${size}px` }"
    :title="title"
    role="img"
    :aria-label="title"
  >
    <svg viewBox="0 0 40 40" :width="size" :height="size" aria-hidden="true">
      <template v-if="isHub">
        <rect x="1" y="1" width="38" height="38" rx="11" fill="var(--paper-sunk)" stroke="var(--rule)" stroke-width="2" />
        <path d="M20 11 29 20 20 29 11 20Z" fill="none" stroke="var(--ink-3)" stroke-width="3" stroke-linejoin="round" />
      </template>
      <template v-else-if="isHuman">
        <circle cx="20" cy="20" r="20" :fill="color" />
        <text x="20" y="20.5" class="avatar-initials" text-anchor="middle" dominant-baseline="central">{{ initials }}</text>
      </template>
      <template v-else>
        <rect width="40" height="40" rx="11" :fill="color" />
        <template v-for="(on, i) in cells" :key="i">
          <rect
            v-if="on"
            :x="8 + (i % 5) * CELL"
            :y="8 + Math.floor(i / 5) * CELL"
            :width="CELL + 0.3"
            :height="CELL + 0.3"
            rx="0.8"
            fill="#fff"
            fill-opacity="0.94"
          />
        </template>
      </template>
    </svg>
  </span>
</template>
