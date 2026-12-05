<script setup lang="ts">
import { nextTick, ref } from "vue";

// Withdraw or turn down a question, with an optional reason the other side reads.
const props = withDefaults(defineProps<{ label: string; small?: boolean }>(), { small: false });
const emit = defineEmits<{ confirm: [reason: string] }>();

const asking = ref(false);
const reason = ref("");
const input = ref<HTMLInputElement | null>(null);

async function start() {
  asking.value = true;
  await nextTick();
  input.value?.focus();
}

function confirm() {
  emit("confirm", reason.value.trim());
  asking.value = false;
  reason.value = "";
}
</script>

<template>
  <button v-if="!asking" type="button" class="link small cancel-question" @click="start">{{ props.label }}</button>
  <form v-else class="cancel-question-form" @submit.prevent="confirm" @keydown.esc="asking = false">
    <input ref="input" v-model="reason" class="input" :class="{ small }" maxlength="300" placeholder="Why? (optional)" />
    <div class="row">
      <button class="btn danger" :class="{ small }">{{ props.label }}</button>
      <button type="button" class="btn ghost" :class="{ small }" @click="asking = false">Keep it</button>
    </div>
  </form>
</template>
