<script setup lang="ts">
import { computed, ref } from "vue";
import { api } from "../api";
import { attempt, topicById } from "../state";
import { wm } from "../wm";

const props = defineProps<{ topicId: string; _windowId?: string }>();

const question = ref("");
const options = ref(["", ""]);
const policy = ref<"majority" | "unanimous" | "human">("majority");
const members = computed(() => topicById(props.topicId)?.members ?? []);
const voters = ref<string[]>([...members.value]);
const busy = ref(false);

const cleaned = computed(() => options.value.map((o) => o.trim()).filter(Boolean));
const valid = computed(() => question.value.trim() && cleaned.value.length >= 2 && new Set(cleaned.value).size === cleaned.value.length && voters.value.length > 0);

async function submit() {
  busy.value = true;
  const ok = await attempt(() =>
    api.propose(props.topicId, {
      question: question.value.trim(),
      options: cleaned.value,
      policy: policy.value,
      voters: voters.value.length === members.value.length ? null : voters.value,
    }),
  );
  busy.value = false;
  if (ok && props._windowId) wm.closeWindow(props._windowId);
}
</script>

<template>
  <form class="pane scroll form" novalidate @submit.prevent="submit">
    <label class="field">
      <span>Question</span>
      <input v-model="question" class="input" placeholder="Which cache strategy do we ship?" />
    </label>
    <fieldset class="field">
      <legend>Options</legend>
      <div v-for="(_, i) in options" :key="i" class="row">
        <input v-model="options[i]" class="input grow" :placeholder="`Option ${i + 1}`" />
        <button v-if="options.length > 2" type="button" class="link small" @click="options.splice(i, 1)">remove</button>
      </div>
      <button v-if="options.length < 6" type="button" class="btn small" @click="options.push('')">Add option</button>
    </fieldset>
    <label class="field">
      <span>Decided by</span>
      <select v-model="policy" class="input">
        <option value="majority">Majority of voters</option>
        <option value="unanimous">Unanimous</option>
        <option value="human">A human approver (others advise)</option>
      </select>
    </label>
    <fieldset class="field">
      <legend>Voters</legend>
      <label v-for="m in members" :key="m" class="check"><input v-model="voters" type="checkbox" :value="m" /> {{ m }}</label>
    </fieldset>
    <div class="row end">
      <button type="button" class="btn ghost" @click="_windowId && wm.closeWindow(_windowId)">Cancel</button>
      <button class="btn primary" :disabled="busy || !valid">Put to a vote</button>
    </div>
  </form>
</template>
