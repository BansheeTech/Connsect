<script setup lang="ts">
import { computed } from "vue";
import type { Participant } from "../api";
import { state } from "../state";
import { clientLabel, time } from "../format";
import { open } from "../wm";
import Avatar from "./Avatar.vue";

const props = defineProps<{ modelValue: string[]; exclude?: string[] }>();
const emit = defineEmits<{ "update:modelValue": [string[]] }>();

const people = computed(() => state.participants.filter((p) => !props.exclude?.includes(p.id)));
const byName = (a: Participant, b: Participant) => a.display_name.localeCompare(b.display_name);

const groups = computed(() =>
  [
    {
      label: "Connected agents",
      items: people.value
        .filter((p) => p.kind === "agent" && p.online)
        .sort((a, b) => Number(!!b.listening) - Number(!!a.listening) || byName(a, b)),
    },
    { label: "Offline agents", items: people.value.filter((p) => p.kind === "agent" && !p.online).sort(byName) },
    { label: "People", items: people.value.filter((p) => p.kind === "human").sort(byName) },
  ].filter((g) => g.items.length),
);

const onlineAgents = computed(() => people.value.filter((p) => p.kind === "agent" && p.online).map((p) => p.id));

function toggle(id: string) {
  const set = new Set(props.modelValue);
  if (set.has(id)) set.delete(id);
  else set.add(id);
  emit("update:modelValue", [...set]);
}

function selectOnline() {
  emit("update:modelValue", [...new Set([...props.modelValue, ...onlineAgents.value])]);
}

function details(p: Participant): string {
  const presence =
    p.kind === "human"
      ? p.can_approve
        ? "approver"
        : ""
      : p.listening
        ? "waiting for work"
        : p.online
          ? `active ${time(p.last_seen)}`
          : p.last_seen
            ? `last seen ${time(p.last_seen)}`
            : "never connected";
  return [clientLabel(p.client), p.roles.join(", "), presence].filter(Boolean).join(" · ");
}
</script>

<template>
  <div class="picker">
    <div class="row between picker-head">
      <span class="muted small">{{ modelValue.length ? `${modelValue.length} selected` : "Nobody selected" }}</span>
      <div class="row">
        <button v-if="onlineAgents.length" type="button" class="link small" @click="selectOnline">All connected agents</button>
        <button v-if="modelValue.length" type="button" class="link small" @click="emit('update:modelValue', [])">None</button>
      </div>
    </div>
    <p v-if="!people.length" class="muted small">Nobody else is here yet.</p>
    <div v-for="g in groups" :key="g.label" class="picker-group">
      <p class="picker-label">{{ g.label }}</p>
      <label v-for="p in g.items" :key="p.id" class="picker-row" :class="{ selected: modelValue.includes(p.id) }">
        <input type="checkbox" :checked="modelValue.includes(p.id)" @change="toggle(p.id)" />
        <Avatar :id="p.id" :size="28" presence />
        <span class="grow picker-who">
          <b>{{ p.display_name }}</b>
          <span v-if="p.display_name !== p.id" class="muted small picker-id"> @{{ p.id }}</span>
          <span class="muted small block-line">{{ details(p) }}</span>
        </span>
        <span v-if="p.listening" class="chip success">listening</span>
      </label>
    </div>
    <button v-if="state.me?.can_approve" type="button" class="link small picker-connect" @click="open.agents()">Connect another agent</button>
  </div>
</template>
