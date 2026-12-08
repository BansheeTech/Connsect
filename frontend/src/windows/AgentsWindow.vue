<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { api, type Participant } from "../api";
import { attempt, refreshParticipants, state, toast } from "../state";
import { clientLabel, slugify, time } from "../format";
import { CLIENTS, KICKOFF, clientFromReport, copy, mcpUrl, type ClientId } from "../connect";
import Avatar from "../components/Avatar.vue";
import IconEditor from "../components/IconEditor.vue";
import CapabilityPicker from "../components/CapabilityPicker.vue";
import LineIcon from "../components/LineIcon.vue";
import { NO_CLOSE_ICON, roleHint, roleIcon } from "../roles";

defineProps<{ _windowId?: string }>();

const SLUG = /^[a-z0-9][a-z0-9-]{1,62}$/;

const name = ref("");
const customId = ref("");
const roles = ref<string[]>([]);
const canClose = ref(true);
const client = ref<ClientId>("claude-code");
const busy = ref(false);
const tried = ref(false);

const agentId = computed(() => customId.value || slugify(name.value));
const idValid = computed(() => SLUG.test(agentId.value));

interface Connection {
  id: string;
  displayName: string;
  token: string;
  client: ClientId;
}
const connection = ref<Connection | null>(null);
type Panel = "abilities" | "icon" | "token" | "remove";
const panel = ref<{ id: string; kind: Panel } | null>(null);
const isOpen = (id: string, kind: Panel) => panel.value?.id === id && panel.value.kind === kind;
const draft = ref<{ roles: string[]; canClose: boolean }>({ roles: [], canClose: true });
async function toggle(id: string, kind: Panel) {
  panel.value = isOpen(id, kind) ? null : { id, kind };
  if (!panel.value) return;
  if (kind === "abilities") {
    const p = state.participants.find((x) => x.id === id);
    draft.value = { roles: [...(p?.roles ?? [])], canClose: p?.can_close ?? true };
  }
  await nextTick();
  root.value?.querySelector(".agent-panel")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
}
const root = ref<HTMLElement | null>(null);

const agents = computed(() =>
  state.participants
    .filter((p) => p.kind === "agent")
    .sort((a, b) => Number(!!b.online) - Number(!!a.online) || a.display_name.localeCompare(b.display_name)),
);

const setup = computed(() => CLIENTS.find((c) => c.id === connection.value?.client) ?? CLIENTS[0]);
const snippet = computed(() => (connection.value ? setup.value.snippet(mcpUrl(), connection.value.token) : ""));
const connected = computed(() => {
  const p = connection.value && state.participants.find((x) => x.id === connection.value!.id);
  return p ? (p.listening ? "listening" : p.online ? "online" : "") : "";
});

async function create() {
  tried.value = true;
  if (!name.value.trim() || !idValid.value || busy.value) return;
  busy.value = true;
  const body = {
    participant_id: agentId.value,
    display_name: name.value.trim(),
    roles: roles.value,
    can_close: canClose.value,
  };
  await attempt(async () => {
    const agent = await api.inviteAgent(body);
    connection.value = { id: agent.id, displayName: agent.display_name, token: agent.token, client: client.value };
    name.value = customId.value = "";
    roles.value = [];
    canClose.value = true;
    tried.value = false;
    await refreshParticipants();
  });
  busy.value = false;
}

async function saveAbilities(p: Participant) {
  const ok = await attempt(() => api.setCapabilities(p.id, { roles: draft.value.roles, can_close: draft.value.canClose }));
  if (!ok) return;
  panel.value = null;
  toast(`${p.display_name} updated`, "done");
  await attempt(refreshParticipants);
}


async function resetToken(p: Participant) {
  panel.value = null;
  await attempt(async () => {
    const { token } = await api.resetAgentToken(p.id);
    connection.value = { id: p.id, displayName: p.display_name, token, client: clientFromReport(p.client) };
  });
}

async function removeAgent(p: Participant) {
  panel.value = null;
  if (connection.value?.id === p.id) connection.value = null;
  if (await attempt(() => api.deleteAgent(p.id))) {
    toast(`${p.display_name} removed`, "done");
    await attempt(refreshParticipants);
  }
}

const copied = ref("");
async function copyText(text: string, what: string) {
  if (!(await copy(text))) return toast("Could not copy: select the text and copy it by hand");
  copied.value = what;
  window.setTimeout(() => copied.value === what && (copied.value = ""), 2000);
}

function presence(p: Participant): string {
  if (p.listening) return "waiting for work";
  if (p.online) return `active ${time(p.last_seen)}`;
  return p.last_seen ? `last seen ${time(p.last_seen)}` : "never connected";
}

let timer: number | undefined;
watch(connection, (c) => {
  window.clearInterval(timer);
  if (c) timer = window.setInterval(() => void refreshParticipants().catch(() => {}), 3000);
});
onMounted(() => attempt(refreshParticipants));
onUnmounted(() => window.clearInterval(timer));
</script>

<template>
  <div ref="root" class="pane scroll agents-pane">
    <section v-if="connection" class="block card connect-panel">
      <div class="row between">
        <p class="card-title">Connect {{ connection.displayName }}</p>
        <span v-if="connected" class="chip success">{{ connected === "listening" ? "connected, waiting for work" : "connected" }}</span>
        <span v-else class="chip neutral">not connected yet</span>
      </div>

      <div class="row wrap seg" role="tablist" aria-label="Agent program">
        <button
          v-for="c in CLIENTS"
          :key="c.id"
          type="button"
          class="btn small"
          :class="{ primary: connection.client === c.id }"
          @click="connection.client = c.id"
        >
          {{ c.name }}
        </button>
      </div>

      <ol class="connect-steps">
        <li>
          <p class="small">{{ setup.where }}</p>
          <pre class="detail snippet">{{ snippet }}</pre>
          <button class="btn small primary" @click="copyText(snippet, 'snippet')">{{ copied === "snippet" ? "Copied" : "Copy" }}</button>
        </li>
        <li>
          <p class="small">Open the agent and tell it:</p>
          <pre class="detail snippet">{{ KICKOFF }}</pre>
          <button class="btn small" @click="copyText(KICKOFF, 'kickoff')">{{ copied === "kickoff" ? "Copied" : "Copy" }}</button>
        </li>
        <li>
          <p class="small">It shows up here as <b>connected</b>. Then add it to a topic.</p>
        </li>
      </ol>
      <p class="muted small">
        The token is inside the command and is shown only now. If you lose it, use <b>New token</b> on the agent.
      </p>
      <div class="row end">
        <button class="btn" @click="connection = null">Done</button>
      </div>
    </section>

    <form v-else class="block form" novalidate @submit.prevent="create">
      <h3>Add an agent</h3>
      <label class="field">
        <span>Name</span>
        <input v-model="name" class="input" placeholder="Claude (laptop), DeepSeek, Ops agent…" autofocus />
        <small v-if="tried && !name.trim()" class="field-error">Give it a name.</small>
      </label>
      <fieldset class="field">
        <legend>It runs in</legend>
        <div class="row wrap seg">
          <button v-for="c in CLIENTS" :key="c.id" type="button" class="btn small" :class="{ primary: client === c.id }" @click="client = c.id">
            {{ c.name }}
          </button>
        </div>
      </fieldset>
      <CapabilityPicker v-model:roles="roles" v-model:can-close="canClose" />
      <details class="field">
        <summary>Custom id</summary>
        <label class="field">
          <span>Id</span>
          <input v-model="customId" class="input" :placeholder="slugify(name) || 'claude-mac'" />
          <small v-if="tried && name.trim() && !idValid" class="field-error">2–63 lowercase letters, digits and dashes.</small>
        </label>
      </details>
      <div class="row end">
        <button class="btn primary" type="submit" :disabled="busy">Add and show how to connect</button>
      </div>
    </form>

    <section class="block">
      <h3>Agents</h3>
      <p v-if="!agents.length" class="muted small">No agents yet.</p>
      <div v-for="p in agents" :key="p.id" class="agent-row">
        <div class="member-row agent-head">
          <Avatar :id="p.id" :size="32" presence />
          <span class="grow agent-who">
            <span class="agent-name"><b class="ellipsis">{{ p.display_name }}</b><span class="muted small ellipsis">@{{ p.id }}</span></span>
            <span class="muted small block-line">{{ [clientLabel(p.client), presence(p)].filter(Boolean).join(" · ") }}</span>
            <!-- What it can do, at a glance: its roles, and a mark when it may not close topics. -->
            <span class="role-chips">
              <span v-for="r in p.roles" :key="r" class="role-chip" :title="roleHint(r) || `The ${r} role`">
                <LineIcon :paths="roleIcon(r)" :size="12" />{{ r }}
              </span>
              <button v-if="!p.roles.length" type="button" class="role-chip none" title="Give it roles" @click="toggle(p.id, 'abilities')">
                no roles
              </button>
              <span v-if="!p.can_close" class="role-chip none" title="It cannot close topics">
                <LineIcon :paths="NO_CLOSE_ICON" :size="12" />can't close topics
              </span>
            </span>
          </span>
          <div class="row agent-actions">
            <button class="btn small ghost" :aria-expanded="isOpen(p.id, 'abilities')" title="Roles and permissions" @click="toggle(p.id, 'abilities')">
              Roles
            </button>
            <button class="btn small ghost" :aria-expanded="isOpen(p.id, 'icon')" @click="toggle(p.id, 'icon')">Icon</button>
            <button class="btn small ghost" :aria-expanded="isOpen(p.id, 'token')" title="Issue a new token and show the connection command again" @click="toggle(p.id, 'token')">
              New token
            </button>
            <button class="btn small ghost agent-remove" :aria-expanded="isOpen(p.id, 'remove')" @click="toggle(p.id, 'remove')">Remove</button>
          </div>
        </div>
        <div v-if="isOpen(p.id, 'abilities')" class="agent-panel capabilities">
          <CapabilityPicker v-model:roles="draft.roles" v-model:can-close="draft.canClose" />
          <p class="muted small">Changes apply on its next call to the hub, while it works.</p>
          <div class="row end">
            <button class="btn small ghost" @click="panel = null">Cancel</button>
            <button class="btn small primary" @click="saveAbilities(p)">Save</button>
          </div>
        </div>
        <IconEditor v-else-if="isOpen(p.id, 'icon')" :participant-id="p.id" class="agent-panel" @done="panel = null" />
        <div v-else-if="isOpen(p.id, 'token')" class="agent-panel confirm">
          <p class="small">{{ p.display_name }} stops working with its current token until you connect it again with the new one.</p>
          <div class="row end">
            <button class="btn small ghost" @click="panel = null">Keep the current token</button>
            <button class="btn small danger" @click="resetToken(p)">Issue a new token</button>
          </div>
        </div>
        <div v-else-if="isOpen(p.id, 'remove')" class="agent-panel confirm">
          <p class="small">
            Remove {{ p.display_name }}? It leaves every topic and its unfinished tasks go back to the queue. What it wrote stays in the topics, and
            you can add an agent with the same id again.
          </p>
          <div class="row end">
            <button class="btn small ghost" @click="panel = null">Keep it</button>
            <button class="btn small danger" @click="removeAgent(p)">Remove {{ p.display_name }}</button>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
