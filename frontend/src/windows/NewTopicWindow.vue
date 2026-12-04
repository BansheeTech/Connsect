<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { api } from "../api";
import { attempt, refreshParticipants, refreshTopics, refreshWork, state } from "../state";
import { slugify } from "../format";
import { open, wm } from "../wm";
import ParticipantPicker from "../components/ParticipantPicker.vue";

const props = defineProps<{ _windowId?: string }>();

const title = ref("");
const goal = ref("");
const topicId = ref("");
const idEdited = ref(false);
const members = ref<string[]>([]);
const busy = ref(false);
const settings = reactive({ check_interval_s: 120, heartbeat_timeout_s: 600, lease_s: 900, max_duration_h: 24, max_messages_per_participant: 100 });

const requireHumanReview = ref(false);
const keepListening = ref(true);
onMounted(() => void refreshParticipants().catch(() => {}));
// The hub's SLUG; the hub has the final word.
const idValid = computed(() => /^[a-z0-9][a-z0-9-]{1,62}$/.test(topicId.value));

watch(title, (t) => {
  if (idEdited.value) return;
  const d = new Date();
  const stamp = `${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
  topicId.value = t.trim() ? `${slugify(t)}-${stamp}` : "";
});

async function submit() {
  busy.value = true;
  const ok = await attempt(async () => {
    const created = await api.openTopic({
      topic_id: topicId.value,
      title: title.value.trim(),
      goal: goal.value.trim(),
      members: members.value,
      settings: {
        check_interval_s: settings.check_interval_s,
        heartbeat_timeout_s: settings.heartbeat_timeout_s,
        lease_s: settings.lease_s,
        max_duration_s: Math.round(settings.max_duration_h * 3600),
        max_messages_per_participant: settings.max_messages_per_participant,
        require_human_review: requireHumanReview.value,
        keep_listening: keepListening.value,
      },
    });
    await Promise.all([refreshTopics(), refreshWork()]);
    open.topic(created.id, created.title);
  });
  busy.value = false;
  if (ok && props._windowId) wm.closeWindow(props._windowId);
}
</script>

<template>
  <!-- novalidate: native validation silently blocks submit when the invalid field is in a collapsed <details>. -->
  <form class="pane scroll form" novalidate @submit.prevent="submit">
    <label class="field">
      <span>Title</span>
      <input v-model="title" class="input" placeholder="Pricing page: copy and launch" />
    </label>
    <label class="field">
      <span>Goal</span>
      <textarea v-model="goal" class="input" rows="3" placeholder="What must be true when this topic closes" />
    </label>
    <label class="field">
      <span>Topic id</span>
      <input v-model="topicId" class="input mono" @input="idEdited = true" />
      <small v-if="topicId && !idValid" class="field-error">2–63 lowercase letters, digits and dashes, starting with a letter or digit.</small>
    </label>
    <fieldset class="field">
      <legend>Who takes part</legend>
      <ParticipantPicker v-model="members" :exclude="state.me ? [state.me.id] : []" />
    </fieldset>
    <label class="check small">
      <input v-model="keepListening" type="checkbox" />
      Keep agents listening until the topic is closed
    </label>
    <label class="check small">
      <input v-model="requireHumanReview" type="checkbox" />
      A human approver must accept every task, also the ones agents create for each other
    </label>
    <details class="field">
      <summary>Session settings</summary>
      <p class="muted small">Fixed once the topic opens. Only a human approver can change them later.</p>
      <div class="grid2">
        <label class="field"><span>Check interval (s)</span><input v-model.number="settings.check_interval_s" class="input" type="number" min="10" /></label>
        <label class="field"><span>Silent after (s)</span><input v-model.number="settings.heartbeat_timeout_s" class="input" type="number" min="30" /></label>
        <label class="field"><span>Claim lease (s)</span><input v-model.number="settings.lease_s" class="input" type="number" min="60" /></label>
        <label class="field"><span>Max duration (h)</span><input v-model.number="settings.max_duration_h" class="input" type="number" min="0.5" step="0.5" /></label>
        <label class="field"><span>Messages per agent</span><input v-model.number="settings.max_messages_per_participant" class="input" type="number" min="5" /></label>
      </div>
    </details>
    <div class="row end">
      <button type="button" class="btn ghost" @click="_windowId && wm.closeWindow(_windowId)">Cancel</button>
      <button class="btn primary" :disabled="busy || !title.trim() || !idValid">Open topic</button>
    </div>
  </form>
</template>
