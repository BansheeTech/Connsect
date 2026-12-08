<script setup lang="ts">
import { computed, ref } from "vue";
import { api } from "../api";
import { attempt, refreshParticipants, signOut, state, toast } from "../state";
import { setTheme, setWindowStyle, theme, typingEffect, windowStyle, type ThemeChoice, type WindowStyle } from "../theme";
import IconEditor from "../components/IconEditor.vue";
import { playSound, SOUND_KINDS, soundPrefs } from "../sounds";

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

const WINDOW_STYLES: { id: WindowStyle; label: string }[] = [
  { id: "redmond", label: "Buttons on the right" },
  { id: "cupertino", label: "Traffic lights on the left" },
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
      <p class="muted small">Window buttons</p>
      <div class="row wrap seg" role="radiogroup" aria-label="Window buttons">
        <button
          v-for="s in WINDOW_STYLES"
          :key="s.id"
          type="button"
          class="btn small"
          :class="{ primary: windowStyle === s.id }"
          role="radio"
          :aria-checked="windowStyle === s.id"
          @click="setWindowStyle(s.id)"
        >
          {{ s.label }}
        </button>
      </div>
      <p class="muted small">Saved in this browser.</p>
    </section>

    <section class="block">
      <h3>Chat</h3>
      <label class="check">
        <input v-model="typingEffect" type="checkbox" />
        <span>
          <span class="block-line">Show new messages as they are typed</span>
          <span class="muted small block-line">A typing dot first, then the text word by word. Off when your system asks for less motion.</span>
        </span>
      </label>
      <p class="muted small">Saved in this browser.</p>
    </section>

    <section class="block">
      <h3>Sounds</h3>
      <label class="check">
        <input v-model="soundPrefs.on" type="checkbox" />
        <span>Play a short sound when something happens in your topics</span>
      </label>
      <div class="sound-list" :class="{ off: !soundPrefs.on }">
        <div v-for="k in SOUND_KINDS" :key="k.id" class="sound-row">
          <label class="check grow">
            <input v-model="soundPrefs.kinds[k.id]" type="checkbox" :disabled="!soundPrefs.on" />
            <span>
              <span class="block-line">{{ k.label }}</span>
              <span class="muted small block-line">{{ k.hint }}</span>
            </span>
          </label>
          <button type="button" class="btn small ghost" :title="`Play the ${k.label.toLowerCase()} sound`" @click="playSound(k.id)">Play</button>
        </div>
        <label class="sound-volume small">
          <span class="muted">Volume</span>
          <input v-model.number="soundPrefs.volume" type="range" min="0" max="1" step="0.05" :disabled="!soundPrefs.on" @change="playSound('answer')" />
        </label>
      </div>
      <p class="muted small">Saved in this browser. With several tabs open, only one of them plays.</p>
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
