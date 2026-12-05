<script setup lang="ts">
import { ref, watch } from "vue";
import { PrismDialog } from "@prism-wm/vue";
import { copy } from "../connect";
import { toast } from "../state";

// A long text, whole, with a button to copy it.
const props = withDefaults(defineProps<{ text: string; title: string; ownerId?: string }>(), { ownerId: undefined });
const visible = defineModel<boolean>("visible", { required: true });

// Prism measures the dialog's height at this width, so it must fit the screen. It centres the dialog
// over its owner window, using the window's desktop bounds; on phones the window fills the screen
// instead, so there the dialog belongs to the whole app and is centred on the screen.
const MAX_WIDTH = 560;
const MARGIN = 16;
const width = ref(MAX_WIDTH);
const onPhone = ref(false);

watch(
  visible,
  (on) => {
    if (!on) return;
    width.value = Math.min(MAX_WIDTH, window.innerWidth - 2 * MARGIN);
    onPhone.value = window.matchMedia("(max-width: 768px)").matches;
  },
  { immediate: true },
);

const copied = ref(false);
async function copyText() {
  if (!(await copy(props.text))) return toast("Could not copy: select the text and copy it by hand");
  copied.value = true;
  window.setTimeout(() => (copied.value = false), 2000);
}
</script>

<template>
  <PrismDialog
    v-model:visible="visible"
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
        <button type="button" class="btn small primary" @click="visible = false">Close</button>
      </div>
    </template>
  </PrismDialog>
</template>
