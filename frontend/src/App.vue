<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { PrismWindowManager, useWindowManager, type WindowState } from "@prism-wm/vue";
import { DOCK_HEIGHT, focusedTopic, open, wm } from "./wm";
import { boot, loadHealth, signOut, state } from "./state";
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
import BrandMark from "./components/BrandMark.vue";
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
} as const;

const resolve = (win: WindowState) => COMPONENTS[win.appId as keyof typeof COMPONENTS];

const wmState = useWindowManager(wm);
const taskbar = computed(() => wmState.value.windows.filter((w) => w.kind !== "dialog" && !w.isClosing));

const waitingOnMe = computed(() => {
  const w = state.work;
  if (!w) return 0;
  return w.to_review.length + w.questions_for_me.length + w.votes_for_me.length + w.approvals_to_decide.length;
});

const onlineAgents = computed(() => state.participants.filter((p) => p.kind === "agent" && p.online).map((p) => p.id));
const roomLabel = computed(() => {
  const n = onlineAgents.value.length;
  if (n) return `${n} agent${n === 1 ? "" : "s"} online`;
  if (!state.me?.can_approve) return "No agents online";
  return state.participants.some((p) => p.kind === "agent") ? "Agents" : "Connect an agent";
});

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
    <PrismWindowManager :store="wm" :resolve-component="resolve" :is-mobile="isMobile" :taskbar-height="DOCK_HEIGHT" motion="standard">
      <template #icon="{ window }">
        <span class="win-glyph"><WindowGlyph :app="window.appId" /></span>
      </template>
    </PrismWindowManager>

    <nav class="dock" aria-label="Connsect">
      <div class="brand"><BrandMark :size="22" /><span class="brand-name">Connsect</span></div>
      <span class="sep" />
      <button class="btn" @click="open.inbox()">
        Inbox
        <span v-if="waitingOnMe" class="badge" :title="`${waitingOnMe} things wait on you`">{{ waitingOnMe }}</span>
      </button>
      <button class="btn primary" @click="open.newTopic()">New topic</button>
      <template v-if="taskbar.length">
        <span class="sep" />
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
          <span v-if="unreadFor(win)" class="badge">{{ unreadFor(win) }}</span>
        </button>
      </template>
      <span class="spacer" />
      <component
        :is="state.me.can_approve ? 'button' : 'span'"
        class="room"
        :title="state.me.can_approve ? 'Add agents and see who is connected' : 'Agents connected now'"
        @click="state.me.can_approve && open.agents()"
      >
        <AvatarStack v-if="onlineAgents.length" :ids="onlineAgents" :size="22" :max="5" />
        <span class="room-label">{{ roomLabel }}</span>
      </component>
      <span class="sep" />
      <span class="presence" :class="{ offline: !state.online }" :title="state.online ? 'Connected to the hub' : 'Reconnecting…'" />
      <button class="who" title="Your name, icon and appearance" @click="open.profile()">
        <Avatar :id="state.me.id" :size="24" />
        <span class="who-name">{{ state.me.display_name }}<small v-if="state.me.can_approve"> approver</small></span>
      </button>
      <a v-if="state.sourceUrl" class="btn ghost" :href="state.sourceUrl" target="_blank" rel="noopener" title="Source code (MIT)">Source</a>
      <button class="btn ghost" @click="signOut">Sign out</button>
    </nav>
  </template>

  <div
    v-if="state.toast"
    class="toast"
    :class="state.toastKind"
    :role="state.toastKind === 'error' ? 'alert' : 'status'"
    @click="state.toast = ''"
  >
    {{ state.toast }}
  </div>
</template>
