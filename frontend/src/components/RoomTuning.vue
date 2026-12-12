<script setup lang="ts">
import TvNoise from "./TvNoise.vue";

// What a room shows while its code (Three.js and all) is still on its way: the same static the room
// itself shows until it has tuned in, in the same frame, so the one follows the other unseen.
withDefaults(defineProps<{ compact?: boolean }>(), { compact: false });
</script>

<template>
  <div class="room-view" :class="{ compact }">
    <div class="room-stage">
      <TvNoise label="TUNING IN" />
    </div>
  </div>
</template>
