<script setup lang="ts">
import { computed, ref } from "vue";
import { apiBase } from "../api";
import { t } from "../i18n";
import { run, state, toast } from "../state";
import type { BodyView } from "../types";
import { fmtBytes } from "../util/format";
import JsonNode from "./JsonNode.vue";
import { saveBytes } from "../util/save";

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

// ---------- download: links don't work in the Tauri WebView -> native save dialog ----------
const inTauri = "__TAURI_INTERNALS__" in window;
const EXT: [RegExp, string][] = [
  [/json/, "json"], [/html/, "html"], [/xml/, "xml"], [/javascript/, "js"], [/css/, "css"],
  [/png/, "png"], [/jpe?g/, "jpg"], [/gif/, "gif"], [/webp/, "webp"], [/svg/, "svg"],
  [/pdf/, "pdf"], [/x-www-form-urlencoded/, "txt"], [/^text\//, "txt"],
];
const fileName = computed(() => {
  const ct = (props.body.ctype ?? "").toLowerCase();
  const ext = EXT.find(([rx]) => rx.test(ct))?.[1] ?? "bin";
  return `postscope-${props.flowId}-${props.part}.${ext}`;
});

async function download() {
  await run(async () => {
    const r = await fetch(rawUrl.value);
    if (!r.ok) throw new Error(t("Download failed: HTTP {status}", { status: r.status }));
    const saved = await saveBytes(new Uint8Array(await r.arrayBuffer()), fileName.value);
    if (saved) toast(t("Saved: {path}", { path: saved }));
  });
}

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
      <span v-if="body.truncated" class="badge warn">{{ t("stored truncated") }}</span>
      <span class="spacer" />
      <template v-if="structured">
        <button class="small" @click="expandAll(99)">{{ t("Expand all") }}</button>
        <button class="small" @click="expandAll(1)">{{ t("Collapse all") }}</button>
        <button class="small" :class="{ on: raw }" @click="raw = !raw">Raw</button>
      </template>
      <button v-if="body.text !== undefined" class="small" @click="copy">{{ t("Copy") }}</button>
      <button v-if="body.size && inTauri" class="small" @click="download">Download</button>
      <a v-else-if="body.size" class="small btnlink" :href="rawUrl" :download="fileName">Download</a>
    </div>

    <div v-if="body.kind === 'pending'" class="empty">{{ t("Waiting for the response …") }}</div>
    <div v-else-if="body.kind === 'empty'" class="empty">{{ t("No body") }}</div>
    <div v-else-if="body.kind === 'not_stored'" class="empty">{{ t("Not stored (Settings → Store responses)") }}</div>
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
