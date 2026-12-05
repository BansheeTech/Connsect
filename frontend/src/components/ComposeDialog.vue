<script setup lang="ts">
import { nextTick, ref, watch } from "vue";
import { PrismDialog } from "@prism-wm/vue";
import { useDialogPlacement } from "../dialog";

// Room to write a long note. The draft is the composer's own, so closing the dialog keeps it.
const props = withDefaults(defineProps<{ title: string; sending?: boolean; ownerId?: string }>(), {
  sending: false,
  ownerId: undefined,
});
const emit = defineEmits<{ send: [] }>();
const visible = defineModel<boolean>("visible", { required: true });
const draft = defineModel<string>("draft", { required: true });
const { width, onPhone } = useDialogPlacement(visible, 680);

const field = ref<HTMLTextAreaElement | null>(null);
const mac = /Mac|iPhone|iPad/.test(navigator.platform);

// Prism puts the dialog on screen a frame after it opens, so the caret goes in on the next frame.
watch(visible, async (on) => {
  if (!on) return;
  await nextTick();
  requestAnimationFrame(() => {
    const el = field.value;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  });
});

function onKey(e: KeyboardEvent) {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.isComposing) {
    e.preventDefault();
    send();
  }
}

function send() {
  if (!draft.value.trim() || props.sending) return;
  emit("send");
}
</script>

<template>
  <PrismDialog
    v-model:visible="visible"
    :title="title"
    :owner-id="onPhone ? undefined : ownerId"
    :modality="ownerId && !onPhone ? 'window' : 'app'"
    :width="width"
  >
    <div class="compose-body">
      <textarea
        ref="field"
        v-model="draft"
        class="compose-field"
        rows="12"
        placeholder="Write a note. Type @ and an id to address someone."
        @keydown="onKey"
      />
    </div>
    <template #footer>
      <div class="clamp-actions compose-actions">
        <span class="muted small compose-hint">{{ mac ? "⌘" : "Ctrl" }} + Enter sends</span>
        <button type="button" class="btn small" @click="visible = false">Close</button>
        <button type="button" class="btn small primary" :disabled="sending || !draft.trim()" @click="send">Send</button>
      </div>
    </template>
  </PrismDialog>
</template>
