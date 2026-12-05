<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import TextDialog from "./TextDialog.vue";

// A question or proposal in a topic's side column. The column is narrow, so the text takes three lines
// and each option one; when something is cut, a button leads to the whole of it: to the Inbox when
// the choice is yours to make, to a dialog otherwise.
const props = withDefaults(
  defineProps<{ text: string; options: string[]; actionable: boolean; title: string; inboxLabel: string; ownerId?: string }>(),
  { ownerId: undefined },
);
const emit = defineEmits<{ pick: [option: string]; inbox: [] }>();

const root = ref<HTMLElement | null>(null);
const textEl = ref<HTMLElement | null>(null);
const cut = ref(false);
const reading = ref(false);
const whole = computed(() => `${props.text}\n\n${props.options.map((o) => `• ${o}`).join("\n")}`);

function measure() {
  const text = textEl.value;
  const lines = [...(root.value?.querySelectorAll<HTMLElement>(".btn.option > span, .ellipsis") ?? [])];
  cut.value =
    (!!text && text.scrollHeight > text.clientHeight + 1) || lines.some((node) => node.scrollWidth > node.clientWidth + 1);
}

let observer: ResizeObserver | undefined;
onMounted(() => {
  measure();
  observer = new ResizeObserver(measure);
  if (root.value) observer.observe(root.value);
});
onUnmounted(() => observer?.disconnect());
watch(
  () => [props.text, props.options, props.actionable],
  () => nextTick(measure),
);
</script>

<template>
  <article ref="root" class="card">
    <slot />
    <p ref="textEl" class="small clamp-3">{{ text }}</p>
    <slot name="below" />
    <div v-if="actionable" class="row wrap">
      <button v-for="o in options" :key="o" class="btn small option" :title="o" @click="emit('pick', o)"><span>{{ o }}</span></button>
    </div>
    <div v-else class="side-options">
      <span v-for="o in options" :key="o" class="muted small ellipsis" :title="o">{{ o }}</span>
    </div>
    <div v-if="cut || $slots.actions" class="row wrap between">
      <template v-if="cut">
        <button v-if="actionable" type="button" class="link small" @click="emit('inbox')">{{ inboxLabel }}</button>
        <button v-else type="button" class="link small" @click="reading = true">Read more</button>
      </template>
      <slot name="actions" />
    </div>
    <TextDialog v-model:visible="reading" :text="whole" :title="title" :owner-id="ownerId" />
  </article>
</template>
