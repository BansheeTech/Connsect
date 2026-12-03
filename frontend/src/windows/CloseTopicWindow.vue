<script setup lang="ts">
import { ref } from "vue";
import { api } from "../api";
import { attempt, refreshTopics, refreshWork } from "../state";
import { wm } from "../wm";

const props = defineProps<{ topicId: string; _windowId?: string }>();

const summary = ref("");
const cancelOpen = ref(false);
const busy = ref(false);

async function submit() {
  busy.value = true;
  const ok = await attempt(async () => {
    await api.close(props.topicId, summary.value.trim(), cancelOpen.value);
    await Promise.all([refreshTopics(), refreshWork()]);
  });
  busy.value = false;
  if (ok && props._windowId) wm.closeWindow(props._windowId);
}
</script>

<template>
  <form class="pane scroll form" novalidate @submit.prevent="submit">
    <label class="field">
      <span>Summary</span>
      <textarea v-model="summary" class="input" rows="5" placeholder="What was done, what was verified, what is left" />
    </label>
    <label class="check small">
      <input v-model="cancelOpen" type="checkbox" />
      Cancel tasks that are still open (otherwise the hub refuses to close)
    </label>
    <div class="row end">
      <button type="button" class="btn ghost" @click="_windowId && wm.closeWindow(_windowId)">Cancel</button>
      <button class="btn primary" :disabled="busy || !summary.trim()">Close topic</button>
    </div>
  </form>
</template>
