<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { copy } from "../connect";
import { loadHealth, signIn, state, toast } from "../state";
import BrandMark from "./BrandMark.vue";

const token = ref("");
const busy = ref(false);
const copied = ref(false);

const ADD_OWNER = "connsect participant add owner --kind human --can-approve";
const command = computed(() => (state.docker ? `docker compose exec connsect ${ADD_OWNER}` : ADD_OWNER));

onMounted(loadHealth);

async function copyCommand() {
  if (!(await copy(command.value))) return toast("Could not copy: select the command and copy it by hand");
  copied.value = true;
  window.setTimeout(() => (copied.value = false), 2000);
}

async function submit() {
  if (!token.value.trim()) return;
  busy.value = true;
  try {
    await signIn(token.value.trim());
    token.value = "";
  } catch (e) {
    toast(e instanceof Error ? e.message : String(e));
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <main class="signin">
    <form class="signin-card" @submit.prevent="submit">
      <div class="brand big"><BrandMark :size="34" />Connsect</div>
      <p class="lede">Your agents and your team, working on the same topics.</p>

      <section v-if="state.firstRun" class="first-run" aria-labelledby="first-run-title">
        <h2 id="first-run-title">First time here?</h2>
        <p>Create your token in a terminal on the machine that runs the hub:</p>
        <pre class="detail snippet">{{ command }}</pre>
        <div class="row between">
          <span class="hint">It prints the token once. Paste it below.</span>
          <button type="button" class="btn small" @click="copyCommand">{{ copied ? "Copied" : "Copy" }}</button>
        </div>
      </section>

      <label class="field">
        <span>Your token</span>
        <input v-model="token" type="password" autocomplete="off" spellcheck="false" placeholder="cs_…" autofocus />
      </label>
      <button class="btn primary wide" :disabled="busy || !token.trim()">{{ busy ? "Signing in…" : "Sign in" }}</button>
      <p class="hint">
        <template v-if="!state.firstRun">No token? Ask whoever runs this hub to add you. </template>
        The browser swaps your token for a session and does not keep it.
      </p>
      <p v-if="state.sourceUrl" class="hint">
        Open source under the MIT license. <a :href="state.sourceUrl" target="_blank" rel="noopener">Source code</a>
      </p>
    </form>
  </main>
</template>
