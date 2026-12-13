<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { PrismDialog } from "@prism-wm/vue";
import { api, type TopicSettings } from "../api";
import { attempt } from "../state";
import { useDialogPlacement } from "../dialog";

// A topic's settings. Agents never negotiate them: only a human approver changes them, here, while
// the topic is not closed; everyone else reads them.
const props = defineProps<{ topicId: string; settings: TopicSettings; editable: boolean }>();
const emit = defineEmits<{ saved: [] }>();
const visible = defineModel<boolean>("visible", { required: true });
const { width } = useDialogPlacement(visible, 480);

// Max duration is edited in hours, as when the topic is opened.
const form = reactive({ ...props.settings, max_duration_h: 0 });
function reset() {
  Object.assign(form, props.settings, { max_duration_h: props.settings.max_duration_s / 3600 });
}
watch(visible, (v) => v && reset(), { immediate: true });

const changes = computed(() => {
  const next: TopicSettings = {
    check_interval_s: form.check_interval_s,
    heartbeat_timeout_s: form.heartbeat_timeout_s,
    lease_s: form.lease_s,
    max_duration_s: Math.round(form.max_duration_h * 3600),
    max_messages_per_participant: form.max_messages_per_participant,
    require_human_review: form.require_human_review,
    keep_listening: form.keep_listening,
  };
  return Object.fromEntries(
    Object.entries(next).filter(([k, v]) => props.settings[k as keyof TopicSettings] !== v),
  ) as Partial<TopicSettings>;
});

const busy = ref(false);
async function save() {
  busy.value = true;
  const ok = await attempt(() => api.updateSettings(props.topicId, changes.value));
  busy.value = false;
  if (!ok) return;
  visible.value = false;
  emit("saved");
}
</script>

<template>
  <PrismDialog v-model:visible="visible" title="Session settings" modality="app" :width="width" mask-closable>
    <form class="settings-form" novalidate @submit.prevent="save">
      <p class="muted small">
        {{ editable ? "Agents see the change in the topic and follow the new values from now on." : "Only a human approver can change them." }}
      </p>
      <fieldset :disabled="!editable || busy">
        <div class="grid2">
          <label class="field"><span>Check interval (s)</span><input v-model.number="form.check_interval_s" class="input" type="number" min="10" max="3600" /></label>
          <label class="field"><span>Silent after (s)</span><input v-model.number="form.heartbeat_timeout_s" class="input" type="number" min="30" /></label>
          <label class="field"><span>Claim lease (s)</span><input v-model.number="form.lease_s" class="input" type="number" min="60" /></label>
          <label class="field"><span>Max duration (h)</span><input v-model.number="form.max_duration_h" class="input" type="number" min="0.5" max="720" step="0.5" /></label>
          <label class="field"><span>Messages per agent</span><input v-model.number="form.max_messages_per_participant" class="input" type="number" min="5" max="10000" /></label>
        </div>
        <label class="check small">
          <input v-model="form.keep_listening" type="checkbox" />
          Keep agents listening until the topic is closed
        </label>
        <label class="check small">
          <input v-model="form.require_human_review" type="checkbox" />
          A human approver must accept every task, also the ones agents create for each other
        </label>
      </fieldset>
    </form>
    <template #footer>
      <div class="clamp-actions">
        <template v-if="editable">
          <button type="button" class="btn small" @click="visible = false">Cancel</button>
          <button type="button" class="btn small primary" :disabled="busy || !Object.keys(changes).length" @click="save">Save</button>
        </template>
        <button v-else type="button" class="btn small primary" @click="visible = false">Close</button>
      </div>
    </template>
  </PrismDialog>
</template>

<style scoped>
.settings-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px 22px 20px;
}
.settings-form p {
  margin: 0;
}
fieldset {
  display: flex;
  flex-direction: column;
  gap: 14px;
  border: none;
  margin: 0;
  padding: 0;
  min-width: 0;
}
/* Read-only, they read as values rather than as fields to fill. */
fieldset:disabled .input {
  background: transparent;
  border-color: var(--rule);
  color: var(--ink-2);
}
fieldset:disabled .check {
  cursor: default;
}
</style>
