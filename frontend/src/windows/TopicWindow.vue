<script setup lang="ts">
import { computed, defineAsyncComponent, h, nextTick, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { api, type HubEvent, type SharedFile, type TopicStatus } from "../api";
import { attempt, loadTimeline, nameOf, participant, refreshParticipants, refreshTopics, refreshWork, state, toast } from "../state";
import { copy } from "../connect";
import { clientLabel, clock, describe, fileSize, label, mentionsIn, statusTone, time } from "../format";
import { useArrivals } from "../arrival";
import { colorOf } from "../identity";
import { typingEffect } from "../theme";
import { renderMarkdown } from "../markdown";
import { open, wm } from "../wm";
import ParticipantPicker from "../components/ParticipantPicker.vue";
import Avatar from "../components/Avatar.vue";
import LineIcon from "../components/LineIcon.vue";
import AvatarStack from "../components/AvatarStack.vue";
import ClampedText from "../components/ClampedText.vue";
import SideChoice from "../components/SideChoice.vue";
import CancelQuestion from "../components/CancelQuestion.vue";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import SettingsDialog from "../components/SettingsDialog.vue";
import ComposeDialog from "../components/ComposeDialog.vue";
import RoomTuning from "../components/RoomTuning.vue";
import { useInFront } from "../room/live";

// The room carries Three.js: it loads the first time a room is shown, not with the app, and shows
// static meanwhile.
const RoomView = defineAsyncComponent({
  loader: () => import("../components/RoomView.vue"),
  loadingComponent: { render: () => h(RoomTuning, { compact: true }) },
  delay: 0,
});

const props = defineProps<{ topicId: string; _windowId?: string }>();
// The room in the side column draws while this window is among the last to come forward (room/live.ts).
const inFront = useInFront(() => props._windowId);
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

// A human approver opens a closed topic again, saying why; the members read the reason in the timeline.
const canReopen = computed(() => closed.value && me.value.can_approve);
const reopening = ref(false);
const reopenReason = ref("");
const reopenBusy = ref(false);
const reopenInput = ref<HTMLInputElement | null>(null);
async function startReopen() {
  reopening.value = true;
  await nextTick();
  reopenInput.value?.focus();
}
async function reopen() {
  const reason = reopenReason.value.trim();
  if (!reason) return;
  reopenBusy.value = true;
  const ok = await attempt(() => api.reopen(props.topicId, reason));
  reopenBusy.value = false;
  if (!ok) return;
  reopening.value = false;
  reopenReason.value = "";
  await attempt(() => Promise.all([refresh(), refreshTopics(), refreshWork()]));
}

// A human approver deletes a closed topic for good. Its windows close when topic.deleted arrives, in
// this tab as in any other (state.ts).
const confirmingTopicDelete = ref(false);
const topicDeleteBusy = ref(false);
async function deleteTopic() {
  const title = topic.value?.title ?? props.topicId;
  topicDeleteBusy.value = true;
  if (await attempt(() => api.deleteTopic(props.topicId))) toast(`Deleted ${title}`, "done");
  topicDeleteBusy.value = false;
}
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

const { arrival, start: startArrivals } = useArrivals({
  events,
  timeline: timelineEl,
  me: () => state.me?.id,
  enabled: () => typingEffect.value,
  onGrow: () => scrollToEnd(),
});

onMounted(async () => {
  await attempt(() => Promise.all([loadTimeline(props.topicId), refresh()]));
  startArrivals();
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

async function toggleWarn() {
  const el = warnEl.value;
  const from = el?.offsetHeight ?? 0;
  foldedFor.value = warnFolded.value ? null : deafIds.value;
  if (foldedFor.value) localStorage.setItem(warnKey, foldedFor.value);
  else localStorage.removeItem(warnKey);
  if (!el) return;
  // The text swaps at once; the box follows to its new height and the new text fades in.
  await nextTick();
  const motion = { duration: 220, easing: "cubic-bezier(0.2, 0, 0, 1)" };
  el.animate([{ height: `${from}px` }, { height: `${el.offsetHeight}px` }], motion);
  for (const line of el.querySelectorAll("p")) {
    line.animate([{ opacity: 0, transform: "translateY(4px)" }, { opacity: 1, transform: "none" }], motion);
  }
}

// The header folds to one line (title, status and buttons) to leave the room to the conversation.
// The choice holds for every topic window in this browser.
const HEAD_KEY = "connsect.head-folded";
const headFolded = ref(localStorage.getItem(HEAD_KEY) === "1");
const headEl = ref<HTMLElement | null>(null);

async function toggleHead() {
  const el = headEl.value;
  const from = el?.offsetHeight ?? 0;
  headFolded.value = !headFolded.value;
  if (headFolded.value) localStorage.setItem(HEAD_KEY, "1");
  else localStorage.removeItem(HEAD_KEY);
  if (!el) return;
  await nextTick();
  // Clipped only while it moves: the rest of the time its menu has to reach over the conversation.
  el.style.overflow = "hidden";
  const motion = el.animate([{ height: `${from}px` }, { height: `${el.offsetHeight}px` }], {
    duration: 220,
    easing: "cubic-bezier(0.2, 0, 0, 1)",
  });
  motion.onfinish = motion.oncancel = () => (el.style.overflow = "");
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

// Long notes are written in a dialog; the draft is shared, so closing it keeps what was written.
const composing = ref(false);
async function sendFromDialog() {
  await send();
  if (!draft.value) composing.value = false;
}

// On phones the side column is a panel over the conversation, opened from the header. Its menus close
// with it, so none is left floating over the conversation.
const sideOpen = ref(false);
watch(sideOpen, (open) => {
  if (!open) exportOpen.value = false;
});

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

// The side column: a tools row, what waits on you, and the rest of the topic in tabs. Five tabs do not
// fit the column with their names, so each shows its icon and count, and the open one its name too.
// The room comes first: it is the topic at a glance.
type SideTab = "room" | "tasks" | "files" | "members" | "activity";
const TABS: { id: SideTab; label: string; icon: string[] }[] = [
  {
    id: "room",
    label: "Room",
    icon: ["M8 8.6 14 11.3 8 14 2 11.3Z", "M6.9 2.2h2.2a1.3 1.3 0 0 1 1.3 1.3v2.2a1.3 1.3 0 0 1-1.3 1.3H6.9a1.3 1.3 0 0 1-1.3-1.3V3.5a1.3 1.3 0 0 1 1.3-1.3Z", "M6.9 7v2.2M9.1 7v2.2"],
  },
  { id: "tasks", label: "Tasks", icon: ["m2.5 4 1.2 1.2L6 3", "m2.5 10 1.2 1.2L6 9", "M8.5 4.5h5M8.5 10.5h5"] },
  { id: "files", label: "Files", icon: ["M4 2.5h5.5L12 5v8.5H4Z", "M9.5 2.5V5H12"] },
  {
    id: "members",
    label: "Members",
    icon: ["M6 7.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4Z", "M1.8 13c.4-2.3 2-3.6 4.2-3.6s3.8 1.3 4.2 3.6", "M10.6 3a2.2 2.2 0 0 1 0 4.2", "M12 9.6c1.2.4 2 1.6 2.2 3.4"],
  },
  { id: "activity", label: "Activity", icon: ["M1.5 8h3l1.8-4 3.4 8 1.8-4h3"] },
];
// A box with an arrow out of its corner: the room in a window of its own.
const OPEN_APART = ["M9.5 2.5h4v4", "M13.5 2.5 8 8", "M11.5 9.5v3a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1h3"];
const TAB_KEY = "connsect.side-tab";
const storedTab = localStorage.getItem(TAB_KEY);
const sideTab = ref<SideTab>(TABS.some((t) => t.id === storedTab) ? (storedTab as SideTab) : "room");
// The new tab's content comes in from the side the tab is on.
const tabMotion = ref("tab-right");
watch(sideTab, (tab, before) => {
  localStorage.setItem(TAB_KEY, tab);
  exportOpen.value = false;
  const order = TABS.map((t) => t.id);
  tabMotion.value = order.indexOf(tab) > order.indexOf(before) ? "tab-right" : "tab-left";
});

const myApprovals = computed(() => (me.value.can_approve ? (status.value?.pending_approvals ?? []) : []));
const otherApprovals = computed(() => (me.value.can_approve ? [] : (status.value?.pending_approvals ?? [])));
const myQuestions = computed(() => (status.value?.open_questions ?? []).filter((q) => q.to === me.value.id));
const otherQuestions = computed(() => (status.value?.open_questions ?? []).filter((q) => q.to !== me.value.id));
const myProposals = computed(() => (status.value?.open_proposals ?? []).filter(canVote));
const otherProposals = computed(() => (status.value?.open_proposals ?? []).filter((p) => !canVote(p)));
const needsYou = computed(() => myApprovals.value.length + myQuestions.value.length + myProposals.value.length);
// One item is open at a time, the first by default; the others are a line each.
const needKeys = computed(() => [
  ...myApprovals.value.map((a) => `a${a.id}`),
  ...myQuestions.value.map((q) => `q${q.id}`),
  ...myProposals.value.map((p) => `p${p.id}`),
]);
const openNeed = ref<string | null>(null);
const expandedNeed = computed(() => (openNeed.value && needKeys.value.includes(openNeed.value) ? openNeed.value : needKeys.value[0]));
// What waits on you is in "Needs you"; the tab tells what waits on the others.
const othersWaiting = computed(() =>
  (status.value?.waiting_on ?? []).filter((w) => w.who !== me.value.id && !(w.who === "a human approver" && me.value.can_approve)),
);
const activityCount = computed(() => otherApprovals.value.length + otherQuestions.value.length + otherProposals.value.length);
const openTasks = computed(() => (status.value?.tasks ?? []).filter((t) => t.status !== "done" && t.status !== "cancelled").length);

function tabCount(tab: SideTab): number {
  const s = status.value;
  if (!s) return 0;
  return { room: 0, tasks: openTasks.value, files: s.files.length, members: 0, activity: activityCount.value }[tab];
}

// Files that arrived while another tab was open mark the Files tab until it is opened.
const filesSeen = ref<number | null>(null);
const filesUnseen = computed(() => filesSeen.value !== null && (status.value?.files.length ?? 0) > filesSeen.value);
watch(
  () => [status.value?.files.length, sideTab.value] as const,
  ([count, tab]) => {
    if (count === undefined) return;
    if (filesSeen.value === null || tab === "files" || count < filesSeen.value) filesSeen.value = count;
  },
);

// The export menu closes when focus or a click goes elsewhere: some browsers never focus a clicked button.
const exportOpen = ref(false);
const exportMenu = ref<HTMLElement | null>(null);
function onMenuBlur(e: FocusEvent) {
  if (!exportMenu.value?.contains(e.relatedTarget as Node | null)) exportOpen.value = false;
}
const moreOpen = ref(false);
const moreMenu = ref<HTMLElement | null>(null);
function onMoreBlur(e: FocusEvent) {
  if (!moreMenu.value?.contains(e.relatedTarget as Node | null)) moreOpen.value = false;
}
function onOutsidePointer(e: PointerEvent) {
  const target = e.target as Node;
  if (exportOpen.value && !exportMenu.value?.contains(target)) exportOpen.value = false;
  if (moreOpen.value && !moreMenu.value?.contains(target)) moreOpen.value = false;
}
document.addEventListener("pointerdown", onOutsidePointer, true);
onUnmounted(() => document.removeEventListener("pointerdown", onOutsidePointer, true));

const settingsOpen = ref(false);
// The hub lets only a human approver change a topic's settings, and never once it is closed.
const canEditSettings = computed(() => !!topic.value && !closed.value && me.value.can_approve);
async function settingsSaved() {
  await attempt(refresh);
  await attempt(refreshTopics);
}

const exporting = ref<"md" | "pdf" | null>(null);
async function exportAs(format: "md" | "pdf") {
  exportOpen.value = false;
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
    if (ok) {
      toast(`Shared ${f.name}`, "done");
      sideTab.value = "files";
    }
  }
  await attempt(refresh);
}

const carriesFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes("Files");
// Files are dropped with a mouse. On touch screens a long press can start a drag the browser never
// ends with dragleave or drop, which would leave the overlay over the window, so it is not offered there.
const canDrop = window.matchMedia("(hover: hover) and (pointer: fine)");
// While something is dragged over the window, dragover fires every few dozen milliseconds; when it
// stops, the drag ended somewhere, so the overlay goes even if no dragleave or drop arrived.
let dragWatch: number | undefined;
function endDrag() {
  window.clearTimeout(dragWatch);
  dragDepth = 0;
  dragging.value = false;
}
window.addEventListener("dragend", endDrag);
window.addEventListener("drop", endDrag);
onUnmounted(() => {
  window.removeEventListener("dragend", endDrag);
  window.removeEventListener("drop", endDrag);
  window.clearTimeout(dragWatch);
});

function onDragEnter(e: DragEvent) {
  if (!canShare.value || !canDrop.matches || !carriesFiles(e)) return;
  dragDepth++;
  dragging.value = true;
}

function onDragLeave() {
  if (dragDepth > 0 && --dragDepth === 0) dragging.value = false;
}

function onDrop(e: DragEvent) {
  endDrag();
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
  if (!canShare.value || !canDrop.matches || !carriesFiles(e) || !e.dataTransfer) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = "copy";
  window.clearTimeout(dragWatch);
  dragWatch = window.setTimeout(endDrag, 400);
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
    <header ref="headEl" class="topic-head" :class="{ folded: headFolded }">
      <div class="grow">
        <div class="row head-title">
          <h2 :title="topic?.title ?? topicId">{{ topic?.title ?? topicId }}</h2>
          <span v-if="topic" class="chip" :class="statusTone(topic.status)">{{ topic.status }}</span>
        </div>
        <ClampedText v-if="topic?.goal && !headFolded" class="muted" :text="topic.goal" title="Goal" />
      </div>
      <AvatarStack v-if="members.length && !headFolded" :ids="members" :size="26" :max="6" />
      <div class="row head-actions">
        <template v-if="!closed">
          <button class="btn head-action" @click="open.newTask(topicId)">New task</button>
          <button class="btn head-action" @click="open.propose(topicId)">Propose</button>
          <button v-if="canClose" class="btn ghost head-action" @click="open.closeTopic(topicId)">Close…</button>
          <!-- On phones the three actions fold into one menu, so the header keeps to one line. -->
          <div ref="moreMenu" class="tool-menu head-more" @focusout="onMoreBlur">
            <button
              class="btn head-more-btn"
              :class="{ on: moreOpen }"
              title="New task, propose, close"
              aria-label="More actions"
              aria-haspopup="menu"
              :aria-expanded="moreOpen"
              @click="moreOpen = !moreOpen"
              @keydown.esc="moreOpen = false"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <circle cx="5" cy="12" r="1.8" />
                <circle cx="12" cy="12" r="1.8" />
                <circle cx="19" cy="12" r="1.8" />
              </svg>
            </button>
            <div v-if="moreOpen" class="tool-popover" role="menu" @keydown.esc="moreOpen = false">
              <button role="menuitem" @click="(moreOpen = false), open.newTask(topicId)">New task<span class="muted small">Queue work with steps to verify</span></button>
              <button role="menuitem" @click="(moreOpen = false), open.propose(topicId)">Propose<span class="muted small">Put a decision to a vote</span></button>
              <button v-if="canClose" role="menuitem" @click="(moreOpen = false), open.closeTopic(topicId)">Close…<span class="muted small">End the topic with a summary</span></button>
            </div>
          </div>
        </template>
        <button class="btn side-toggle" :aria-expanded="sideOpen" title="Tasks, files, members and what needs you" @click="sideOpen = true">
          Details<span v-if="needsYou" class="badge">{{ needsYou }}</span>
        </button>
        <button
          type="button"
          class="head-fold"
          :aria-expanded="!headFolded"
          :title="headFolded ? 'Show the goal and the members' : 'Fold the header to one line'"
          @click="toggleHead"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true">
            <path d="M2 6h8" />
            <path class="head-fold-bar" d="M6 2v8" />
          </svg>
        </button>
      </div>
    </header>

    <div class="topic-body">
      <section class="timeline-col">
        <ol ref="timelineEl" class="timeline">
          <li v-if="loading" class="empty">Loading…</li>
          <template v-for="(e, i) in events" :key="e.seq">
            <!-- What you write sits on the right; everyone else, with their icon, on the left. -->
            <li
              v-if="e.type === 'note'"
              v-show="arrival[e.seq] !== 'waiting'"
              :data-seq="e.seq"
              class="ev"
              :class="{ cont: continues(i), mine: e.actor === me.id }"
              :style="{ '--who': colorOf(e.actor, participant(e.actor)?.icon) }"
            >
              <div v-if="e.actor !== me.id" class="ev-mark"><Avatar v-if="!continues(i)" :id="e.actor" :size="32" /></div>
              <div class="ev-body">
                <div v-if="!continues(i)" class="ev-head">
                  <span v-if="e.actor !== me.id" class="ev-name">{{ nameOf(e.actor) }}</span>
                  <span v-if="e.data.mentions?.length" class="ev-to">to {{ e.data.mentions.map((m: string) => nameOf(m)).join(", ") }}</span>
                  <time class="ev-time" :title="e.at">{{ clock(e.at) }}</time>
                </div>
                <div class="bubble" :class="{ typing: arrival[e.seq] === 'typing' }" :title="continues(i) ? clock(e.at) : undefined">
                  <span v-if="arrival[e.seq] === 'typing'" class="typing-dots" aria-hidden="true"><i /><i /><i /></span>
                  <div v-else class="note-text md" :class="kindOf(e.actor) === 'human' ? 'voice-human' : 'voice-agent'" v-html="renderMarkdown(e.data.text, members)" />
                </div>
              </div>
            </li>
            <li v-else class="ev-sys" :class="describe(e, nameOf).tone">
              <div class="ev-mark"><Avatar :id="e.actor" :size="18" :presence="false" /></div>
              <div>
                <span v-if="e.actor !== 'hub'" class="actor">{{ nameOf(e.actor) }}</span>
                {{ " " }}<span class="ev-text">{{ describe(e, nameOf).text }}</span>
                <template v-if="describe(e, nameOf).taskId">
                  {{ " " }}<button class="link small" @click="open.task(describe(e, nameOf).taskId!)">Open task</button>
                </template>
                <template v-if="describe(e, nameOf).file && fileIds.has(describe(e, nameOf).file!.id)">
                  {{ " " }}<button class="link small" @click="attempt(() => api.downloadFile(describe(e, nameOf).file!))">Download</button>
                </template>
                <div v-if="describe(e, nameOf).detail && LONG_TEXT_EVENTS.has(e.type)" class="detail">
                  <ClampedText :text="describe(e, nameOf).detail!" :title="e.type === 'topic.opened' ? 'Goal' : 'Close summary'" :lines="2" />
                </div>
                <pre v-else-if="describe(e, nameOf).detail" class="detail">{{ describe(e, nameOf).detail }}</pre>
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
          <div class="composer-field">
            <textarea
              ref="composerEl"
              v-model="draft"
              rows="1"
              placeholder="Write a note, @ to address someone"
              aria-label="Write a note. Enter sends, Shift+Enter breaks the line."
              @keydown="onKey"
              @input="trackMention"
              @click="trackMention"
              @keyup.left="trackMention"
              @keyup.right="trackMention"
              @blur="mention = null"
            />
            <button type="button" class="composer-expand" title="Write in a larger box" aria-label="Write in a larger box" @click="composing = true">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7" />
              </svg>
            </button>
          </div>
          <p v-if="uploading.length" class="composer-uploading muted small" role="status">Sharing {{ uploading.join(", ") }}…</p>
          <input ref="fileInput" type="file" multiple hidden @change="onPick" />
          <button class="btn primary composer-send" :disabled="sending || !draft.trim()">Send</button>
          <ComposeDialog
            v-model:visible="composing"
            v-model:draft="draft"
            :title="`Note to ${topic?.title ?? topicId}`"
            :sending="sending"
            @send="sendFromDialog"
          />
        </form>
        <div v-else class="closed-banner">
          <div class="closed-banner-head">
            <span><b>Closed</b> <span class="muted">{{ time(topic?.closed_at) }}</span></span>
            <div v-if="canReopen && !reopening" class="row">
              <button type="button" class="btn small danger" :disabled="topicDeleteBusy" @click="confirmingTopicDelete = true">Delete</button>
              <button type="button" class="btn small" @click="startReopen">Reopen</button>
            </div>
          </div>
          <ConfirmDialog
            v-model:visible="confirmingTopicDelete"
            :title="`Delete ${topic?.title ?? topicId}`"
            message="The topic goes for everyone, with its whole conversation, tasks, votes, approvals, recorded effects and files. This cannot be undone."
            confirm-label="Delete for good"
            danger
            @confirm="deleteTopic"
          >
            <p class="muted small export-first">
              Keep a copy first:
              <button type="button" class="link small" :disabled="exporting !== null" @click="exportAs('md')">Markdown</button>
              <button type="button" class="link small" :disabled="exporting !== null" @click="exportAs('pdf')">PDF</button>
              <span v-if="status?.files.length">Files are not in it: download them from the Files tab.</span>
            </p>
          </ConfirmDialog>
          <ClampedText v-if="topic?.close_summary" :text="topic.close_summary" title="Close summary" />
          <form v-if="reopening" class="reopen-form" @submit.prevent="reopen" @keydown.esc="reopening = false">
            <input
              ref="reopenInput"
              v-model="reopenReason"
              class="input small"
              maxlength="500"
              placeholder="Why does it open again? Its members read this"
            />
            <p class="muted small">It opens as it was closed: cancelled tasks, questions and votes stay cancelled.</p>
            <div class="row">
              <button class="btn small primary" :disabled="reopenBusy || !reopenReason.trim()">Reopen</button>
              <button type="button" class="btn small ghost" @click="reopening = false">Keep it closed</button>
            </div>
          </form>
        </div>
      </section>

      <aside v-if="status" class="side" :class="{ open: sideOpen }" @keydown.esc="sideOpen = false">
        <div class="side-tools">
          <button class="tool side-close" title="Back to the conversation" aria-label="Back to the conversation" @click="sideOpen = false">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
              <path d="M15 5l-7 7 7 7" />
            </svg>
          </button>
          <button class="side-id" :title="copiedId ? 'Copied' : 'Copy the id to tell an agent which topic to join'" @click="copyId">
            <span class="side-id-text">{{ topicId }}</span>
            <span class="side-id-state">{{ copiedId ? "Copied" : "Copy" }}</span>
          </button>
          <div class="side-tool-row">
            <button v-if="canShare" class="tool" title="Share a file with this topic" aria-label="Share a file" @click="fileInput?.click()">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M21 11.5l-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.6-8.6a3.7 3.7 0 0 1 5.2 5.2l-8.6 8.6a1.8 1.8 0 0 1-2.6-2.6l7.9-7.9" />
              </svg>
            </button>
            <div ref="exportMenu" class="tool-menu" @focusout="onMenuBlur">
              <button
                class="tool"
                :class="{ on: exportOpen }"
                title="Export the conversation"
                aria-label="Export the conversation"
                aria-haspopup="menu"
                :aria-expanded="exportOpen"
                :disabled="exporting !== null"
                @click="exportOpen = !exportOpen"
                @keydown.esc="exportOpen = false"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M12 4v11M7 10l5 5 5-5" />
                  <path d="M5 20h14" />
                </svg>
              </button>
              <div v-if="exportOpen" class="tool-popover" role="menu" @keydown.esc="exportOpen = false">
                <button role="menuitem" @click="exportAs('md')">Markdown<span class="muted small">Plain text, for agents and repos</span></button>
                <button role="menuitem" @click="exportAs('pdf')">PDF<span class="muted small">With the hub's look, to share</span></button>
                <p class="muted small">The whole conversation as you see it, in your time zone.</p>
              </div>
            </div>
            <button class="tool" title="Session settings" aria-label="Session settings" @click="settingsOpen = true">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M4 7h10M18 7h2M4 17h4M12 17h8" />
                <circle cx="16" cy="7" r="2" />
                <circle cx="10" cy="17" r="2" />
              </svg>
            </button>
          </div>
          <SettingsDialog
            v-if="topic"
            v-model:visible="settingsOpen"
            :topic-id="topicId"
            :settings="topic.settings"
            :editable="canEditSettings"
            @saved="settingsSaved"
          />
        </div>

        <div class="side-scroll scroll">
        <section v-if="needsYou" class="block needs-you">
          <h4>Needs you <span class="count">{{ needsYou }}</span></h4>
          <template v-for="a in myApprovals" :key="`a${a.id}`">
            <article v-if="expandedNeed === `a${a.id}`" class="card warn">
              <p class="card-head small"><Avatar :id="a.requested_by" :size="20" /><span><b>{{ nameOf(a.requested_by) }}</b> asks for step {{ a.step_id }} of task #{{ a.task_id }}</span></p>
              <p class="small">{{ a.reason }}</p>
              <input v-model="approvalNotes[a.id]" class="input small" placeholder="Note (optional)" />
              <div class="row">
                <button class="btn small primary" @click="act(() => api.decide(a.id, true, approvalNotes[a.id] ?? ''))">Approve</button>
                <button class="btn small danger" @click="act(() => api.decide(a.id, false, approvalNotes[a.id] ?? ''))">Deny</button>
                <button class="link small" @click="open.task(a.task_id)">Open task</button>
              </div>
            </article>
            <button v-else class="need-row" @click="openNeed = `a${a.id}`">
              <Avatar :id="a.requested_by" :size="20" :presence="false" />
              <span class="grow">
                <span class="block-line small"><b>{{ nameOf(a.requested_by) }}</b> asks to run step {{ a.step_id }}</span>
                <span class="block-line muted small ellipsis">{{ a.reason }}</span>
              </span>
            </button>
          </template>
          <template v-for="q in myQuestions" :key="`q${q.id}`">
          <button v-if="expandedNeed !== `q${q.id}`" class="need-row" @click="openNeed = `q${q.id}`">
            <Avatar :id="q.from" :size="20" :presence="false" />
            <span class="grow">
              <span class="block-line small"><b>{{ nameOf(q.from) }}</b> asks you</span>
              <span class="block-line muted small ellipsis">{{ q.question }}</span>
            </span>
          </button>
          <SideChoice
            v-else
            :text="q.question"
            :options="q.options"
            actionable
            :title="`${nameOf(q.from)} asks you`"
            inbox-label="Answer in Inbox"
            @pick="(o) => act(() => api.answer(q.id, o))"
            @inbox="inInbox({ question: q.id })"
          >
            <p class="card-head small"><Avatar :id="q.from" :size="20" /><span><b>{{ nameOf(q.from) }}</b> asks you</span></p>
            <template #actions>
              <CancelQuestion label="Turn down" small @confirm="(reason) => act(() => api.cancelQuestion(q.id, reason))" />
            </template>
          </SideChoice>
          </template>
          <template v-for="p in myProposals" :key="`p${p.id}`">
          <button v-if="expandedNeed !== `p${p.id}`" class="need-row" @click="openNeed = `p${p.id}`">
            <span class="need-glyph" aria-hidden="true">✓</span>
            <span class="grow">
              <span class="block-line small"><b>Your vote</b></span>
              <span class="block-line muted small ellipsis">{{ p.question }}</span>
            </span>
          </button>
          <SideChoice
            v-else
            :text="p.question"
            :options="p.options"
            actionable
            title="Proposal"
            inbox-label="Vote in Inbox"
            @pick="(o) => act(() => api.vote(p.id, o))"
            @inbox="inInbox({ proposal: p.id })"
          >
            <p class="card-head small"><b>Your vote</b><span class="muted">policy: {{ p.policy }}</span></p>
          </SideChoice>
          </template>
        </section>

        <div class="tabs" role="tablist" aria-label="Topic">
          <button
            v-for="t in TABS"
            :key="t.id"
            role="tab"
            class="tab"
            :class="{ on: sideTab === t.id }"
            :aria-selected="sideTab === t.id"
            :aria-label="t.label"
            :title="sideTab === t.id ? undefined : t.label"
            @click="sideTab = t.id"
          >
            <LineIcon :paths="t.icon" :size="15" />
            <span v-if="sideTab === t.id" class="tab-label">{{ t.label }}</span>
            <span v-if="tabCount(t.id)" class="count">{{ tabCount(t.id) }}</span><span v-if="t.id === 'files' && filesUnseen" class="tab-dot" title="New files" />
          </button>
        </div>

        <div class="tab-panel" role="tabpanel">
        <Transition :name="tabMotion" mode="out-in">
        <div :key="sideTab" class="tab-content">
        <section v-if="sideTab === 'room'" class="block room-tab">
          <RoomView :topic-id="topicId" compact :front="inFront" />
          <button
            type="button"
            class="btn small room-open"
            title="Open the room in a window of its own"
            @click="open.room(topicId, topic?.title ?? topicId)"
          >
            <LineIcon :paths="OPEN_APART" :size="13" />
            Open
          </button>
        </section>
        <section v-else-if="sideTab === 'tasks'" class="block">
          <p v-if="!status.tasks.length" class="muted small">No tasks yet. Queue one with New task, at the top of the window.</p>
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

        <section v-else-if="sideTab === 'files'" class="block">
          <p v-if="!status.files.length" class="muted small">{{ canShare ? "Drop files on this window, or use the clip, to share them with its members and their agents." : "No files were shared." }}</p>
          <div v-for="f in status.files" :key="f.id" class="file-row small">
            <span class="file-glyph" aria-hidden="true">{{ extension(f.name) }}</span>
            <span class="grow file-info">
              <button class="link file-name" :title="`Download ${f.name}`" @click="attempt(() => api.downloadFile(f))">{{ f.name }}</button>
              <span class="file-meta muted">
                <Avatar :id="f.uploaded_by" :size="14" :presence="false" />
                <span class="ellipsis">{{ nameOf(f.uploaded_by, true) }}</span>
              </span>
              <span class="file-meta muted" :title="new Date(f.uploaded_at).toLocaleString()">{{ fileSize(f.size) }} · {{ time(f.uploaded_at) }}</span>
            </span>
            <button v-if="canDelete(f)" type="button" class="file-delete" :title="`Delete ${f.name}`" :aria-label="`Delete ${f.name}`" @click="askDelete(f)">
              <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M2.5 3.5h9M5.5 3.5V2.2h3v1.3M3.7 3.5l.6 8.3h5.4l.6-8.3M5.9 6v3.8M8.1 6v3.8" />
              </svg>
            </button>
          </div>
          <ConfirmDialog
            v-model:visible="confirmingDelete"
            :title="`Delete ${deleting?.name ?? ''}`"
            :message="`${deleting?.name ?? ''} is removed from this topic for everyone, and its agents can no longer read it. This cannot be undone.`"
            confirm-label="Delete"
            danger
            @confirm="deleteFile"
          />
        </section>

        <section v-else-if="sideTab === 'members'" class="block">
          <div v-if="canManage" class="row end">
            <button class="link small" @click="adding = !adding">{{ adding ? "Done" : "Add people" }}</button>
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
            @confirm="removeMember"
          />
        </section>

        <template v-else>
          <p v-if="!activityCount && !status.recent_effects.length" class="muted small">
            Questions, votes and approvals between others, and the changes agents make, show up here.
          </p>
          <section v-if="othersWaiting.length" class="block">
            <h4>Waiting on</h4>
            <p v-for="(w, i) in othersWaiting" :key="i" class="waiting">
              <Avatar v-if="participant(w.who)" :id="w.who" :size="20" />
              <span><b>{{ nameOf(w.who, true) }}</b> to {{ w.what }}</span>
            </p>
          </section>
          <section v-if="otherApprovals.length" class="block">
            <h4>Approvals</h4>
            <article v-for="a in otherApprovals" :key="a.id" class="card warn">
              <p class="card-head small"><Avatar :id="a.requested_by" :size="20" /><span><b>{{ nameOf(a.requested_by) }}</b> asks for step {{ a.step_id }} of task #{{ a.task_id }}</span></p>
              <p class="small">{{ a.reason }}</p>
              <p class="muted small">A human approver decides.</p>
            </article>
          </section>
          <section v-if="otherQuestions.length" class="block">
            <h4>Questions</h4>
            <SideChoice
              v-for="q in otherQuestions"
              :key="q.id"
              :text="q.question"
              :options="q.options"
              :actionable="false"
              :title="`${nameOf(q.from)} asks ${nameOf(q.to)}`"
              inbox-label="Answer in Inbox"
            >
              <p class="card-head small"><Avatar :id="q.from" :size="20" /><span><b>{{ nameOf(q.from) }}</b> asks {{ nameOf(q.to) }}</span></p>
              <template v-if="cancelLabel(q)" #actions>
                <CancelQuestion :label="cancelLabel(q)!" small @confirm="(reason) => act(() => api.cancelQuestion(q.id, reason))" />
              </template>
            </SideChoice>
          </section>
          <section v-if="otherProposals.length" class="block">
            <h4>Proposals</h4>
            <SideChoice
              v-for="p in otherProposals"
              :key="p.id"
              :text="p.question"
              :options="p.options"
              :actionable="false"
              title="Proposal"
              inbox-label="Vote in Inbox"
            >
              <template #below>
                <p class="muted small">Policy: {{ p.policy }}</p>
                <p v-for="(o, who) in p.votes" :key="who" class="card-head small"><Avatar :id="String(who)" :size="18" :presence="false" /><span class="muted ellipsis" :title="o">{{ o }}</span></p>
                <p v-if="p.missing_votes.length" class="muted small">Waiting for {{ p.missing_votes.map((id) => nameOf(id)).join(", ") }}</p>
              </template>
            </SideChoice>
          </section>
          <section v-if="status.recent_effects.length" class="block">
            <h4>Recent effects</h4>
            <div v-for="f in status.recent_effects" :key="f.seq" class="effect small">
              <b>{{ f.action }}</b> · {{ f.target }}
              <div class="mono muted">{{ f.before || "?" }} → {{ f.after || "?" }}</div>
              <div class="muted">undo: {{ f.undo }}</div>
            </div>
          </section>
        </template>
        </div>
        </Transition>
        </div>
        </div>
      </aside>
    </div>
  </div>
</template>
