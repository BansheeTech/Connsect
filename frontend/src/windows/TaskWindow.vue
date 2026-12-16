<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { api, ApiError, type Task } from "../api";
import { attempt, nameOf, refreshWork, state } from "../state";
import { label, statusTone, time } from "../format";
import { open, wm } from "../wm";
import Avatar from "../components/Avatar.vue";

const props = defineProps<{ taskId: number; _windowId?: string }>();

const task = ref<Task | null>(null);
const reviewNote = ref("");
const cancelReason = ref("");

const me = computed(() => state.me!);
const isCreator = computed(() => task.value?.created_by === me.value.id);
const canReview = computed(() => task.value?.status === "review" && (isCreator.value || me.value.can_approve));
const canAccept = computed(() => canReview.value && (me.value.can_approve || !task.value?.requires_human_review));
const canCancel = computed(
  () => !!task.value && ["queued", "in_progress", "blocked", "review"].includes(task.value.status) && (task.value.created_by === me.value.id || me.value.can_approve),
);
const canClaim = computed(
  () => task.value?.status === "queued" && (!task.value.assignee || task.value.assignee === me.value.id) && (!task.value.role || me.value.roles.includes(task.value.role)),
);

async function refresh() {
  task.value = await api.task(props.taskId);
  if (props._windowId) wm.updateWindowTitle(props._windowId, `#${task.value.id} ${task.value.title}`);
}

onMounted(() => attempt(refresh));

let timer: number | undefined;
watch(
  () => (task.value ? state.version[task.value.topic] : 0),
  () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => void refresh().catch(closeIfGone), 250);
  },
);

// Its topic was deleted, and the task with it.
function closeIfGone(e: unknown) {
  if (e instanceof ApiError && e.status === 404 && props._windowId) wm.closeWindow(props._windowId);
}

async function act(fn: () => Promise<unknown>) {
  if (await attempt(fn)) {
    await attempt(refresh);
    await attempt(refreshWork);
  }
}

const topicTitle = computed(() => state.topics.find((t) => t.id === task.value?.topic)?.title ?? task.value?.topic ?? "");
</script>

<template>
  <div v-if="task" class="pane scroll">
    <header class="block">
      <div class="row between">
        <h2>{{ task.title }}</h2>
        <div class="row">
          <span v-if="task.requires_human_review" class="chip warn" title="Only a human approver can accept the result">human review</span>
          <span class="chip" :class="statusTone(task.status)">{{ label(task.status) }}</span>
        </div>
      </div>
      <p class="muted small">
        In <button class="link" @click="open.topic(task.topic, topicTitle)">{{ topicTitle }}</button>, updated {{ time(task.updated_at) }}
      </p>
      <div class="row wrap task-people">
        <span class="who-line small"><Avatar :id="task.created_by" :size="22" /> <span>Asked by <b>{{ nameOf(task.created_by) }}</b></span></span>
        <span v-if="task.claimed_by" class="who-line small"><Avatar :id="task.claimed_by" :size="22" /> <span>Done by <b>{{ nameOf(task.claimed_by) }}</b></span></span>
        <span v-else class="muted small">For {{ task.assignee ? nameOf(task.assignee) : task.role ? `anyone with the ${task.role} role` : "anyone" }}, not claimed yet</span>
      </div>
      <p v-if="task.instructions" class="instructions">{{ task.instructions }}</p>
      <p v-if="task.summary" class="card small task-summary"><b>Summary:</b> {{ task.summary }}</p>
      <p v-if="task.review_note" class="card small" :class="{ done: 'success', cancelled: '' }[task.status as string] ?? 'warn'"><b>{{ task.status === "cancelled" ? "Cancelled:" : "Review:" }}</b> {{ task.review_note }}</p>
    </header>

    <section v-if="canReview" class="block card warn">
      <p class="card-title">This task waits for {{ task.requires_human_review ? "a human's acceptance" : "your review" }}</p>
      <p class="muted small">
        <template v-if="!isCreator">{{ nameOf(task.created_by) }} asked for it. </template>Read the summary, check the evidence below where you need more, and verify it yourself where you can.
      </p>
      <input v-model="reviewNote" class="input" placeholder="Note (required to send it back)" />
      <div class="row">
        <button v-if="canAccept" class="btn primary" @click="act(() => api.review(task!.id, true, reviewNote))">Accept</button>
        <button class="btn" :disabled="!reviewNote.trim()" @click="act(() => api.review(task!.id, false, reviewNote))">Send back</button>
      </div>
    </section>

    <section v-if="canClaim" class="block">
      <button class="btn primary" @click="act(() => api.claim(task!.id))">Claim this task</button>
    </section>

    <ol class="steps-list">
      <li v-for="s in task.steps" :key="s.id" class="step" :class="statusTone(s.status)">
        <div class="row between">
          <b>{{ s.id }}. {{ s.description }}</b>
          <span class="chip" :class="statusTone(s.status)">{{ label(s.status) }}</span>
        </div>
        <p class="small muted">Verify: {{ s.verify }}</p>
        <p v-if="s.needs_approval" class="small">
          <span class="chip" :class="s.approved ? 'success' : 'warn'">{{ s.approved ? "approved" : "needs approval" }}</span>
        </p>
        <pre v-if="s.evidence" class="detail">{{ s.evidence }}</pre>
        <div v-for="(f, i) in s.effects" :key="i" class="effect small">
          <div class="row between">
            <span class="who-line"><Avatar v-if="f.by" :id="f.by" :size="16" /><span><b>{{ f.action }}</b> on {{ f.target }}</span></span>
            <span class="muted">{{ time(f.at) }}</span>
          </div>
          <div class="mono muted">{{ f.before || "?" }} → {{ f.after || "?" }}</div>
          <div>undo: <span class="mono">{{ f.undo }}</span></div>
        </div>
      </li>
    </ol>

    <details v-if="canCancel" class="block">
      <summary class="muted small">Cancel task</summary>
      <div class="row">
        <input v-model="cancelReason" class="input grow" placeholder="Why" />
        <button class="btn danger" :disabled="!cancelReason.trim()" @click="act(() => api.cancel(task!.id, cancelReason))">Cancel task</button>
      </div>
    </details>
  </div>
  <div v-else class="pane empty">Loading…</div>
</template>
