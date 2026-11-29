<script setup lang="ts">
import { computed, ref } from "vue";
import { apiBase } from "../api";
import { state } from "../state";
import type { BodyView } from "../types";
import { fmtBytes } from "../util/format";
import JsonNode from "./JsonNode.vue";

const props = defineProps<{ body: BodyView; flowId: number; part: "request" | "response" }>();
const raw = ref(false);
const treeKey = ref(0);
const expandDepth = ref(state.settings?.ui.tree_expand_depth ?? 3);

const structured = computed(() => ["json", "form", "multipart"].includes(props.body.kind));
const pretty = computed(() =>
  props.body.kind === "json" ? JSON.stringify(props.body.data, null, 2) : props.body.text ?? "",
);
const hex = computed(() => {
  if (props.body.kind !== "binary" || !props.body.base64) return "";
  const bin = atob(props.body.base64.slice(0, 1368)); // ~1 KB
  const lines: string[] = [];
  for (let i = 0; i < bin.length; i += 16) {
    const chunk = bin.slice(i, i + 16);
    const h = [...chunk].map((c) => c.charCodeAt(0).toString(16).padStart(2, "0")).join(" ");
    const a = [...chunk].map((c) => (c.charCodeAt(0) >= 32 && c.charCodeAt(0) < 127 ? c : ".")).join("");
    lines.push(`${i.toString(16).padStart(6, "0")}  ${h.padEnd(48)}  ${a}`);
  }
  return lines.join("\n");
});
const rawUrl = computed(() => `${apiBase()}/api/flows/${props.flowId}/raw/${props.part}`);

function expandAll(depth: number) {
  expandDepth.value = depth;
  treeKey.value++;
}

async function copy() {
  await navigator.clipboard.writeText(pretty.value);
}
</script>

<template>
  <div class="body">
    <div class="body-bar">
      <span class="dim">{{ body.ctype || "–" }} · {{ fmtBytes(body.size ?? 0) }}</span>
      <span v-if="body.truncated" class="badge warn">gekürzt gespeichert</span>
      <span class="spacer" />
      <template v-if="structured">
        <button class="small" @click="expandAll(99)">Alle auf</button>
        <button class="small" @click="expandAll(1)">Alle zu</button>
        <button class="small" :class="{ on: raw }" @click="raw = !raw">Raw</button>
      </template>
      <button v-if="body.text !== undefined" class="small" @click="copy">Kopieren</button>
      <a v-if="body.size" class="small btnlink" :href="rawUrl" target="_blank">Download</a>
    </div>

    <div v-if="body.kind === 'pending'" class="empty">Warte auf Antwort …</div>
    <div v-else-if="body.kind === 'empty'" class="empty">Kein Body</div>
    <div v-else-if="body.kind === 'not_stored'" class="empty">Nicht gespeichert (Einstellungen → Responses speichern)</div>
    <template v-else-if="structured">
      <pre v-if="raw" class="code">{{ body.kind === "json" ? pretty : body.text ?? JSON.stringify(body.data, null, 2) }}</pre>
      <div v-else class="tree">
        <JsonNode :key="treeKey" :v="body.data" :depth="0" :expand-depth="expandDepth" />
      </div>
    </template>
    <div v-else-if="body.kind === 'image'" class="imgbody">
      <img :src="`data:${body.ctype};base64,${body.base64}`" @click="state.lightbox = `data:${body.ctype};base64,${body.base64}`" />
    </div>
    <pre v-else-if="body.kind === 'text'" class="code">{{ body.text }}</pre>
    <pre v-else-if="body.kind === 'binary'" class="code">{{ hex }}</pre>
  </div>
</template>
