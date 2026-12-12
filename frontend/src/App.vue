<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, onUnmounted, ref, watch } from "vue";
import { PrismWindowManager, useWindowManager, type WindowState } from "@prism-wm/vue";
import { DOCK_HEIGHT, focusedTopic, open, wm } from "./wm";
import { boot, loadHealth, signOut, state } from "./state";
import { windowStyle } from "./theme";
import { cueMark } from "./mark";
import SignIn from "./components/SignIn.vue";
import InboxWindow from "./windows/InboxWindow.vue";
import TopicWindow from "./windows/TopicWindow.vue";
import TaskWindow from "./windows/TaskWindow.vue";
import NewTopicWindow from "./windows/NewTopicWindow.vue";
import NewTaskWindow from "./windows/NewTaskWindow.vue";
import ProposeWindow from "./windows/ProposeWindow.vue";
import CloseTopicWindow from "./windows/CloseTopicWindow.vue";
import AgentsWindow from "./windows/AgentsWindow.vue";
import ProfileWindow from "./windows/ProfileWindow.vue";
import Avatar from "./components/Avatar.vue";
import AvatarStack from "./components/AvatarStack.vue";
import Toasts from "./components/Toasts.vue";
import BrandMark from "./components/BrandMark.vue";
import RoomTuning from "./components/RoomTuning.vue";
import DeskArt from "./components/DeskArt.vue";
import WindowGlyph from "./components/WindowGlyph.vue";

const COMPONENTS = {
  agents: AgentsWindow,
  profile: ProfileWindow,
  inbox: InboxWindow,
  topic: TopicWindow,
  task: TaskWindow,
  "new-topic": NewTopicWindow,
  "new-task": NewTaskWindow,
  propose: ProposeWindow,
  "close-topic": CloseTopicWindow,
  // The room brings Three.js along, so it loads the first time one opens, not with the app; static
  // shows meanwhile.
  room: defineAsyncComponent({ loader: () => import("./windows/RoomWindow.vue"), loadingComponent: RoomTuning, delay: 0 }),
} as const;

const resolve = (win: WindowState) => COMPONENTS[win.appId as keyof typeof COMPONENTS];

const wmState = useWindowManager(wm);
// Inbox, New topic, Agents and your profile have their own buttons in the dock. Their windows show
// there, as a mark under the button, not as a second item in the strip; the button then brings them
// up or tucks them away.
const LAUNCHED = new Set(["inbox", "new-topic", "agents", "profile"]);
const taskbar = computed(() => wmState.value.windows.filter((w) => w.kind !== "dialog" && !w.isClosing && !LAUNCHED.has(w.appId)));

function launched(appId: string): WindowState | undefined {
  return wmState.value.windows.find((w) => w.appId === appId && !w.isClosing);
}

function launcherState(appId: string): "" | "open" | "active" {
  const win = launched(appId);
  if (!win) return "";
  return win.id === wmState.value.activeWindowId && !win.isMinimized ? "active" : "open";
}

// A window's item grows into the strip with a little spring, and its neighbours slide aside instead of
// jumping; a closed one shrinks away. Width, padding and the strip's gap all go to nothing, so the
// space it takes opens and closes smoothly.
// The separator before the first item shows at once, so the item pops in at its final place, and it
// goes only once the last item has shrunk away.
const POP_OUT_MS = 200;

function collapsed(el: HTMLElement): Keyframe {
  const gap = el.parentElement ? parseFloat(getComputedStyle(el.parentElement).columnGap) || 0 : 0;
  return {
    width: "0px",
    paddingLeft: "0px",
    paddingRight: "0px",
    marginLeft: `${el.previousElementSibling ? -gap : 0}px`,
    marginRight: "0px",
    opacity: 0,
  };
}

function expanded(el: HTMLElement): Keyframe {
  const style = getComputedStyle(el);
  return {
    width: `${el.offsetWidth}px`,
    paddingLeft: style.paddingLeft,
    paddingRight: style.paddingRight,
    marginLeft: style.marginLeft,
    marginRight: style.marginRight,
    opacity: 1,
  };
}

function popIn(el: Element, done: () => void) {
  const node = el as HTMLElement;
  if (node.classList.contains("sep")) return done();
  const open = expanded(node);
  node.style.overflow = "hidden";
  const grow = node.animate([collapsed(node), open], { duration: 260, easing: "cubic-bezier(0.2, 0, 0, 1)" });
  node.animate(
    [{ transform: "scale(0.4)" }, { transform: "scale(1.08)", offset: 0.6 }, { transform: "scale(1)" }],
    { duration: 420, easing: "ease-out" },
  );
  grow.onfinish = grow.oncancel = () => {
    node.style.overflow = "";
    done();
  };
}

function popOut(el: Element, done: () => void) {
  const node = el as HTMLElement;
  if (node.classList.contains("sep")) {
    window.setTimeout(done, POP_OUT_MS);
    return;
  }
  const open = expanded(node);
  node.style.overflow = "hidden";
  const shrink = node.animate(
    [
      { ...open, transform: "scale(1)" },
      { ...collapsed(node), transform: "scale(0.6)" },
    ],
    { duration: POP_OUT_MS, easing: "cubic-bezier(0.4, 0, 1, 1)", fill: "forwards" },
  );
  shrink.onfinish = shrink.oncancel = () => done();
}

function launch(appId: string, openIt: () => void) {
  const win = launched(appId);
  if (win) wm.toggleMinimizeWindow(win.id);
  else openIt();
}

const waitingOnMe = computed(() => {
  const w = state.work;
  if (!w) return 0;
  return w.to_review.length + w.questions_for_me.length + w.votes_for_me.length + w.approvals_to_decide.length;
});

const agents = computed(() => state.participants.filter((p) => p.kind === "agent").map((p) => p.id));
const onlineAgents = computed(() => state.participants.filter((p) => p.kind === "agent" && p.online).map((p) => p.id));
const roomLabel = computed(() => {
  const total = agents.value.length;
  if (!total) return state.me?.can_approve ? "Connect an agent" : "No agents yet";
  return `${onlineAgents.value.length} of ${total} agent${total === 1 ? "" : "s"} online`;
});

const onGithub = computed(() => /^https:\/\/github\.com\//.test(state.sourceUrl ?? ""));
// GitHub's mark, from Primer Octicons (MIT).
const GITHUB_MARK =
  "M8 0c4.42 0 8 3.58 8 8a8.013 8.013 0 0 1-5.45 7.59c-.4.08-.55-.17-.55-.38 0-.27.01-1.13.01-2.2 0-.75-.25-1.23-.54-1.48 1.78-.2 3.65-.88 3.65-3.95 0-.88-.31-1.59-.82-2.15.08-.2.36-1.02-.08-2.12 0 0-.67-.22-2.2.82-.64-.18-1.32-.27-2-.27-.68 0-1.36.09-2 .27-1.53-1.03-2.2-.82-2.2-.82-.44 1.1-.16 1.92-.08 2.12-.51.56-.82 1.28-.82 2.15 0 3.06 1.86 3.75 3.64 3.95-.23.2-.44.55-.51 1.07-.46.21-1.61.55-2.33-.66-.15-.24-.6-.83-1.23-.82-.67.01-.27.38.01.53.34.19.73.9.82 1.13.16.45.68 1.31 2.69.94 0 .67.01 1.3.01 1.49 0 .21-.15.45-.55.38A7.995 7.995 0 0 1 0 8c0-4.42 3.58-8 8-8Z";

function unreadFor(win: WindowState): number {
  const topicId = win.data?.topicId as string | undefined;
  return win.appId === "topic" && topicId ? (state.unread[topicId] ?? 0) : 0;
}

watch(
  () => [wmState.value.activeWindowId, wmState.value.windows.map((w) => w.isMinimized).join()],
  () => {
    const topic = focusedTopic();
    if (topic) state.unread[topic] = 0;
  },
);

watch(
  () => state.me,
  (me) => {
    if (me && wm.getState().windows.length === 0) open.inbox();
    if (!me) wm.closeAllWindows();
  },
);

// The mark in the dock reacts: a hop when a topic window opens, a jump when something new waits on you,
// a look to the right, where the agents are, when one connects.
const topicWindows = computed(() => wmState.value.windows.filter((w) => w.appId === "topic" && !w.isClosing).map((w) => w.id));
watch(topicWindows, (now, before) => {
  if (now.some((id) => !before.includes(id))) cueMark("hop");
});
watch(waitingOnMe, (now, before) => {
  if (now > before) cueMark("alert");
});
// The first list after signing in only says who was already there.
let seenOnline: Set<string> | null = null;
watch(onlineAgents, (now) => {
  if (seenOnline && now.some((id) => !seenOnline!.has(id))) cueMark("notice");
  if (seenOnline || state.participants.length) seenOnline = new Set(now);
});

const isMobile = ref(false);
const mq = window.matchMedia("(max-width: 768px)");
const syncMobile = () => (isMobile.value = mq.matches);
syncMobile();
mq.addEventListener("change", syncMobile);
onUnmounted(() => mq.removeEventListener("change", syncMobile));

onMounted(() => {
  void loadHealth();
  void boot();
});
</script>

<template>
  <div v-if="state.booting" class="splash"><BrandMark :size="36" class="splash-mark" /></div>
  <SignIn v-else-if="!state.me" />
  <template v-else>
    <DeskArt />
    <PrismWindowManager
      :store="wm"
      :resolve-component="resolve"
      :is-mobile="isMobile"
      :taskbar-height="DOCK_HEIGHT"
      :appearance="windowStyle"
      motion="standard"
    >
      <template #icon="{ window }">
        <span class="win-glyph"><WindowGlyph :app="window.appId" /></span>
      </template>
    </PrismWindowManager>

    <nav class="dock" aria-label="Connsect">
      <div class="brand">
        <BrandMark :size="22" alive :waiting="waitingOnMe > 0" :offline="!state.online" /><span class="brand-name">Connsect</span>
      </div>
      <span class="sep" />
      <button
        class="btn dock-inbox launcher"
        :class="launcherState('inbox')"
        :data-dock-window="launched('inbox')?.id"
        title="Inbox"
        @click="launch('inbox', open.inbox)"
      >
        <span class="dock-inbox-glyph"><WindowGlyph app="inbox" /></span>
        <span class="dock-inbox-label">Inbox</span>
        <span v-if="waitingOnMe" :key="waitingOnMe" class="badge pop" :title="`${waitingOnMe} things wait on you`">{{ waitingOnMe }}</span>
      </button>
      <button
        class="btn primary dock-new launcher"
        :class="launcherState('new-topic')"
        :data-dock-window="launched('new-topic')?.id"
        title="New topic"
        aria-label="New topic"
        @click="launch('new-topic', open.newTopic)"
      >
        <svg class="dock-new-glyph" width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
          <path d="M7 2.5v9M2.5 7h9" />
        </svg>
        <span class="dock-new-label">New topic</span>
      </button>
      <!-- Only the open windows scroll, so the controls on the right stay in reach on a phone. -->
      <TransitionGroup tag="div" class="dock-windows" :css="false" @enter="popIn" @leave="popOut">
        <span v-if="taskbar.length" key="sep" class="sep" />
        <button
          v-for="win in taskbar"
          :key="win.id"
          class="dock-item"
          :class="{ active: win.id === wmState.activeWindowId && !win.isMinimized, minimized: win.isMinimized }"
          :data-dock-window="win.id"
          :title="win.title"
          @click="wm.toggleMinimizeWindow(win.id)"
        >
          <span class="dock-glyph"><WindowGlyph :app="win.appId" /></span>
          <span class="dock-title">{{ win.title }}</span>
          <span v-if="unreadFor(win)" :key="unreadFor(win)" class="badge pop">{{ unreadFor(win) }}</span>
        </button>
      </TransitionGroup>
      <component
        :is="state.me.can_approve ? 'button' : 'span'"
        class="room launcher"
        :class="launcherState('agents')"
        :data-dock-window="launched('agents')?.id"
        :title="state.me.can_approve ? 'Add agents and see who is connected' : 'Agents connected now'"
        :aria-label="roomLabel"
        @click="state.me.can_approve && launch('agents', open.agents)"
      >
        <!-- Every agent, with its presence dot, says more than a word; with none yet, the word invites. -->
        <AvatarStack v-if="agents.length" :ids="agents" :size="isMobile ? 18 : 22" :max="isMobile ? 3 : 6" />
        <template v-else>
          <span class="room-glyph"><WindowGlyph app="agents" /></span>
          <span class="room-label">{{ roomLabel }}</span>
        </template>
      </component>
      <span class="sep" />
      <!-- On a phone the dot moves onto your icon, so it takes no room of its own. -->
      <span class="presence dock-presence" :class="{ offline: !state.online }" :title="state.online ? 'Connected to the hub' : 'Reconnecting…'" />
      <button
        class="who launcher"
        :class="launcherState('profile')"
        :data-dock-window="launched('profile')?.id"
        :title="`Your name, icon and appearance${state.online ? '' : ' (reconnecting…)'}`"
        @click="launch('profile', open.profile)"
      >
        <span class="who-avatar">
          <Avatar :id="state.me.id" :size="24" />
          <span class="presence who-presence" :class="{ offline: !state.online }" aria-hidden="true" />
        </span>
        <span class="who-name">{{ state.me.display_name }}<small v-if="state.me.can_approve"> approver</small></span>
      </button>
      <a
        v-if="state.sourceUrl"
        class="btn ghost dock-icon"
        :href="state.sourceUrl"
        target="_blank"
        rel="noopener"
        :title="onGithub ? 'Source code on GitHub (MIT)' : 'Source code (MIT)'"
        :aria-label="onGithub ? 'Source code on GitHub' : 'Source code'"
      >
        <svg v-if="onGithub" width="18" height="18" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
          <path :d="GITHUB_MARK" />
        </svg>
        <svg v-else width="18" height="18" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M5.5 4.5 2 8l3.5 3.5M10.5 4.5 14 8l-3.5 3.5" />
        </svg>
      </a>
      <button class="btn ghost dock-icon dock-signout" title="Sign out" aria-label="Sign out" @click="signOut">
        <svg width="17" height="17" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M6.5 2.5h-3a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h3" />
          <path d="M10.5 11 13.5 8l-3-3M13.5 8H6.5" />
        </svg>
      </button>
    </nav>
  </template>

  <Toasts />
</template>
