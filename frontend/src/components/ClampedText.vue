<script setup lang="ts">
import { nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { PrismDialog } from "@prism-wm/vue";
import { copy } from "../connect";
import { toast } from "../state";

// Long goals and summaries take a line or two; the whole text opens in a dialog.
const props = withDefaults(defineProps<{ text: string; title: string; lines?: number; ownerId?: string }>(), {
  lines: 1,
  ownerId: undefined,
});

const el = ref<HTMLElement | null>(null);
const overflowing = ref(false);
const open = ref(false);

function measure() {
  const node = el.value;
  overflowing.value = !!node && node.scrollHeight > node.clientHeight + 1;
}

// Prism measures the dialog's height at this width, so it must fit the screen. It centres the dialog
// over its owner window, using the window's desktop bounds; on phones the window fills the screen
// instead, so there the dialog belongs to the whole app and is centred on the screen.
const MAX_WIDTH = 560;
const MARGIN = 16;
const width = ref(MAX_WIDTH);
const onPhone = ref(false);

function show() {
  width.value = Math.min(MAX_WIDTH, window.innerWidth - 2 * MARGIN);
  onPhone.value = window.matchMedia("(max-width: 768px)").matches;
  open.value = true;
}

const copied = ref(false);
async function copyText() {
  if (!(await copy(props.text))) return toast("Could not copy: select the text and copy it by hand");
  copied.value = true;
  window.setTimeout(() => (copied.value = false), 2000);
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
    <div ref="el" class="clamp-text" :style="{ WebkitLineClamp: lines }">{{ text }}</div>
    <button v-if="overflowing" type="button" class="link small clamp-more" @click="show">View more</button>
    <PrismDialog
      v-model:visible="open"
      :title="title"
      :owner-id="onPhone ? undefined : ownerId"
      :modality="ownerId && !onPhone ? 'window' : 'app'"
      :width="width"
      mask-closable
    >
      <div class="clamp-full">{{ text }}</div>
      <template #footer>
        <div class="clamp-actions">
          <button type="button" class="btn small" @click="copyText">{{ copied ? "Copied" : "Copy" }}</button>
          <button type="button" class="btn small primary" @click="open = false">Close</button>
        </div>
      </template>
    </PrismDialog>
  </div>
</template>
