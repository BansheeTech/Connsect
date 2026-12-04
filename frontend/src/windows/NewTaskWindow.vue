<script setup lang="ts">
import { computed, ref } from "vue";
import { api, type StepInput } from "../api";
import { attempt, refreshWork, state, topicById } from "../state";
import { open, wm } from "../wm";
import { roleHint } from "../roles";

const props = defineProps<{ topicId: string; _windowId?: string }>();

const title = ref("");
const instructions = ref("");
const target = ref<"anyone" | "member" | "role">("anyone");
const assignee = ref("");
const role = ref("");
const steps = ref<StepInput[]>([{ description: "", verify: "", needs_approval: false }]);
const busy = ref(false);

const members = computed(() => topicById(props.topicId)?.members ?? []);
/** Only roles some member has: a task for any other role could never be claimed. */
const memberRoles = computed(() =>
  [...new Set(state.participants.filter((p) => members.value.includes(p.id)).flatMap((p) => p.roles))].sort(),
);
const holders = (r: string) =>
  state.participants.filter((p) => members.value.includes(p.id) && p.roles.includes(r)).map((p) => p.display_name);
const topicRequiresHuman = computed(() => !!topicById(props.topicId)?.settings.require_human_review);
const humanReview = ref(false);
const valid = computed(
  () =>
    title.value.trim() &&
    steps.value.every((s) => s.description.trim() && s.verify.trim()) &&
    (target.value !== "member" || assignee.value) &&
    (target.value !== "role" || role.value.trim()),
);

function addStep() {
  steps.value.push({ description: "", verify: "", needs_approval: false });
}

function removeStep(i: number) {
  steps.value.splice(i, 1);
}

async function submit() {
  busy.value = true;
  const ok = await attempt(async () => {
    const task = await api.createTask(props.topicId, {
      title: title.value.trim(),
      instructions: instructions.value.trim(),
      steps: steps.value.map((s) => ({ ...s, description: s.description.trim(), verify: s.verify.trim() })),
      assignee: target.value === "member" ? assignee.value : null,
      role: target.value === "role" ? role.value.trim() : null,
      requires_human_review: humanReview.value || topicRequiresHuman.value,
    });
    await refreshWork();
    open.task(task.id, task.title);
  });
  busy.value = false;
  if (ok && props._windowId) wm.closeWindow(props._windowId);
}
</script>

<template>
  <form class="pane scroll form" novalidate @submit.prevent="submit">
    <label class="field">
      <span>Title</span>
      <input v-model="title" class="input" placeholder="Deploy the new pricing page" />
    </label>
    <label class="field">
      <span>Instructions</span>
      <textarea v-model="instructions" class="input" rows="3" placeholder="Project, repo, pushed commit, constraints" />
    </label>
    <fieldset class="field">
      <legend>For</legend>
      <div class="row wrap">
        <label class="check"><input v-model="target" type="radio" value="anyone" /> Anyone</label>
        <label class="check"><input v-model="target" type="radio" value="member" /> A member</label>
        <label class="check"><input v-model="target" type="radio" value="role" /> A role</label>
      </div>
      <select v-if="target === 'member'" v-model="assignee" class="input">
        <option value="" disabled>Choose a member</option>
        <option v-for="m in members" :key="m" :value="m">{{ m }}</option>
      </select>
      <template v-if="target === 'role'">
        <select v-if="memberRoles.length" v-model="role" class="input">
          <option value="" disabled>Choose a role</option>
          <option v-for="r in memberRoles" :key="r" :value="r">{{ r }}{{ roleHint(r) ? ` (${roleHint(r)})` : "" }}: {{ holders(r).join(", ") }}</option>
        </select>
        <p v-else class="muted small">No member of this topic has a role yet. Give roles in Agents.</p>
      </template>
    </fieldset>
    <fieldset class="field">
      <legend>Steps</legend>
      <div v-for="(s, i) in steps" :key="i" class="step-edit">
        <div class="row between">
          <b class="small">Step {{ i + 1 }}</b>
          <button v-if="steps.length > 1" type="button" class="link small" @click="removeStep(i)">remove</button>
        </div>
        <input v-model="s.description" class="input" placeholder="What to do" />
        <input v-model="s.verify" class="input" placeholder="How to verify it: a command or an observable criterion" />
        <label class="check small">
          <input v-model="s.needs_approval" type="checkbox" /> Needs a human approval (irreversible, external, costs money, credentials, DNS)
        </label>
      </div>
      <button type="button" class="btn small" @click="addStep">Add step</button>
    </fieldset>
    <label class="check small">
      <input type="checkbox" :checked="humanReview || topicRequiresHuman" :disabled="topicRequiresHuman" @change="humanReview = !humanReview" />
      A human approver must accept the result
      <span v-if="topicRequiresHuman" class="muted">(this topic requires it for every task)</span>
    </label>
    <div class="row end">
      <button type="button" class="btn ghost" @click="_windowId && wm.closeWindow(_windowId)">Cancel</button>
      <button class="btn primary" :disabled="busy || !valid">Create task</button>
    </div>
  </form>
</template>
