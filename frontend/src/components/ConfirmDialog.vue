<script setup lang="ts">
import { PrismDialog } from "@prism-wm/vue";
import { useDialogPlacement } from "../dialog";

// Asks before an action that is hard to take back, in a dialog of the hub rather than the browser's.
withDefaults(
  defineProps<{ title: string; message: string; confirmLabel: string; danger?: boolean; ownerId?: string }>(),
  { danger: false, ownerId: undefined },
);
const emit = defineEmits<{ confirm: [] }>();
const visible = defineModel<boolean>("visible", { required: true });
const { width, onPhone } = useDialogPlacement(visible, 420);

function confirm() {
  visible.value = false;
  emit("confirm");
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
    <p class="confirm-message">{{ message }}</p>
    <template #footer>
      <div class="clamp-actions">
        <button type="button" class="btn small" @click="visible = false">Cancel</button>
        <button type="button" class="btn small" :class="danger ? 'danger' : 'primary'" @click="confirm">{{ confirmLabel }}</button>
      </div>
    </template>
  </PrismDialog>
</template>
