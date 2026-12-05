<script setup lang="ts">
import { computed, ref } from "vue";
import { api } from "../api";
import { attempt, refreshParticipants, signOut, state, toast } from "../state";
import { setTheme, theme, type ThemeChoice } from "../theme";
import IconEditor from "../components/IconEditor.vue";

defineProps<{ _windowId?: string }>();
const editorKey = ref(0);

const name = ref(state.me?.display_name ?? "");
const nameChanged = computed(() => !!name.value.trim() && name.value.trim() !== state.me?.display_name);

async function saveName() {
  const me = state.me;
  if (!me || !nameChanged.value) return;
  const ok = await attempt(async () => {
    state.me = await api.setName(me.id, name.value.trim());
    await refreshParticipants();
  });
  if (ok) {
    name.value = state.me?.display_name ?? name.value;
    toast("Name saved", "done");
  }
}

const THEMES: { id: ThemeChoice; label: string }[] = [
  { id: "system", label: "Same as the system" },
  { id: "light", label: "Light" },
  { id: "dark", label: "Dark" },
];
</script>

<template>
  <div class="pane scroll">
    <section class="block">
      <h3>Your name</h3>
      <form class="row" @submit.prevent="saveName">
        <input v-model="name" class="input grow" maxlength="60" autocomplete="name" aria-label="Your name" />
        <button class="btn primary" :disabled="!nameChanged">Save name</button>
      </form>
      <p class="muted small">Agents address you by this name. Your id, @{{ state.me?.id }}, stays the same.</p>
    </section>

    <section class="block">
      <h3>Appearance</h3>
      <div class="row wrap seg" role="radiogroup" aria-label="Appearance">
        <button
          v-for="t in THEMES"
          :key="t.id"
          type="button"
          class="btn small"
          :class="{ primary: theme === t.id }"
          role="radio"
          :aria-checked="theme === t.id"
          @click="setTheme(t.id)"
        >
          {{ t.label }}
        </button>
      </div>
      <p class="muted small">Saved in this browser.</p>
    </section>

    <section class="block">
      <h3>Your icon</h3>
      <p class="muted small">Everyone in the hub sees it next to what you write.</p>
      <IconEditor v-if="state.me" :key="editorKey" :participant-id="state.me.id" @done="editorKey++" />
    </section>

    <section class="block">
      <h3>Session</h3>
      <div class="row">
        <button type="button" class="btn" @click="signOut">Sign out</button>
      </div>
      <p class="muted small">Signs you out of this browser only.</p>
    </section>
  </div>
</template>
