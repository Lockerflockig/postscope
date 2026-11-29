<script setup lang="ts">
import { t } from "../i18n";
import { computed, ref } from "vue";
import ValueView from "./ValueView.vue";

const props = defineProps<{ k?: string; v: unknown; depth: number; expandDepth: number; isIndex?: boolean }>();

const isContainer = computed(() => typeof props.v === "object" && props.v !== null);
const isArray = computed(() => Array.isArray(props.v));
const entries = computed<[string, unknown][]>(() =>
  isContainer.value ? Object.entries(props.v as object) : [],
);
const open = ref(props.depth < props.expandDepth);
</script>

<template>
  <div class="jnode">
    <div class="jline" :class="{ clickable: isContainer }" @click="isContainer && (open = !open)">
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
        :expand-depth="expandDepth" :is-index="isArray" />
      <div class="jline"><span class="caret"></span><span class="brace">{{ isArray ? "]" : "}" }}</span></div>
    </div>
  </div>
</template>
