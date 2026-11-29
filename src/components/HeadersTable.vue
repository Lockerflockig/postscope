<script setup lang="ts">
import { reactive } from "vue";
import { state } from "../state";

defineProps<{ title: string; headers: [string, string][] }>();
const revealed = reactive(new Set<number>());

function masked(name: string, i: number) {
  const ui = state.settings?.ui;
  if (!ui?.mask_headers || revealed.has(i)) return false;
  return ui.mask_list.map((x) => x.toLowerCase()).includes(name.toLowerCase());
}
</script>

<template>
  <div class="headers">
    <div class="sub-head">{{ title }} <span class="dim">({{ headers.length }})</span></div>
    <table>
      <tr v-for="([k, v], i) in headers" :key="i">
        <td class="hk">{{ k }}</td>
        <td v-if="masked(k, i)" class="hv masked" title="Klicken zum Anzeigen" @click="revealed.add(i)">•••••• (maskiert)</td>
        <td v-else class="hv">{{ v }}</td>
      </tr>
    </table>
  </div>
</template>
