<script setup lang="ts">
import { ref } from "vue";
import { PrismDialog } from "@prism-wm/vue";
import { copy } from "../connect";
import { renderMarkdown } from "../markdown";
import { useDialogPlacement } from "../dialog";
import { toast } from "../state";

// A long text, whole, with a button to copy it. With `markdown` it is shown rendered; Copy still
// copies the source.
const props = withDefaults(defineProps<{ text: string; title: string; ownerId?: string; markdown?: boolean }>(), {
  ownerId: undefined,
  markdown: false,
});
const visible = defineModel<boolean>("visible", { required: true });
const { width, onPhone } = useDialogPlacement(visible, 560);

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
    <div v-if="markdown" class="clamp-full md" v-html="renderMarkdown(text)" />
    <div v-else class="clamp-full">{{ text }}</div>
    <template #footer>
      <div class="clamp-actions">
        <button type="button" class="btn small" @click="copyText">{{ copied ? "Copied" : "Copy" }}</button>
        <button type="button" class="btn small primary" @click="visible = false">Close</button>
      </div>
    </template>
  </PrismDialog>
</template>
