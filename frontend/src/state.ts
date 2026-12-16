// One long-poll loop per tab, in `after` mode, so tabs never steal each other's events.

import { reactive } from "vue";
import { api, ApiError, type HubEvent, type MyWork, type Participant, type Topic } from "./api";
import { closeTopicWindows, focusedTopic } from "./wm";
import { chime } from "./sounds";
import { cueFromEvents } from "./mark";

export const state = reactive({
  me: null as Participant | null,
  booting: true,
  online: true,
  work: null as MyWork | null,
  participants: [] as Participant[],
  topics: [] as Topic[],
  timelines: {} as Record<string, HubEvent[]>,
  version: {} as Record<string, number>,
  unread: {} as Record<string, number>,
  // A question or proposal the Inbox scrolls to and marks; `n` makes asking twice for one count.
  inboxFocus: null as { question?: number; proposal?: number; n: number } | null,
  toasts: [] as Toast[],
  sourceUrl: "",
  firstRun: false,
  docker: false,
  maxFileBytes: 50 * 1024 * 1024,
});

export async function loadHealth() {
  try {
    const res = await fetch("/health");
    const health = await res.json();
    state.sourceUrl = health.source_url ?? "";
    state.firstRun = Boolean(health.first_run);
    state.docker = Boolean(health.docker);
    state.maxFileBytes = Number(health.max_file_bytes) || state.maxFileBytes;
  } catch {
    /* keep the defaults */
  }
}

let feedAbort: AbortController | null = null;
let workTimer: number | undefined;
let topicsTimer: number | undefined;

// Short notices, stacked in a corner. `n` counts repeats: the same notice again restarts its time
// instead of stacking a copy.
export interface Toast {
  id: number;
  message: string;
  kind: "error" | "done";
  n: number;
}

const TOASTS_MAX = 4;
let toastId = 0;

export function toast(message: string, kind: Toast["kind"] = "error") {
  const same = state.toasts.find((t) => t.message === message && t.kind === kind);
  if (same) {
    same.n++;
    return;
  }
  state.toasts.push({ id: ++toastId, message, kind, n: 0 });
  if (state.toasts.length > TOASTS_MAX) state.toasts.shift();
}

export function dismissToast(id: number) {
  const i = state.toasts.findIndex((t) => t.id === id);
  if (i >= 0) state.toasts.splice(i, 1);
}

export async function attempt(fn: () => Promise<unknown>): Promise<boolean> {
  try {
    await fn();
    return true;
  } catch (e) {
    toast(e instanceof Error ? e.message : String(e));
    return false;
  }
}

export async function boot() {
  state.booting = true;
  try {
    const work = await api.me();
    state.me = work.me;
    state.work = work;
    await Promise.all([refreshTopics(), refreshParticipants()]);
    startFeed(work.head_seq);
    startPresence();
  } catch (e) {
    state.me = null;
    if (!(e instanceof ApiError && e.status === 403)) toast(String(e));
  } finally {
    state.booting = false;
  }
}

export async function signIn(token: string) {
  await api.signIn(token);
  await boot();
}

export async function signOut() {
  feedAbort?.abort();
  window.clearInterval(presenceTimer);
  await attempt(() => api.signOut());
  state.me = null;
  state.work = null;
  state.timelines = {};
}

export async function refreshTopics() {
  state.topics = await api.topics(true);
}

export async function refreshParticipants() {
  state.participants = await api.participants();
}

let presenceTimer: number | undefined;

// Presence changes without events, so it is polled.
function startPresence() {
  window.clearInterval(presenceTimer);
  presenceTimer = window.setInterval(() => {
    if (state.me && !document.hidden) void refreshParticipants().catch(() => {});
  }, 15000);
}

export function participant(id: string): Participant | undefined {
  return state.participants.find((p) => p.id === id) ?? (state.me?.id === id ? state.me : undefined);
}

export function nameOf(id: string, you = false): string {
  if (you && id === state.me?.id) return "You";
  return participant(id)?.display_name ?? id;
}

export async function refreshWork() {
  state.work = await api.me();
}

export function topicById(id: string): Topic | undefined {
  return state.topics.find((t) => t.id === id);
}

export async function loadTimeline(topicId: string) {
  state.timelines[topicId] = await api.history(topicId);
}

function later(timer: number | undefined, fn: () => void, ms: number): number {
  window.clearTimeout(timer);
  return window.setTimeout(fn, ms);
}

// A deleted topic leaves nothing in this tab either: its windows close, and the new version makes its
// tasks' windows look again and close too.
function forget(topicId: string) {
  closeTopicWindows(topicId);
  state.topics = state.topics.filter((t) => t.id !== topicId);
  delete state.timelines[topicId];
  delete state.unread[topicId];
  state.version[topicId] = (state.version[topicId] ?? 0) + 1;
}

function apply(event: HubEvent) {
  const topic = event.topic;
  if (topic) {
    const timeline = state.timelines[topic];
    if (timeline && !timeline.some((e) => e.seq === event.seq)) timeline.push(event);
    state.version[topic] = (state.version[topic] ?? 0) + 1;
    if (event.actor !== state.me?.id && focusedTopic() !== topic && event.type !== "member.joined") {
      state.unread[topic] = (state.unread[topic] ?? 0) + 1;
    }
  }
  if (event.type === "topic.deleted") forget(event.data.topic_id);
  if (event.type.startsWith("topic.") || event.type.startsWith("member.")) {
    topicsTimer = later(topicsTimer, () => void refreshTopics().catch(() => {}), 300);
  }
  workTimer = later(workTimer, () => void refreshWork().catch(() => {}), 300);
}

async function startFeed(after: number) {
  feedAbort?.abort();
  const abort = new AbortController();
  feedAbort = abort;
  let cursor = after;
  while (!abort.signal.aborted) {
    try {
      const res = await api.events(cursor, 25, abort.signal);
      state.online = true;
      cursor = Math.max(cursor, res.last_seq);
      res.events.forEach(apply);
      chime(res.events, state.me);
      cueFromEvents(res.events);
    } catch (e) {
      if (abort.signal.aborted) return;
      if (e instanceof ApiError && e.status === 403) {
        state.me = null;
        return;
      }
      state.online = false;
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
}
