<script setup lang="ts">
import { t } from "../i18n";
import { reactive } from "vue";
import { state } from "../state";
import { copyText, openMenu } from "../util/menu";

function onMenu(e: MouseEvent, k: string, v: string) {
  openMenu(e, [
    { label: t("Copy value"), action: () => copyText(v) },
    { label: t("Copy name"), action: () => copyText(k) },
    { label: t("Copy as “name: value”"), action: () => copyText(`${k}: ${v}`) },
  ]);
}

const props = defineProps<{ title: string; headers: [string, string][] }>();
function copyAll() {
  copyText(props.headers.map(([k, v]) => `${k}: ${v}`).join("\n"));
}
const revealed = reactive(new Set<number>());

function masked(name: string, i: number) {
  const ui = state.settings?.ui;
  if (!ui?.mask_headers || revealed.has(i)) return false;
  return ui.mask_list.map((x) => x.toLowerCase()).includes(name.toLowerCase());
}
</script>

<template>
  <div class="headers">
    <div class="sub-head">{{ title }} <span class="dim">({{ headers.length }})</span>
      <a v-if="headers.length" class="link dim small-link" @click="copyAll">{{ t("Copy all") }}</a></div>
    <table>
      <tr v-for="([k, v], i) in headers" :key="i" @contextmenu="onMenu($event, k, v)">
        <td class="hk">{{ k }}</td>
        <td v-if="masked(k, i)" class="hv masked" :title="t('Click to show')" @click="revealed.add(i)">•••••• ({{ t("masked") }})</td>
        <td v-else class="hv">{{ v }}</td>
      </tr>
    </table>
  </div>
</template>
