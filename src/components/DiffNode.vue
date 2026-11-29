<script setup lang="ts">
import { t } from "../i18n";
import { computed, ref } from "vue";
import type { DiffNode } from "../util/diff";
import { detectTimestamp } from "../util/detect";
import { fmtDuration } from "../util/format";
import JsonNode from "./JsonNode.vue";
import ValueView from "./ValueView.vue";

const props = defineProps<{ k?: string; node: DiffNode; depth: number; onlyChanges: boolean }>();

const container = computed(() => props.node.kind === "object" || props.node.kind === "array");
const children = computed(() => {
  const n = props.node;
  if (n.kind !== "object" && n.kind !== "array") return [];
  return props.onlyChanges ? n.children.filter(([, c]) => c.kind !== "same" && !("changes" in c && c.changes === 0)) : n.children;
});
const changes = computed(() => ("changes" in props.node ? props.node.changes : 0));
const open = ref(props.depth < 2 || changes.value > 0);

const isComplex = (v: unknown) => typeof v === "object" && v !== null;

// For changed timestamps show how far they moved
const tsDelta = computed(() => {
  const n = props.node;
  if (n.kind !== "changed") return null;
  const a = detectTimestamp(n.from);
  const b = detectTimestamp(n.to);
  return a && b ? b.ms - a.ms : null;
});
const numDelta = computed(() => {
  const n = props.node;
  if (n.kind !== "changed" || tsDelta.value !== null) return null;
  return typeof n.from === "number" && typeof n.to === "number" ? n.to - n.from : null;
});
</script>

<template>
  <div class="jnode">
    <template v-if="container">
      <div class="jline clickable" :class="{ 'has-changes': changes > 0 }" @click="open = !open">
        <span class="caret">{{ open ? "▾" : "▸" }}</span>
        <span v-if="k !== undefined" class="key">{{ k }}</span><span v-if="k !== undefined" class="colon">:</span>
        <span class="brace">{{ node.kind === "array" ? "[ ]" : "{ }" }}</span>
        <span v-if="changes" class="badge chg">{{ changes === 1 ? t("1 change") : t("{n} changes", { n: changes }) }}</span>
      </div>
      <div v-if="open" class="jchildren">
        <DiffNode v-for="[ck, cn] in children" :key="ck" :k="ck" :node="cn" :depth="depth + 1" :only-changes="onlyChanges" />
      </div>
    </template>

    <div v-else-if="node.kind === 'same'" class="jline same">
      <span class="caret"></span><span class="key">{{ k }}</span><span class="colon">:</span>
      <span v-if="isComplex(node.value)" class="dim">{{ JSON.stringify(node.value).slice(0, 80) }}</span>
      <ValueView v-else :v="node.value" />
    </div>

    <div v-else-if="node.kind === 'added' || node.kind === 'removed'" class="dline" :class="node.kind">
      <div class="jline">
        <span class="caret">{{ node.kind === "added" ? "+" : "−" }}</span>
        <span class="key">{{ k }}</span><span class="colon">:</span>
        <ValueView v-if="!isComplex(node.value)" :v="node.value" />
      </div>
      <div v-if="isComplex(node.value)" class="jchildren">
        <JsonNode :v="node.value" :depth="0" :expand-depth="2" />
      </div>
    </div>

    <div v-else-if="node.kind === 'changed'" class="dline changed">
      <div class="jline">
        <span class="caret">~</span><span class="key">{{ k }}</span><span class="colon">:</span>
        <span class="from"><ValueView v-if="!isComplex(node.from)" :v="node.from" /><span v-else>{{ JSON.stringify(node.from).slice(0, 120) }}</span></span>
        <span class="arrow">→</span>
        <span class="to"><ValueView v-if="!isComplex(node.to)" :v="node.to" /><span v-else>{{ JSON.stringify(node.to).slice(0, 120) }}</span></span>
        <span v-if="tsDelta !== null" class="badge ts">Δ {{ tsDelta >= 0 ? "+" : "" }}{{ fmtDuration(tsDelta) }}</span>
        <span v-if="numDelta !== null" class="badge">Δ {{ numDelta >= 0 ? "+" : "" }}{{ numDelta }}</span>
      </div>
    </div>
  </div>
</template>
