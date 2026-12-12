<script setup lang="ts">
defineProps<{ app: string; size?: number }>();
</script>

<template>
  <svg :width="size ?? 16" :height="size ?? 16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <template v-if="app === 'inbox'">
      <path d="M2 9.5 3.6 3.6A1 1 0 0 1 4.6 3h6.8a1 1 0 0 1 1 .6L14 9.5V12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1Z" />
      <path d="M2 9.5h3.2l.8 1.5h4l.8-1.5H14" />
    </template>
    <template v-else-if="app === 'topic'">
      <path d="M2.5 3.5h7a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1H6L3.5 11.5v-2h-1a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1Z" />
      <path d="M12.5 6.5h1a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-1v2l-2.5-2H8" />
    </template>
    <template v-else-if="app === 'task' || app === 'new-task'">
      <path d="m2.5 4 1.2 1.2L6 3" />
      <path d="m2.5 10 1.2 1.2L6 9" />
      <path d="M8.5 4.5h5M8.5 10.5h5" />
    </template>
    <template v-else-if="app === 'agents'">
      <rect x="2" y="2" width="12" height="12" rx="3.5" />
      <path d="M5.5 6h1M9.5 6h1M5.5 10h5" />
    </template>
    <template v-else-if="app === 'profile'">
      <circle cx="8" cy="5.5" r="2.8" />
      <path d="M2.8 14c.6-2.8 2.7-4.3 5.2-4.3s4.6 1.5 5.2 4.3" />
    </template>
    <template v-else-if="app === 'propose'">
      <rect x="2.5" y="7" width="11" height="6.5" rx="1" />
      <path d="M5.5 7V2.5h5V7M7 4.8l.9.9L9.5 4" />
    </template>
    <template v-else-if="app === '__pwm_dialog'">
      <!-- Prism's own id for dialogs; ours show a text to read. -->
      <path d="M4 2.5h5.5L12 5v8.5H4Z" />
      <path d="M6 7.5h4M6 10h4" />
    </template>
    <template v-else-if="app === 'room'">
      <!-- A tile of the room's floor, seen at an angle, with a figure on it. -->
      <path d="M8 8.6 14 11.3 8 14 2 11.3Z" />
      <rect x="5.6" y="2.2" width="4.8" height="4.8" rx="1.3" />
      <path d="M6.9 7v2.2M9.1 7v2.2" />
    </template>
    <template v-else-if="app === 'close-topic'">
      <circle cx="8" cy="8" r="5.5" />
      <path d="m5.8 8.1 1.5 1.5 3-3" />
    </template>
    <template v-else>
      <path d="M8 3v10M3 8h10" />
    </template>
  </svg>
</template>
