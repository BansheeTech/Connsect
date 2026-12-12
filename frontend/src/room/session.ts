import { computed, effectScope, ref, shallowRef, watch, type Ref } from "vue";
import { api, type HubEvent, type TopicStatus } from "../api";
import { attempt, loadTimeline, nameOf, participant, state } from "../state";
import { describe } from "../format";
import { colorOf } from "../identity";
import { plainText } from "../markdown";
import type { Presence } from "./figure";
import { Stage } from "./stage";

// A topic's room while anything shows it: the stage, fed with the topic's events and status once,
// whatever number of views draw it. The first view to open a topic's room starts it; when the last
// one closes, it goes.

export interface LogLine {
  seq: number;
  actor: string;
  text: string;
  at: string;
}

export interface RoomSession {
  readonly topicId: string;
  readonly stage: Stage;
  readonly status: Ref<TopicStatus | null>;
  /** The last few things that happened, newest first, in words. */
  readonly log: Ref<LogLine[]>;
}

interface Running extends RoomSession {
  users: number;
  stop(): void;
}

const rooms = new Map<string, Running>();

export function openRoom(topicId: string): RoomSession {
  let room = rooms.get(topicId);
  if (!room) {
    room = start(topicId);
    rooms.set(topicId, room);
  }
  room.users += 1;
  return room;
}

export function closeRoom(session: RoomSession) {
  const room = rooms.get(session.topicId);
  if (!room || room !== session) return;
  room.users -= 1;
  if (room.users > 0) return;
  rooms.delete(session.topicId);
  room.stop();
}

function presenceOf(m: TopicStatus["members"][number]): Presence {
  if (m.silent || !m.joined) return "asleep";
  return m.listening ? "listening" : m.online ? "awake" : "asleep";
}

function caption(e: HubEvent): string {
  if (e.type === "note") {
    const to = (e.data.mentions ?? []).map((m: string) => nameOf(m)).join(", ");
    const words = plainText(e.data.text ?? "");
    return `${to ? `said to ${to}` : "said"}: ${words.length > 90 ? `${words.slice(0, 89)}…` : words}`;
  }
  return describe(e, nameOf).text;
}

function start(topicId: string): Running {
  const stage = new Stage();
  const status = shallowRef<TopicStatus | null>(null);
  const log = ref<LogLine[]>([]);
  const scope = effectScope(true);
  let stopped = false;
  // What happened before the room opened is already in place; only what comes next is acted out.
  let seen = Infinity;

  // The agents are the figures; the people are who watch the room, so they are not in it.
  function sync() {
    const s = status.value;
    if (stopped || !s) return;
    const agents = s.members.filter((m) => m.kind !== "human");
    stage.setMembers(
      agents.map((m) => ({
        id: m.id,
        name: m.display_name,
        color: colorOf(m.id, participant(m.id)?.icon),
        seed: participant(m.id)?.icon?.seed ?? m.id,
      })),
      s.members.filter((m) => m.kind === "human").map((m) => m.id),
    );
    for (const m of agents) stage.setPresence(m.id, presenceOf(m));
    stage.setState(s.tasks, s.files?.length ?? 0, s.open_questions);
    stage.setClosed(s.topic.status !== "open");
  }

  async function refresh() {
    const s = await api.topic(topicId);
    if (stopped) return;
    status.value = s;
    sync();
  }

  // Status changes (cards, files, who listens) come with events; they are read again shortly after.
  let refreshTimer: number | undefined;
  function refreshSoon() {
    window.clearTimeout(refreshTimer);
    refreshTimer = window.setTimeout(() => void attempt(refresh), 1200);
  }

  const events = computed<HubEvent[]>(() => state.timelines[topicId] ?? []);
  scope.run(() =>
    watch(
      () => events.value.length,
      () => {
        for (const e of events.value) {
          if (e.seq <= seen) continue;
          seen = e.seq;
          stage.play(e.type, e.actor, e.data ?? {});
          log.value = [{ seq: e.seq, actor: e.actor, text: caption(e), at: e.at }, ...log.value].slice(0, 3);
        }
        refreshSoon();
      },
    ),
  );

  // Presence has no event of its own: who listens is read every little while.
  const poll = window.setInterval(() => void refresh().catch(() => {}), 15_000);
  // The room is made of the windows' paper and ink, so it follows the theme.
  const themeWatch = new MutationObserver(() => stage.applyPalette());
  themeWatch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  void attempt(async () => {
    if (!state.timelines[topicId]) await loadTimeline(topicId);
    await refresh();
    seen = Math.max(0, ...events.value.map((e) => e.seq));
    log.value = [...events.value]
      .filter((e) => e.type !== "member.joined")
      .slice(-3)
      .reverse()
      .map((e) => ({ seq: e.seq, actor: e.actor, text: caption(e), at: e.at }));
  });

  return {
    topicId,
    stage,
    status,
    log,
    users: 0,
    stop() {
      stopped = true;
      scope.stop();
      window.clearInterval(poll);
      window.clearTimeout(refreshTimer);
      themeWatch.disconnect();
      stage.dispose();
    },
  };
}
