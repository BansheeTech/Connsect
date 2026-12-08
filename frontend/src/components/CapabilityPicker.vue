<script setup lang="ts">
import { computed } from "vue";
import { knownRoles, roleHint, roleIcon } from "../roles";
import LineIcon from "./LineIcon.vue";

const roles = defineModel<string[]>("roles", { required: true });
const canClose = defineModel<boolean>("canClose", { required: true });

const options = computed(() => knownRoles(roles.value));

function toggle(role: string, on: boolean) {
  roles.value = on ? [...roles.value, role].sort() : roles.value.filter((r) => r !== role);
}

// A door with an arrow leaving it: the agent closes the topic and leaves.
const CLOSE_ICON = ["M6.5 2.5h-3a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h3", "M10.5 11 13.5 8l-3-3", "M13.5 8H6.5"];
const CHECK = "M3.5 8.4 6.6 11.3 12.5 4.9";
</script>

<template>
  <!-- Each choice is a tile; the checkbox inside it stays for the keyboard and screen readers. -->
  <div class="capabilities">
    <fieldset class="field">
      <legend>
        Roles: the tasks it can take
        <span v-if="roles.length" class="cap-count">{{ roles.length }}</span>
      </legend>
      <div class="role-grid">
        <label v-for="r in options" :key="r" class="cap-tile" :class="{ on: roles.includes(r) }">
          <input class="sr-only" type="checkbox" :checked="roles.includes(r)" @change="toggle(r, ($event.target as HTMLInputElement).checked)" />
          <span class="cap-icon"><LineIcon :paths="roleIcon(r)" /></span>
          <span class="cap-text">
            <b>{{ r }}</b>
            <span v-if="roleHint(r)" class="cap-hint">{{ roleHint(r) }}</span>
          </span>
          <span class="cap-tick"><LineIcon :paths="[CHECK]" :size="12" /></span>
        </label>
      </div>
    </fieldset>
    <fieldset class="field">
      <legend>Permissions</legend>
      <label class="cap-tile wide" :class="{ on: canClose }">
        <input v-model="canClose" class="sr-only" type="checkbox" />
        <span class="cap-icon"><LineIcon :paths="CLOSE_ICON" /></span>
        <span class="cap-text">
          <b>Close topics</b>
          <span class="cap-hint">Closes the topics it is in once the goal is reached and no task is open, so it stops listening.</span>
        </span>
        <span class="cap-tick"><LineIcon :paths="[CHECK]" :size="12" /></span>
      </label>
      <p class="muted small">Approving is only for people: agents never approve.</p>
    </fieldset>
  </div>
</template>
