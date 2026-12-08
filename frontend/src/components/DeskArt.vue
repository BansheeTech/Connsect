<script setup lang="ts">
import BrandMark from "./BrandMark.vue";
import bansheeLogo from "../assets/banshee-logo.png";

// What the desk shows behind the windows: the Connsect mark in the middle, faint, and the maker's
// logo in the lower right corner, above the dock.
</script>

<template>
  <div class="desk-art">
    <div class="desk-mark" aria-hidden="true">
      <BrandMark :size="148" />
      <span class="desk-name">Connsect</span>
    </div>
    <a class="desk-maker" href="https://www.banshee.pro" target="_blank" rel="noopener" title="Made by Banshee Technologies">
      <img :src="bansheeLogo" alt="Banshee Technologies" width="118" />
    </a>
  </div>
</template>
