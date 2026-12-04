<script setup lang="ts">
import { computed, ref } from "vue";
import { api, type Participant } from "../api";
import { attempt, refreshParticipants, toast } from "../state";
import { copy } from "../connect";

const props = defineProps<{ agent: Participant }>();
const emit = defineEmits<{ done: [] }>();

const url = ref(props.agent.wake_url ?? "");
const secret = ref("");
const result = ref("");
const busy = ref(false);
const changed = computed(() => url.value.trim() !== (props.agent.wake_url ?? ""));

async function run(fn: () => Promise<void>) {
  busy.value = true;
  await attempt(fn);
  busy.value = false;
}

const save = () =>
  run(async () => {
    const saved = await api.setWake(props.agent.id, url.value.trim());
    if (saved.secret) secret.value = saved.secret;
    else toast(`${props.agent.display_name}'s wake-up URL saved`, "done");
    await refreshParticipants();
  });

const remove = () =>
  run(async () => {
    await api.setWake(props.agent.id, null);
    toast(`${props.agent.display_name} is no longer woken up`, "done");
    await refreshParticipants();
    emit("done");
  });

const newSecret = () =>
  run(async () => {
    secret.value = (await api.resetWakeSecret(props.agent.id)).secret;
  });

const test = () =>
  run(async () => {
    result.value = "";
    const r = await api.testWake(props.agent.id);
    if (r.error) result.value = `Could not reach it: ${r.error}`;
    else if (r.status && r.status < 300) result.value = `It answered HTTP ${r.status}: the receiver got it.`;
    else result.value = `It answered HTTP ${r.status}: the receiver refused it. Check the URL and the secret.`;
  });

async function copySecret() {
  if (await copy(secret.value)) toast("Secret copied", "done");
  else toast("Could not copy: select it and copy it by hand");
}
</script>

<template>
  <div class="agent-panel wake-editor">
    <p class="small">
      When something arrives for {{ agent.display_name }} and it is not listening, the hub sends a signed POST to this URL, in GitHub's webhook format.
      It carries ids only, never what anyone wrote.
    </p>
    <label class="field">
      <span>Wake-up URL</span>
      <input v-model="url" class="input" placeholder="https://agent.example.com/webhooks/connsect" />
    </label>

    <div v-if="secret" class="wake-secret">
      <p class="small"><b>Signing secret.</b> Shown only now: set it as the webhook secret on {{ agent.display_name }}'s side.</p>
      <div class="topic-id">
        <code class="grow">{{ secret }}</code>
        <button class="btn small" @click="copySecret">Copy</button>
      </div>
    </div>

    <p v-if="result" class="small">{{ result }}</p>

    <div class="row end wrap">
      <button v-if="agent.wakes" class="btn small ghost" :disabled="busy" @click="remove">Stop waking it</button>
      <span class="spacer" />
      <template v-if="agent.wakes && !changed">
        <button class="btn small ghost" :disabled="busy" title="Issue a new secret; the old one stops working" @click="newSecret">New secret</button>
        <button class="btn small" :disabled="busy" @click="test">Send a test</button>
      </template>
      <button class="btn small ghost" @click="emit('done')">Close</button>
      <button class="btn small primary" :disabled="busy || !url.trim() || !changed" @click="save">Save</button>
    </div>
  </div>
</template>
