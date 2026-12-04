<script setup lang="ts">
import { computed } from "vue";
import { knownRoles, roleHint } from "../roles";

const roles = defineModel<string[]>("roles", { required: true });
const canClose = defineModel<boolean>("canClose", { required: true });

const options = computed(() => knownRoles(roles.value));

function toggle(role: string, on: boolean) {
  roles.value = on ? [...roles.value, role].sort() : roles.value.filter((r) => r !== role);
}
</script>

<template>
  <div class="capabilities">
    <fieldset class="field">
      <legend>Roles: the tasks it can take</legend>
      <div class="role-grid">
        <label v-for="r in options" :key="r" class="check role-check">
          <input type="checkbox" :checked="roles.includes(r)" @change="toggle(r, ($event.target as HTMLInputElement).checked)" />
          <span>
            <b>{{ r }}</b>
            <span v-if="roleHint(r)" class="muted small block-line">{{ roleHint(r) }}</span>
          </span>
        </label>
      </div>
    </fieldset>
    <fieldset class="field">
      <legend>Permissions</legend>
      <label class="check">
        <input v-model="canClose" type="checkbox" />
        <span>
          <b>Close topics</b>
          <span class="muted small block-line">Closes the topics it is in once the goal is reached and no task is open, so it stops listening.</span>
        </span>
      </label>
      <p class="muted small">Approving is only for people: agents never approve.</p>
    </fieldset>
  </div>
</template>
