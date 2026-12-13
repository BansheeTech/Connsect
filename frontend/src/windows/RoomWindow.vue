<script setup lang="ts">
import { wm } from "../wm";
import { useInFront } from "../room/live";
import RoomView from "../components/RoomView.vue";

// A topic's room in a window of its own, with its last happenings in words under the board.
const props = defineProps<{ topicId: string; _windowId?: string }>();
const inFront = useInFront(() => props._windowId);

function retitle(title: string) {
  if (props._windowId) wm.updateWindowTitle(props._windowId, `Room · ${title}`);
}
</script>

<template>
  <RoomView :topic-id="topicId" :front="inFront" @title="retitle" />
</template>
