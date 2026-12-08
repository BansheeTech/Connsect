<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { plainText } from "../markdown";
import TextDialog from "./TextDialog.vue";

// Long goals and summaries take a line or two, without their Markdown marks; the whole text opens,
// rendered, in a dialog.
const props = withDefaults(defineProps<{ text: string; title: string; lines?: number; ownerId?: string }>(), {
  lines: 1,
  ownerId: undefined,
});

const preview = computed(() => plainText(props.text));
const el = ref<HTMLElement | null>(null);
const overflowing = ref(false);
const open = ref(false);

function measure() {
  const node = el.value;
  overflowing.value = !!node && node.scrollHeight > node.clientHeight + 1;
}

let observer: ResizeObserver | undefined;
onMounted(() => {
  measure();
  observer = new ResizeObserver(measure);
  if (el.value) observer.observe(el.value);
});
onUnmounted(() => observer?.disconnect());
watch(
  () => [props.text, props.lines],
  () => nextTick(measure),
);
</script>

<template>
  <div class="clamp">
    <div ref="el" class="clamp-text" :style="{ WebkitLineClamp: lines }">{{ preview }}</div>
    <button v-if="overflowing" type="button" class="link small clamp-more" @click="open = true">View more</button>
    <TextDialog v-model:visible="open" :text="text" :title="title" :owner-id="ownerId" markdown />
  </div>
</template>
