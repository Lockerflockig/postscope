<script setup lang="ts">
import { t } from "../i18n";
import { computed, ref } from "vue";
import { copyText, jsonPath, openMenu, valueText, type MenuItem } from "../util/menu";
import ValueView from "./ValueView.vue";

const props = withDefaults(
  defineProps<{ k?: string; v: unknown; depth: number; expandDepth: number; isIndex?: boolean; path?: (string | number)[] }>(),
  { path: () => [] },
);

const isContainer = computed(() => typeof props.v === "object" && props.v !== null);
const isArray = computed(() => Array.isArray(props.v));
const entries = computed<[string, unknown][]>(() =>
  isContainer.value ? Object.entries(props.v as object) : [],
);
const open = ref(props.depth < props.expandDepth);
const childPath = (ck: string) => [...props.path, isArray.value ? Number(ck) : ck];

function onMenu(e: MouseEvent) {
  const text = valueText(props.v);
  const items: MenuItem[] = [
    { label: t("Copy value"), hint: text.length > 30 ? text.slice(0, 30) + "…" : text, action: () => copyText(text) },
  ];
  if (isContainer.value) items.push({ label: t("Copy as compact JSON"), action: () => copyText(JSON.stringify(props.v)) });
  if (props.k !== undefined && !props.isIndex) items.push({ label: t("Copy key"), hint: props.k, action: () => copyText(props.k!) });
  const p = jsonPath(props.path);
  items.push({ label: t("Copy JSON path"), hint: p, action: () => copyText(p) });
  openMenu(e, items);
}
</script>

<template>
  <div class="jnode">
    <div class="jline" :class="{ clickable: isContainer }" @click="isContainer && (open = !open)" @contextmenu="onMenu">
      <span v-if="isContainer" class="caret">{{ open ? "▾" : "▸" }}</span>
      <span v-else class="caret"></span>
      <span v-if="k !== undefined" class="key" :class="{ idx: isIndex }">{{ k }}</span>
      <span v-if="k !== undefined" class="colon">:</span>
      <template v-if="isContainer">
        <span class="brace">{{ isArray ? "[" : "{" }}</span>
        <span v-if="!open" class="dim"> {{ isArray ? t("{n} entries", { n: entries.length }) : t("{n} fields", { n: entries.length }) }} </span>
        <span v-if="!open" class="brace">{{ isArray ? "]" : "}" }}</span>
      </template>
      <ValueView v-else :v="v" />
    </div>
    <div v-if="isContainer && open" class="jchildren">
      <JsonNode v-for="[ck, cv] in entries" :key="ck" :k="ck" :v="cv" :depth="depth + 1"
        :expand-depth="expandDepth" :is-index="isArray" :path="childPath(ck)" />
      <div class="jline"><span class="caret"></span><span class="brace">{{ isArray ? "]" : "}" }}</span></div>
    </div>
  </div>
</template>
