<script setup lang="ts">
import { ref } from "vue";
import { state } from "../state";
import { setTheme, theme, type ThemeChoice } from "../theme";
import IconEditor from "../components/IconEditor.vue";

defineProps<{ _windowId?: string }>();
const editorKey = ref(0);

const THEMES: { id: ThemeChoice; label: string }[] = [
  { id: "system", label: "Same as the system" },
  { id: "light", label: "Light" },
  { id: "dark", label: "Dark" },
];
</script>

<template>
  <div class="pane scroll">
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
  </div>
</template>
