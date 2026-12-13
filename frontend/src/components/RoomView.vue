<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, toRef, watch } from "vue";
import { nameOf } from "../state";
import { clock } from "../format";
import Avatar from "./Avatar.vue";
import TvNoise from "./TvNoise.vue";
import { closeRoom, openRoom } from "../room/session";
import { StageView } from "../room/view";
import { useLiveView } from "../room/live";

// A view of a topic's room: its agents as figures on a board, acting out what happens in the topic
// as it happens; people watch it from the front. Every view of a topic shows the same room (the side
// column's and a window's alike). In its own window it carries, under the board, the last few things
// that happened in words, so the room can be read too; `compact`, it is the board alone.

// A browser keeps only so many 3D contexts, so a view draws only while it is among the views that
// came forward last (`front`: its window is in front; see room/live.ts); otherwise it lets its
// context go and shows static, as does a view whose context the browser takes back. Its room goes on
// meanwhile.
const props = withDefaults(defineProps<{ topicId: string; compact?: boolean; front?: boolean }>(), { compact: false, front: true });
const emit = defineEmits<{ title: [title: string] }>();
const live = useLiveView(toRef(props, "front"));

const host = ref<HTMLElement | null>(null);
const room = openRoom(props.topicId);
const log = room.log;
const title = computed(() => room.status.value?.topic.title ?? props.topicId);
const lost = ref(false);
// Tuned in: the room has its members and has drawn a frame. Until then, static.
const ready = ref(false);
let view: StageView | null = null;
let tuning = 0;

watch(
  () => room.status.value?.topic.title,
  (t) => t && emit("title", t),
  { immediate: true },
);

function tuneIn() {
  if (view || !host.value) return;
  lost.value = false;
  ready.value = false;
  view = new StageView(host.value);
  view.onSignal = (gone) => (lost.value = gone);
  room.stage.attach(view);
  settle();
}

/** Once the room knows its members, the picture comes through after a frame or two have been drawn. */
function settle() {
  cancelAnimationFrame(tuning);
  if (!view || !room.status.value) return;
  tuning = requestAnimationFrame(() => {
    tuning = requestAnimationFrame(() => (ready.value = !!view));
  });
}

watch(() => room.status.value, settle);

function tuneOut() {
  cancelAnimationFrame(tuning);
  ready.value = false;
  if (!view) return;
  room.stage.detach(view);
  view.dispose();
  view = null;
}

watch(live, (on) => (on ? tuneIn() : tuneOut()));

onMounted(() => {
  if (live.value) tuneIn();
});

onUnmounted(() => {
  tuneOut();
  closeRoom(room);
});
</script>

<template>
  <div class="room-view" :class="{ compact }">
    <div ref="host" class="room-stage" role="img" :aria-label="`The room of ${title}: its agents as figures, acting out what happens in the topic.`">
      <Transition name="tv-static">
        <TvNoise v-if="!live || lost || !ready" :label="live && !lost ? 'TUNING IN' : 'SIGNAL LOST'" />
      </Transition>
    </div>
    <ol v-if="!compact" class="room-log" aria-live="polite">
      <li v-if="!log.length" class="muted small">Nothing yet. What the members do here plays out in the room as it happens.</li>
      <li v-for="l in log" :key="l.seq" class="room-log-line small">
        <Avatar :id="l.actor" :size="18" :presence="false" />
        <span class="ellipsis"><b v-if="l.actor !== 'hub'">{{ nameOf(l.actor) }}</b> {{ l.text }}</span>
        <time :title="l.at">{{ clock(l.at) }}</time>
      </li>
    </ol>
  </div>
</template>
