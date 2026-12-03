<script setup lang="ts">
import { computed, ref } from "vue";
import { api, type Icon } from "../api";
import { attempt, participant, refreshParticipants, state } from "../state";
import { HUES, colorIndexOf } from "../identity";
import Avatar from "./Avatar.vue";

const props = defineProps<{ participantId: string }>();
const emit = defineEmits<{ done: [] }>();

const p = computed(() => participant(props.participantId));
const isHuman = computed(() => p.value?.kind === "human");
const seed = ref<string>(p.value?.icon?.seed ?? props.participantId);
const color = ref<number>(colorIndexOf(props.participantId, p.value?.icon));
const page = ref(0);
const busy = ref(false);

const PER_PAGE = 12;
const seeds = computed(() =>
  Array.from({ length: PER_PAGE }, (_, n) => {
    const i = page.value * PER_PAGE + n;
    return i === 0 ? props.participantId : `${props.participantId}:${i}`;
  }),
);
const draft = computed<Icon>(() => ({ seed: seed.value, color: color.value }));

async function save(icon: Icon) {
  busy.value = true;
  const ok = await attempt(async () => {
    const updated = await api.setIcon(props.participantId, icon);
    if (state.me?.id === updated.id) state.me = { ...state.me, icon: updated.icon };
    await refreshParticipants();
  });
  busy.value = false;
  if (ok) emit("done");
}

function saveChoice() {
  // Only what differs from the id's own look is stored, so a reset is an empty choice.
  const icon: Icon = {};
  if (seed.value !== props.participantId) icon.seed = seed.value;
  if (color.value !== colorIndexOf(props.participantId)) icon.color = color.value;
  void save(icon);
}
</script>

<template>
  <div class="icon-editor">
    <div class="icon-editor-preview">
      <Avatar :id="participantId" :icon="draft" :kind="p?.kind" :size="64" />
      <span class="muted small">{{ p?.display_name ?? participantId }}</span>
    </div>
    <div class="grow icon-editor-choices">
      <fieldset class="field">
        <legend>Color</legend>
        <div class="swatches" role="radiogroup" aria-label="Color">
          <button
            v-for="(hex, i) in HUES"
            :key="hex"
            type="button"
            class="swatch"
            role="radio"
            :aria-checked="color === i"
            :aria-label="`Color ${i + 1}`"
            :style="{ background: hex }"
            @click="color = i"
          />
        </div>
      </fieldset>
      <fieldset v-if="!isHuman" class="field">
        <legend>Mark</legend>
        <div class="sigils" role="radiogroup" aria-label="Mark">
          <button
            v-for="s in seeds"
            :key="s"
            type="button"
            class="sigil-option"
            role="radio"
            :aria-checked="seed === s"
            :aria-label="`Mark ${s}`"
            @click="seed = s"
          >
            <Avatar :id="participantId" :icon="{ seed: s, color }" kind="agent" :size="34" />
          </button>
        </div>
        <button type="button" class="link small sigils-more" @click="page++">Show other marks</button>
      </fieldset>
      <div class="row end">
        <button type="button" class="btn ghost small" :disabled="busy" @click="save({})">Back to the original</button>
        <button type="button" class="btn ghost small" :disabled="busy" @click="emit('done')">Cancel</button>
        <button type="button" class="btn primary small" :disabled="busy" @click="saveChoice">Save icon</button>
      </div>
    </div>
  </div>
</template>
