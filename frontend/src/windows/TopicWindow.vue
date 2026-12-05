<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { api, type HubEvent, type SharedFile, type TopicStatus } from "../api";
import { attempt, loadTimeline, nameOf, participant, refreshParticipants, refreshTopics, refreshWork, state, toast } from "../state";
import { copy } from "../connect";
import { clientLabel, clock, describe, fileSize, label, mentionsIn, statusTone, time } from "../format";
import { open, wm } from "../wm";
import ParticipantPicker from "../components/ParticipantPicker.vue";
import Avatar from "../components/Avatar.vue";
import AvatarStack from "../components/AvatarStack.vue";
import ClampedText from "../components/ClampedText.vue";
import SideChoice from "../components/SideChoice.vue";
import CancelQuestion from "../components/CancelQuestion.vue";
import ConfirmDialog from "../components/ConfirmDialog.vue";

const props = defineProps<{ topicId: string; _windowId?: string }>();
// The goal and the close summary are already in the window; in the timeline they stay short.
const LONG_TEXT_EVENTS = new Set(["topic.opened", "topic.closed"]);

const copiedId = ref(false);
async function copyId() {
  if (!(await copy(props.topicId))) return toast("Could not copy: select the id and copy it by hand");
  copiedId.value = true;
  window.setTimeout(() => (copiedId.value = false), 2000);
}

const status = ref<TopicStatus | null>(null);
const loading = ref(true);
const draft = ref("");
const sending = ref(false);
const timelineEl = ref<HTMLElement | null>(null);
const approvalNotes = reactive<Record<number, string>>({});

const me = computed(() => state.me!);
const topic = computed(() => status.value?.topic);
const events = computed<HubEvent[]>(() => state.timelines[props.topicId] ?? []);
const members = computed(() => topic.value?.members ?? []);
const closed = computed(() => topic.value?.status === "closed");
const canClose = computed(() => !!topic.value && !closed.value && (topic.value.created_by === me.value.id || me.value.can_approve));
const kindOf = (id: string) => participant(id)?.kind ?? "agent";

function continues(i: number): boolean {
  const e = events.value[i];
  const prev = events.value[i - 1];
  return !!prev && prev.type === "note" && e.type === "note" && prev.actor === e.actor && Date.parse(e.at) - Date.parse(prev.at) < 5 * 60_000;
}

async function refresh() {
  status.value = await api.topic(props.topicId);
  if (props._windowId && status.value) wm.updateWindowTitle(props._windowId, status.value.topic.title);
}

function scrollToEnd(force = false) {
  const el = timelineEl.value;
  if (!el) return;
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  if (force || nearBottom) nextTick(() => (el.scrollTop = el.scrollHeight));
}

onMounted(async () => {
  await attempt(() => Promise.all([loadTimeline(props.topicId), refresh()]));
  loading.value = false;
  state.unread[props.topicId] = 0;
  await nextTick();
  scrollToEnd(true);
});

let timer: number | undefined;
// No event says an agent stopped waiting, so while the topic keeps its agents listening the window
// polls its status and warns about any agent that has not called the hub for a while.
const DEAF_AFTER_MS = 2 * 60_000;
const now = ref(Date.now());
const keepsListening = computed(() => !!topic.value && !closed.value && topic.value.settings.keep_listening);
const ticker = window.setInterval(() => {
  now.value = Date.now();
  if (keepsListening.value) void refresh().catch(() => {});
}, 30_000);
onUnmounted(() => {
  window.clearInterval(ticker);
  window.clearTimeout(timer);
});

const deaf = computed(() => {
  if (!keepsListening.value || !status.value) return [];
  return status.value.members
    .filter((m) => m.kind === "agent" && !m.listening)
    .map((m) => {
      const seen = [m.listened_at, m.last_seen].filter((t): t is string => !!t).map(Date.parse);
      return { id: m.id, name: m.display_name, since: seen.length ? Math.max(...seen) : null };
    })
    .filter((d) => d.since === null || now.value - d.since > DEAF_AFTER_MS);
});

// Folding the warning holds only for the agents it named: when another stops listening, or one comes
// back, it unfolds again so a new problem is not hidden.
const warnKey = `connsect.warn-folded.${props.topicId}`;
const foldedFor = ref(localStorage.getItem(warnKey));
const deafIds = computed(() => deaf.value.map((d) => d.id).sort().join(" "));
const warnFolded = computed(() => !!deafIds.value && foldedFor.value === deafIds.value);
const warnEl = ref<HTMLElement | null>(null);
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

async function toggleWarn() {
  const el = warnEl.value;
  const from = el?.offsetHeight ?? 0;
  foldedFor.value = warnFolded.value ? null : deafIds.value;
  if (foldedFor.value) localStorage.setItem(warnKey, foldedFor.value);
  else localStorage.removeItem(warnKey);
  if (!el || reducedMotion.matches) return;
  // The text swaps at once; the box follows to its new height and the new text fades in.
  await nextTick();
  const motion = { duration: 220, easing: "cubic-bezier(0.2, 0, 0, 1)" };
  el.animate([{ height: `${from}px` }, { height: `${el.offsetHeight}px` }], motion);
  for (const line of el.querySelectorAll("p")) {
    line.animate([{ opacity: 0, transform: "translateY(4px)" }, { opacity: 1, transform: "none" }], motion);
  }
}

watch(
  () => state.version[props.topicId],
  () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => void refresh().catch(() => {}), 250);
  },
);
watch(() => events.value.length, () => scrollToEnd());

async function send() {
  const text = draft.value.trim();
  if (!text || sending.value) return;
  sending.value = true;
  if (await attempt(() => api.note(props.topicId, text, mentionsIn(text, members.value)))) draft.value = "";
  sending.value = false;
  scrollToEnd(true);
}

const composerEl = ref<HTMLTextAreaElement | null>(null);
const mention = ref<{ start: number; query: string } | null>(null);
const mentionIndex = ref(0);

const mentionOptions = computed(() => {
  const m = mention.value;
  if (!m || !status.value) return [];
  const q = m.query.toLowerCase();
  return status.value.members
    .filter((x) => x.id !== me.value.id && (x.id.includes(q) || x.display_name.toLowerCase().includes(q)))
    .sort((a, b) => Number(b.id.startsWith(q)) - Number(a.id.startsWith(q)) || a.display_name.localeCompare(b.display_name))
    .slice(0, 6);
});

function trackMention() {
  const el = composerEl.value;
  if (!el || el.selectionStart !== el.selectionEnd) return void (mention.value = null);
  const found = el.value.slice(0, el.selectionStart).match(/(?:^|\s)@([a-z0-9-]*)$/i);
  mention.value = found ? { start: el.selectionStart - found[1].length - 1, query: found[1] } : null;
  mentionIndex.value = 0;
}

function pickMention(id: string) {
  const el = composerEl.value;
  const m = mention.value;
  if (!el || !m) return;
  const insert = `@${id} `;
  draft.value = draft.value.slice(0, m.start) + insert + draft.value.slice(el.selectionStart);
  mention.value = null;
  const caret = m.start + insert.length;
  nextTick(() => {
    el.focus();
    el.setSelectionRange(caret, caret);
  });
}

function onKey(e: KeyboardEvent) {
  const options = mentionOptions.value;
  if (options.length && !e.isComposing) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      mentionIndex.value = (mentionIndex.value + step + options.length) % options.length;
      return;
    }
    if (e.key === "Enter" || e.key === "Tab") {
      e.preventDefault();
      pickMention(options[mentionIndex.value].id);
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      mention.value = null;
      return;
    }
  }
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    void send();
  }
}

async function act(fn: () => Promise<unknown>) {
  if (await attempt(fn)) {
    await attempt(refresh);
    await attempt(refreshWork);
  }
}

function inInbox(target: { question: number } | { proposal: number }) {
  state.inboxFocus = { ...target, n: (state.inboxFocus?.n ?? 0) + 1 };
  open.inbox();
}

// Who it was asked to turns it down; who asked it, or a human approver, cancels it.
function cancelLabel(q: TopicStatus["open_questions"][number]): string | null {
  if (q.to === me.value.id) return "Turn down";
  return q.from === me.value.id || me.value.can_approve ? "Cancel question" : null;
}

const canVote = (p: TopicStatus["open_proposals"][number]) =>
  p.missing_votes.includes(me.value.id) || (p.policy === "human" && me.value.can_approve && !(me.value.id in p.votes));

type Member = TopicStatus["members"][number];

function memberDetails(m: Member): string {
  const presence =
    m.kind === "human"
      ? "person"
      : !m.joined
        ? m.online
          ? "connected, has not opened the topic yet"
          : "not joined yet"
        : m.listening
          ? "waiting for work"
          : m.silent
            ? `silent since ${time(m.last_seen)}`
            : m.online
              ? `active ${time(m.last_seen)}`
              : `last seen ${time(m.last_seen)}`;
  return [clientLabel(m.client), presence].filter(Boolean).join(" · ");
}

const exporting = ref<"md" | "pdf" | null>(null);
async function exportAs(format: "md" | "pdf") {
  exporting.value = format;
  await attempt(() => api.exportTopic(props.topicId, format));
  exporting.value = null;
}

const canManage = computed(() => !!topic.value && !closed.value && (topic.value.created_by === me.value.id || me.value.can_approve));
const adding = ref(false);
const toAdd = ref<string[]>([]);

async function addMembers() {
  for (const id of toAdd.value) if (!(await attempt(() => api.addMember(props.topicId, id)))) break;
  toAdd.value = [];
  adding.value = false;
  await attempt(refresh);
  await attempt(refreshTopics);
}

const removing = ref<string | null>(null);
const confirmingRemove = ref(false);

function askRemove(id: string) {
  removing.value = id;
  confirmingRemove.value = true;
}

async function removeMember() {
  const id = removing.value;
  if (!id) return;
  await act(() => api.removeMember(props.topicId, id));
  await attempt(refreshTopics);
}

// Files: dropped on the window or picked with the clip, shared with the topic one by one.
const uploading = ref<string[]>([]);
const dragging = ref(false);
let dragDepth = 0;
const fileInput = ref<HTMLInputElement | null>(null);
const canShare = computed(() => !!topic.value && !closed.value);
const maxMb = computed(() => Math.round(state.maxFileBytes / (1024 * 1024)));

async function share(list: Iterable<File>) {
  for (const f of list) {
    if (f.size > state.maxFileBytes) {
      toast(`${f.name} is larger than ${maxMb.value} MB`);
      continue;
    }
    uploading.value.push(f.name);
    const ok = await attempt(() => api.uploadFile(props.topicId, f));
    uploading.value.splice(uploading.value.indexOf(f.name), 1);
    if (ok) toast(`Shared ${f.name}`, "done");
  }
  await attempt(refresh);
}

const carriesFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes("Files");

function onDragEnter(e: DragEvent) {
  if (!canShare.value || !carriesFiles(e)) return;
  dragDepth++;
  dragging.value = true;
}

function onDragLeave() {
  if (dragDepth > 0 && --dragDepth === 0) dragging.value = false;
}

function onDrop(e: DragEvent) {
  dragDepth = 0;
  dragging.value = false;
  if (!canShare.value || !e.dataTransfer) return;
  const items = [...e.dataTransfer.items].filter((i) => i.kind === "file");
  const folders = items.filter((i) => i.webkitGetAsEntry?.()?.isDirectory).length;
  if (folders) toast("Folders are not shared: drop the files in them, or a zip of them");
  const picked = items.filter((i) => !i.webkitGetAsEntry?.()?.isDirectory).map((i) => i.getAsFile()).filter((f): f is File => !!f);
  void share(picked);
}

function onPick() {
  const input = fileInput.value;
  if (!input?.files?.length) return;
  void share([...input.files]);
  input.value = "";
}

const extension = (name: string) => (name.includes(".") ? name.split(".").pop()!.slice(0, 4).toUpperCase() : "") || "FILE";
const fileIds = computed(() => new Set((status.value?.files ?? []).map((f) => f.id)));
const canDelete = (f: SharedFile) => me.value.can_approve || (f.uploaded_by === me.value.id && !closed.value);

function onDragOver(e: DragEvent) {
  if (!canShare.value || !carriesFiles(e) || !e.dataTransfer) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = "copy";
}
const deleting = ref<SharedFile | null>(null);
const confirmingDelete = ref(false);

function askDelete(f: SharedFile) {
  deleting.value = f;
  confirmingDelete.value = true;
}

async function deleteFile() {
  const f = deleting.value;
  if (f) await act(() => api.deleteFile(f.id));
}

watch(adding, (on) => {
  if (on) void refreshParticipants().catch(() => {});
});
</script>

<template>
  <div class="topic" @dragenter="onDragEnter" @dragover="onDragOver" @dragleave="onDragLeave" @drop.prevent="onDrop">
    <div v-if="dragging" class="drop-overlay" aria-hidden="true">
      <div class="drop-card">
        <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 16V4M7 9l5-5 5 5" />
          <path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" />
        </svg>
        <b>Drop to share with this topic</b>
        <span class="muted small">Its members and their agents can read it. Up to {{ maxMb }} MB each; no secrets.</span>
      </div>
    </div>
    <header class="topic-head">
      <div class="grow">
        <div class="row">
          <h2>{{ topic?.title ?? topicId }}</h2>
          <span v-if="topic" class="chip" :class="statusTone(topic.status)">{{ topic.status }}</span>
        </div>
        <ClampedText v-if="topic?.goal" class="muted" :text="topic.goal" title="Goal" :owner-id="props._windowId" />
      </div>
      <AvatarStack v-if="members.length" :ids="members" :size="26" :max="6" />
      <div v-if="!closed" class="row">
        <button class="btn" @click="open.newTask(topicId)">New task</button>
        <button class="btn" @click="open.propose(topicId)">Propose</button>
        <button v-if="canClose" class="btn ghost" @click="open.closeTopic(topicId)">Close…</button>
      </div>
    </header>

    <div class="topic-body">
      <section class="timeline-col">
        <ol ref="timelineEl" class="timeline">
          <li v-if="loading" class="empty">Loading…</li>
          <template v-for="(e, i) in events" :key="e.seq">
            <li v-if="e.type === 'note'" class="ev" :class="{ cont: continues(i), mine: e.actor === me.id }">
              <div class="ev-mark"><Avatar v-if="!continues(i)" :id="e.actor" :size="32" /></div>
              <div>
                <div v-if="!continues(i)" class="ev-head">
                  <span class="ev-name">{{ nameOf(e.actor) }}</span>
                  <span v-if="e.data.mentions?.length" class="ev-to">to {{ e.data.mentions.map((m: string) => nameOf(m)).join(", ") }}</span>
                  <time class="ev-time" :title="e.at">{{ clock(e.at) }}</time>
                </div>
                <p class="note-text" :class="kindOf(e.actor) === 'human' ? 'voice-human' : 'voice-agent'">{{ e.data.text }}</p>
              </div>
            </li>
            <li v-else class="ev-sys" :class="describe(e).tone">
              <div class="ev-mark"><Avatar :id="e.actor" :size="18" :presence="false" /></div>
              <div>
                <span v-if="e.actor !== 'hub'" class="actor">{{ nameOf(e.actor) }}</span>
                {{ " " }}<span class="ev-text">{{ describe(e).text }}</span>
                <template v-if="describe(e).taskId">
                  {{ " " }}<button class="link small" @click="open.task(describe(e).taskId!)">Open task</button>
                </template>
                <template v-if="describe(e).file && fileIds.has(describe(e).file!.id)">
                  {{ " " }}<button class="link small" @click="attempt(() => api.downloadFile(describe(e).file!))">Download</button>
                </template>
                <div v-if="describe(e).detail && LONG_TEXT_EVENTS.has(e.type)" class="detail">
                  <ClampedText :text="describe(e).detail!" :title="e.type === 'topic.opened' ? 'Goal' : 'Close summary'" :lines="2" :owner-id="props._windowId" />
                </div>
                <pre v-else-if="describe(e).detail" class="detail">{{ describe(e).detail }}</pre>
              </div>
              <time class="ev-time" :title="e.at">{{ clock(e.at) }}</time>
            </li>
          </template>
        </ol>
        <Transition name="warn">
        <div v-if="deaf.length" ref="warnEl" class="listen-warn" :class="{ folded: warnFolded }" role="status">
          <button
            type="button"
            class="warn-toggle"
            :aria-expanded="!warnFolded"
            :title="warnFolded ? 'Show who is not listening' : 'Fold this warning'"
            @click="toggleWarn"
          >
            <!-- The bar lies down over the line for −, and stands up for +. -->
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true">
              <path d="M2 6h8" />
              <path class="warn-toggle-bar" d="M6 2v8" />
            </svg>
          </button>
          <p v-if="warnFolded">
            <AvatarStack :ids="deaf.map((d) => d.id)" :size="18" :presence="false" />
            <span>{{ deaf.length === 1 ? `${deaf[0].name} is not listening` : `${deaf.length} agents are not listening` }}</span>
          </p>
          <p v-for="d in warnFolded ? [] : deaf" :key="d.id">
            <Avatar :id="d.id" :size="18" :presence="false" />
            <span>
              <b>{{ d.name }}</b>
              <template v-if="d.since === null"> has not connected yet.<span class="warn-hint"> Start it and give it this topic's id.</span></template>
              <template v-else>
                is not listening since {{ clock(new Date(d.since).toISOString()) }} ({{ Math.round((now - d.since) / 60_000) }} min).
                <span class="warn-hint">Ask it, where you talk to it, to come back to this topic.</span>
              </template>
            </span>
          </p>
        </div>
        </Transition>
        <form v-if="!closed" class="composer" @submit.prevent="send">
          <ul v-if="mentionOptions.length" class="mentions" role="listbox">
            <li
              v-for="(m, i) in mentionOptions"
              :key="m.id"
              role="option"
              :aria-selected="i === mentionIndex"
              :class="{ active: i === mentionIndex }"
              @mousedown.prevent="pickMention(m.id)"
              @mouseenter="mentionIndex = i"
            >
              <Avatar :id="m.id" :size="22" presence />
              <b>{{ m.display_name }}</b>
              <span class="muted small">@{{ m.id }}</span>
              <span v-if="m.kind === 'agent'" class="muted small mentions-state">{{ m.listening ? "listening" : m.online ? "connected" : "offline" }}</span>
            </li>
          </ul>
          <textarea
            ref="composerEl"
            v-model="draft"
            rows="2"
            placeholder="Write a note. Type @ to address someone. Enter sends, Shift+Enter breaks the line."
            @keydown="onKey"
            @input="trackMention"
            @click="trackMention"
            @keyup.left="trackMention"
            @keyup.right="trackMention"
            @blur="mention = null"
          />
          <p v-if="uploading.length" class="composer-uploading muted small" role="status">Sharing {{ uploading.join(", ") }}…</p>
          <input ref="fileInput" type="file" multiple hidden @change="onPick" />
          <button
            type="button"
            class="btn ghost composer-attach"
            :title="`Share a file with this topic (up to ${maxMb} MB)`"
            aria-label="Share a file"
            @click="fileInput?.click()"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M21 11.5l-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.6-8.6a3.7 3.7 0 0 1 5.2 5.2l-8.6 8.6a1.8 1.8 0 0 1-2.6-2.6l7.9-7.9" />
            </svg>
          </button>
          <button class="btn primary" :disabled="sending || !draft.trim()">Send</button>
        </form>
        <div v-else class="closed-banner">
          <b>Closed</b> <span class="muted">{{ time(topic?.closed_at) }}</span>
          <ClampedText v-if="topic?.close_summary" :text="topic.close_summary" title="Close summary" :owner-id="props._windowId" />
        </div>
      </section>

      <aside v-if="status" class="side scroll">
        <section v-if="status.waiting_on.length" class="block">
          <h4>Waiting on</h4>
          <p v-for="(w, i) in status.waiting_on" :key="i" class="waiting">
            <Avatar v-if="participant(w.who)" :id="w.who" :size="20" />
            <span><b>{{ nameOf(w.who, true) }}</b> to {{ w.what }}</span>
          </p>
        </section>

        <section v-if="status.pending_approvals.length" class="block">
          <h4>Approvals</h4>
          <article v-for="a in status.pending_approvals" :key="a.id" class="card warn">
            <p class="card-head small"><Avatar :id="a.requested_by" :size="20" /><span><b>{{ nameOf(a.requested_by) }}</b> asks for step {{ a.step_id }} of task #{{ a.task_id }}</span></p>
            <p class="small">{{ a.reason }}</p>
            <template v-if="me.can_approve">
              <input v-model="approvalNotes[a.id]" class="input small" placeholder="Note (optional)" />
              <div class="row">
                <button class="btn small primary" @click="act(() => api.decide(a.id, true, approvalNotes[a.id] ?? ''))">Approve</button>
                <button class="btn small danger" @click="act(() => api.decide(a.id, false, approvalNotes[a.id] ?? ''))">Deny</button>
              </div>
            </template>
          </article>
        </section>

        <section v-if="status.open_questions.length" class="block">
          <h4>Questions</h4>
          <SideChoice
            v-for="q in status.open_questions"
            :key="q.id"
            :text="q.question"
            :options="q.options"
            :actionable="q.to === me.id"
            :title="`${nameOf(q.from)} asks ${q.to === me.id ? 'you' : nameOf(q.to)}`"
            inbox-label="Answer in Inbox"
            :owner-id="props._windowId"
            @pick="(o) => act(() => api.answer(q.id, o))"
            @inbox="inInbox({ question: q.id })"
          >
            <p class="card-head small"><Avatar :id="q.from" :size="20" /><span><b>{{ nameOf(q.from) }}</b> asks {{ q.to === me.id ? "you" : nameOf(q.to) }}</span></p>
            <template v-if="cancelLabel(q)" #actions>
              <CancelQuestion :label="cancelLabel(q)!" small @confirm="(reason) => act(() => api.cancelQuestion(q.id, reason))" />
            </template>
          </SideChoice>
        </section>

        <section v-if="status.open_proposals.length" class="block">
          <h4>Proposals</h4>
          <SideChoice
            v-for="p in status.open_proposals"
            :key="p.id"
            :text="p.question"
            :options="p.options"
            :actionable="canVote(p)"
            title="Proposal"
            inbox-label="Vote in Inbox"
            :owner-id="props._windowId"
            @pick="(o) => act(() => api.vote(p.id, o))"
            @inbox="inInbox({ proposal: p.id })"
          >
            <template #below>
              <p class="muted small">Policy: {{ p.policy }}</p>
              <p v-for="(o, who) in p.votes" :key="who" class="card-head small"><Avatar :id="String(who)" :size="18" :presence="false" /><span class="muted ellipsis" :title="o">{{ o }}</span></p>
              <p v-if="!canVote(p) && p.missing_votes.length" class="muted small">Waiting for {{ p.missing_votes.map((id) => nameOf(id)).join(", ") }}</p>
            </template>
          </SideChoice>
        </section>

        <section class="block">
          <h4>Tasks</h4>
          <p v-if="!status.tasks.length" class="muted small">No tasks yet.</p>
          <button v-for="t in status.tasks" :key="t.id" class="list-item compact" @click="open.task(t.id, t.title)">
            <Avatar v-if="t.claimed_by" :id="t.claimed_by" :size="22" :presence="false" />
            <span class="grow">
              <span class="small block-line">#{{ t.id }} {{ t.title }}</span>
              <span class="row task-meta">
                <span class="steps">
                  <span v-for="s in t.steps" :key="s.id" class="step-pip" :class="statusTone(s.status)" :title="`step ${s.id}: ${label(s.status)}`" />
                </span>
                <span class="chip" :class="statusTone(t.status)">{{ label(t.status) }}</span>
                <span v-if="t.requires_human_review && t.status === 'review'" class="chip warn" title="A human approver must accept it">needs a human</span>
              </span>
            </span>
          </button>
        </section>

        <section class="block">
          <div class="row between">
            <h4>Files</h4>
            <button v-if="canShare" class="link small" @click="fileInput?.click()">Share a file</button>
          </div>
          <p v-if="!status.files.length" class="muted small">{{ canShare ? "Drop files on this window to share them with its members and their agents." : "No files were shared." }}</p>
          <div v-for="f in status.files" :key="f.id" class="file-row small">
            <span class="file-glyph" aria-hidden="true">{{ extension(f.name) }}</span>
            <span class="grow">
              <button class="link file-name ellipsis" :title="`Download ${f.name}`" @click="attempt(() => api.downloadFile(f))">{{ f.name }}</button>
              <span class="muted block-line ellipsis">{{ fileSize(f.size) }} · {{ nameOf(f.uploaded_by, true) }} · {{ time(f.uploaded_at) }}</span>
            </span>
            <button v-if="canDelete(f)" class="link small remove" :title="`Delete ${f.name}`" @click="askDelete(f)">delete</button>
          </div>
          <ConfirmDialog
            v-model:visible="confirmingDelete"
            :title="`Delete ${deleting?.name ?? ''}`"
            :message="`${deleting?.name ?? ''} is removed from this topic for everyone, and its agents can no longer read it. This cannot be undone.`"
            confirm-label="Delete"
            danger
            :owner-id="props._windowId"
            @confirm="deleteFile"
          />
        </section>

        <section class="block">
          <h4>Topic id</h4>
          <div class="topic-id">
            <code class="grow">{{ topicId }}</code>
            <button class="btn small" title="Copy it to tell an agent which topic to join" @click="copyId">{{ copiedId ? "Copied" : "Copy" }}</button>
          </div>
        </section>

        <section class="block">
          <h4>Export</h4>
          <div class="row">
            <button class="btn small" :disabled="exporting !== null" title="Download the conversation as a Markdown file" @click="exportAs('md')">
              {{ exporting === "md" ? "Exporting…" : "Markdown" }}
            </button>
            <button class="btn small" :disabled="exporting !== null" title="Download the conversation as a PDF" @click="exportAs('pdf')">
              {{ exporting === "pdf" ? "Exporting…" : "PDF" }}
            </button>
          </div>
          <p class="muted small">The whole conversation as you see it, with times in your time zone.</p>
        </section>

        <section class="block">
          <div class="row between">
            <h4>Members</h4>
            <button v-if="canManage" class="link small" @click="adding = !adding">{{ adding ? "Done" : "Add people" }}</button>
          </div>
          <div v-for="m in status.members" :key="m.id" class="member-row small">
            <Avatar :id="m.id" :size="30" presence />
            <span class="grow">
              <b>{{ m.display_name }}</b>
              <span class="muted block-line">{{ memberDetails(m) }}</span>
            </span>
            <button
              v-if="canManage && m.id !== topic?.created_by"
              class="link small remove"
              :title="`Remove ${m.id} from this topic`"
              @click="askRemove(m.id)"
            >
              remove
            </button>
          </div>
          <div v-if="adding" class="card">
            <ParticipantPicker v-model="toAdd" :exclude="members" />
            <button class="btn small primary" :disabled="!toAdd.length" @click="addMembers">Add {{ toAdd.length || "" }}</button>
          </div>
          <ConfirmDialog
            v-model:visible="confirmingRemove"
            :title="`Remove ${removing ? nameOf(removing) : ''}`"
            :message="`${removing ? nameOf(removing) : ''} (@${removing}) leaves this topic. Tasks they claimed go back to the queue, and questions asked to them are cancelled.`"
            confirm-label="Remove"
            danger
            :owner-id="props._windowId"
            @confirm="removeMember"
          />
        </section>

        <section v-if="status.recent_effects.length" class="block">
          <h4>Recent effects</h4>
          <div v-for="f in status.recent_effects" :key="f.seq" class="effect small">
            <b>{{ f.action }}</b> · {{ f.target }}
            <div class="mono muted">{{ f.before || "?" }} → {{ f.after || "?" }}</div>
            <div class="muted">undo: {{ f.undo }}</div>
          </div>
        </section>

        <section v-if="topic" class="block">
          <details>
            <summary class="muted small">Session settings</summary>
            <p v-for="(v, k) in topic.settings" :key="k" class="small mono">{{ k }}: {{ v }}</p>
            <p class="muted small">Only a human approver can change them.</p>
          </details>
        </section>
      </aside>
    </div>
  </div>
</template>
