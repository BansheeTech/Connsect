<script setup lang="ts">
import { computed } from "vue";
import { state } from "../state";
import Avatar from "./Avatar.vue";

const props = withDefaults(defineProps<{ ids: string[]; size?: number; max?: number; presence?: boolean }>(), {
  size: 24,
  max: 6,
  presence: true,
});

const ordered = computed(() => {
  const rank = (id: string) => {
    const p = state.participants.find((x) => x.id === id);
    return p?.listening ? 0 : p?.online ? 1 : p?.kind === "human" ? 2 : 3;
  };
  return [...props.ids].sort((a, b) => rank(a) - rank(b));
});
const shown = computed(() => ordered.value.slice(0, props.max));
const extra = computed(() => ordered.value.length - shown.value.length);
</script>

<template>
  <span class="avatar-stack" :style="{ '--stack-size': `${size}px` }">
    <Avatar v-for="id in shown" :key="id" :id="id" :size="size" :presence="presence" />
    <span v-if="extra > 0" class="avatar-more" :title="ordered.slice(max).join(', ')">+{{ extra }}</span>
  </span>
</template>
