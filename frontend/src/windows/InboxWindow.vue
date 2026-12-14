<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from "vue";
import { api, type Topic } from "../api";
import { attempt, nameOf, participant, refreshWork, state } from "../state";
import { label, statusTone, time } from "../format";
import { plainText } from "../markdown";
import { open } from "../wm";
import Avatar from "../components/Avatar.vue";
import AvatarStack from "../components/AvatarStack.vue";
import CancelQuestion from "../components/CancelQuestion.vue";

defineProps<{ _windowId?: string }>();

const notes = reactive<Record<number, string>>({});
const work = computed(() => state.work);
const newestFirst = (a: string | null, b: string | null) => (b ?? "").localeCompare(a ?? "");
const openTopics = computed(() =>
  state.topics.filter((t) => t.status !== "closed").sort((a, b) => newestFirst(a.last_activity, b.last_activity)),
);
// The inbox lists the latest closed topics; the rest stay one click away, with a filter by title or summary.
const RECENT_CLOSED = 8;
const showAllClosed = ref(false);
const closedFilter = ref("");
const allClosed = computed(() =>
  state.topics.filter((t) => t.status === "closed").sort((a, b) => newestFirst(a.closed_at, b.closed_at)),
);
const closedTopics = computed(() => {
  if (!showAllClosed.value) return allClosed.value.slice(0, RECENT_CLOSED);
  const words = closedFilter.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return allClosed.value;
  return allClosed.value.filter((t) => {
    const text = `${t.title} ${t.close_summary ?? ""}`.toLowerCase();
    return words.every((w) => text.includes(w));
  });
});

function toggleAllClosed() {
  showAllClosed.value = !showAllClosed.value;
  closedFilter.value = "";
}

function agentsIn(t: Topic): string[] {
  const agents = t.members.filter((id) => participant(id)?.kind !== "human");
  return agents.length ? agents : t.members;
}

function presenceLine(t: Topic): string {
  const agents = t.members.filter((id) => participant(id)?.kind === "agent");
  if (!agents.length) return "no agents";
  const listening = agents.filter((id) => participant(id)?.listening).length;
  return listening ? `${listening} of ${agents.length} listening` : "none listening";
}

function taskLine(t: Topic): string {
  const { open: pending, done } = t.tasks;
  if (!pending && !done) return "no tasks yet";
  return [pending && `${pending} open`, done && `${done} done`].filter(Boolean).join(", ");
}

const nothingWaiting = computed(() => {
  const w = work.value;
  return !w || (!w.to_review.length && !w.questions_for_me.length && !w.votes_for_me.length && !w.approvals_to_decide.length && !w.claimable_tasks.length && !w.my_tasks.length);
});

async function act(fn: () => Promise<unknown>) {
  if (await attempt(fn)) await attempt(refreshWork);
}

function titleOf(topicId: string): string {
  return state.topics.find((t) => t.id === topicId)?.title ?? topicId;
}

// A topic window can send a question or proposal here: scroll to its card and mark it for a moment.
// The card may not be listed yet while the inbox loads, so this runs again when the work changes.
const paneEl = ref<HTMLElement | null>(null);
watch(
  () => [state.inboxFocus?.n, work.value],
  async () => {
    const focus = state.inboxFocus;
    if (!focus) return;
    await nextTick();
    const selector = focus.question !== undefined ? `[data-question="${focus.question}"]` : `[data-proposal="${focus.proposal}"]`;
    const card = paneEl.value?.querySelector<HTMLElement>(selector);
    if (!card) return;
    state.inboxFocus = null;
    card.scrollIntoView({ block: "center", behavior: "smooth" });
    card.classList.remove("flash");
    void card.offsetWidth;
    card.classList.add("flash");
  },
  { immediate: true },
);
</script>

<template>
  <div ref="paneEl" class="pane scroll">
    <section v-if="work?.approvals_to_decide.length" class="block">
      <h3>Approvals</h3>
      <article v-for="a in work.approvals_to_decide" :key="a.id" class="card warn">
        <div class="card-head">
          <Avatar :id="a.requested_by" :size="28" />
          <span class="grow">
            <span class="card-title block-line">{{ nameOf(a.requested_by) }} asks to run step {{ a.step_id }} of task #{{ a.task_id }}</span>
            <span class="muted small block-line">{{ titleOf(a.topic) }}</span>
          </span>
        </div>
        <p>{{ a.reason }}</p>
        <input v-model="notes[a.id]" class="input" placeholder="Note (optional)" />
        <div class="row">
          <button class="btn primary" @click="act(() => api.decide(a.id, true, notes[a.id] ?? ''))">Approve</button>
          <button class="btn danger" @click="act(() => api.decide(a.id, false, notes[a.id] ?? ''))">Deny</button>
          <button class="btn ghost" @click="open.task(a.task_id)">Open task</button>
        </div>
      </article>
    </section>

    <section v-if="work?.questions_for_me.length" class="block">
      <h3>Questions for you</h3>
      <article v-for="q in work.questions_for_me" :key="q.id" class="card" :data-question="q.id">
        <div class="card-head">
          <Avatar :id="q.from" :size="28" />
          <span class="grow">
            <span class="card-title block-line">{{ nameOf(q.from) }} asks</span>
            <span class="muted small block-line">{{ titleOf(q.topic) }}</span>
          </span>
        </div>
        <p>{{ q.question }}</p>
        <div class="row wrap">
          <button v-for="o in q.options" :key="o" class="btn option wraps" @click="act(() => api.answer(q.id, o))"><span>{{ o }}</span></button>
        </div>
        <div class="row">
          <CancelQuestion label="Turn down" @confirm="(reason) => act(() => api.cancelQuestion(q.id, reason))" />
        </div>
      </article>
    </section>

    <section v-if="work?.votes_for_me.length" class="block">
      <h3>Your vote</h3>
      <article v-for="p in work.votes_for_me" :key="p.id" class="card" :data-proposal="p.id">
        <p class="muted small">{{ titleOf(p.topic) }}</p>
        <p class="card-title">{{ p.question }}</p>
        <div class="row wrap">
          <button v-for="o in p.options" :key="o" class="btn option wraps" @click="act(() => api.vote(p.id, o))"><span>{{ o }}</span></button>
        </div>
      </article>
    </section>

    <section v-if="work?.to_review.length" class="block">
      <h3>To review</h3>
      <button v-for="t in work.to_review" :key="t.id" class="list-item" @click="open.task(t.id, t.title)">
        <Avatar :id="t.created_by" :size="28" />
        <span class="grow">
          <span class="block-line">#{{ t.id }} {{ t.title }}</span>
          <span class="muted small block-line">Asked by {{ nameOf(t.created_by) }} in {{ titleOf(t.topic) }}</span>
        </span>
        <span v-if="t.requires_human_review" class="chip warn">needs a human</span>
      </button>
    </section>

    <section v-if="work?.my_tasks.length || work?.claimable_tasks.length" class="block">
      <h3>Tasks</h3>
      <button v-for="t in work?.my_tasks" :key="t.id" class="list-item" @click="open.task(t.id, t.title)">
        <span>#{{ t.id }} {{ t.title }}</span>
        <span class="chip" :class="statusTone(t.status)">{{ label(t.status) }}</span>
      </button>
      <div v-for="t in work?.claimable_tasks" :key="t.id" class="list-item static">
        <button class="link" @click="open.task(t.id, t.title)">#{{ t.id }} {{ t.title }}</button>
        <button class="btn small" @click="act(() => api.claim(t.id))">Claim</button>
      </div>
    </section>

    <p v-if="nothingWaiting" class="empty">Nothing waits on you right now.</p>

    <section class="block">
      <div class="row between">
        <h3>Topics</h3>
        <button class="btn small primary" @click="open.newTopic()">New topic</button>
      </div>
      <p v-if="!openTopics.length" class="muted small">No open topics yet.</p>
      <button v-for="t in openTopics" :key="t.id" class="list-item topic-row" @click="open.topic(t.id, t.title)">
        <span class="topic-row-head">
          <span class="card-title grow ellipsis">{{ t.title }}</span>
          <span v-if="t.status !== 'open'" class="chip" :class="statusTone(t.status)">{{ t.status }}</span>
          <span v-if="state.unread[t.id]" class="badge" :title="`${state.unread[t.id]} new`">{{ state.unread[t.id] }}</span>
        </span>
        <span v-if="t.goal" class="muted small ellipsis">{{ plainText(t.goal) }}</span>
        <span class="topic-row-meta">
          <AvatarStack :ids="agentsIn(t)" :size="24" :max="5" />
          <span class="muted small grow ellipsis">{{ presenceLine(t) }}</span>
          <span class="muted small topic-row-facts">{{ taskLine(t) }} · {{ time(t.last_activity) }}</span>
        </span>
      </button>
    </section>

    <section v-if="allClosed.length" class="block">
      <div class="row between">
        <h4>{{ showAllClosed ? `Closed topics (${allClosed.length})` : "Recently closed" }}</h4>
        <button v-if="allClosed.length > RECENT_CLOSED" class="btn small ghost" @click="toggleAllClosed">
          {{ showAllClosed ? "Show recent" : `Show all (${allClosed.length})` }}
        </button>
      </div>
      <input v-if="showAllClosed" v-model="closedFilter" class="input small" placeholder="Filter by title or summary" />
      <p v-if="!closedTopics.length" class="muted small">No closed topic matches.</p>
      <div v-else class="closed-rows">
        <button v-for="t in closedTopics" :key="t.id" class="closed-row" @click="open.topic(t.id, t.title)">
          <span class="grow">
            <span class="closed-row-title ellipsis">{{ t.title }}</span>
            <span v-if="t.close_summary" class="muted small ellipsis">{{ plainText(t.close_summary) }}</span>
          </span>
          <span class="closed-row-side">
            <AvatarStack :ids="agentsIn(t)" :size="18" :max="4" :presence="false" />
            <time class="muted small" :title="t.closed_at ?? ''">{{ time(t.closed_at) }}</time>
          </span>
        </button>
      </div>
    </section>
  </div>
</template>
