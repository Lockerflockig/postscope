<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { run } from "../state";
import type { FlowDetail, HistoryEntry } from "../types";
import { comparable, diff, headersToObject, lineDiff, totalChanges } from "../util/diff";
import { fmtDateTime, fmtDuration } from "../util/format";
import DiffNode from "./DiffNode.vue";

const props = defineProps<{ flow: FlowDetail }>();

type Part = "request" | "response" | "req_headers" | "resp_headers";
const part = ref<Part>("request");
const onlyChanges = ref(false);
const history = ref<HistoryEntry[]>([]);
const otherId = ref<number | null>(null);
const other = ref<FlowDetail | null>(null);

// otherId === ORIGINAL: compare with the unedited version (flow edited while intercepted)
const ORIGINAL = -1;
// baseline of this endpoint (if set and not this request itself) is the default reference
const baselineId = computed(() => (props.flow.baseline_id && props.flow.baseline_id !== props.flow.id ? props.flow.baseline_id : null));
const orig = computed(() => props.flow.original ?? {});
const hasOriginal = computed(() => !!(orig.value.request || orig.value.response));
const originalFlow = computed<FlowDetail>(() => {
  const f = props.flow;
  const o = orig.value;
  return {
    ...f,
    method: o.request?.method ?? f.method,
    req_headers: o.request?.headers ?? f.req_headers,
    request_body: o.request?.body ?? f.request_body,
    status: o.response?.status ?? f.status,
    resp_headers: o.response?.headers ?? f.resp_headers,
    response_body: o.response?.body ?? f.response_body,
  };
});

async function loadHistory() {
  const r = await run(() => api.get<{ history: HistoryEntry[] }>(`/api/flows/${props.flow.id}/history`));
  history.value = r?.history ?? [];
  // default: the unedited original if there is one, else the previous request of the same
  // endpoint in this session, else the latest older one
  otherId.value = hasOriginal.value ? ORIGINAL : (baselineId.value ?? props.flow.prev_id ?? history.value[0]?.id ?? null);
  if (hasOriginal.value && !orig.value.request) part.value = "response";
}

watch(() => props.flow.id, loadHistory, { immediate: true });
watch(() => props.flow.kind, (k) => {
  if (k === "ws") part.value = "request";
}, { immediate: true });
watch(otherId, async (id) => {
  if (id === ORIGINAL) other.value = originalFlow.value;
  else other.value = id === null ? null : ((await run(() => api.get<FlowDetail>(`/api/flows/${id}`))) ?? null);
}, { immediate: true });
const leftLabel = computed(() => (otherId.value === ORIGINAL ? t("Original") : `#${other.value?.id}`));

function pick(f: FlowDetail, p: Part): unknown {
  if (p === "request") return comparable(f.request_body);
  if (p === "response") return comparable(f.response_body);
  if (p === "req_headers") return headersToObject(f.req_headers);
  return headersToObject(f.resp_headers);
}

// Plain text on both sides -> line diff instead of "whole value changed"
const lines = computed(() => {
  if (!other.value) return null;
  const a = pick(other.value, part.value);
  const b = pick(props.flow, part.value);
  return typeof a === "string" && typeof b === "string" ? lineDiff(a, b) : null;
});
const lineChanges = computed(() => lines.value?.filter((l) => l.op !== "same").length ?? 0);
const shownLines = computed(() => {
  const all = lines.value ?? [];
  if (!onlyChanges.value) return all;
  // changed lines plus 2 lines of context
  const keep = new Set<number>();
  all.forEach((l, i) => {
    if (l.op !== "same") for (let k = i - 2; k <= i + 2; k++) keep.add(k);
  });
  return all.filter((_, i) => keep.has(i));
});
const result = computed(() =>
  other.value && !lines.value ? diff(pick(other.value, part.value), pick(props.flow, part.value)) : null,
);
const dt = computed(() => (other.value && otherId.value !== ORIGINAL ? (props.flow.ts - other.value.ts) * 1000 : null));

function label(h: HistoryEntry) {
  const own = h.session_id === props.flow.session_id ? "" : ` · ${h.session_name}`;
  return `#${h.id} · ${fmtDateTime(h.ts * 1000)} · ${h.status ?? "…"}${own}${h.id === props.flow.prev_id ? " (" + t("previous") + ")" : ""}`;
}
</script>

<template>
  <div class="diffview">
    <div class="body-bar">
      <label>{{ t("Compare with") }}
        <select v-model="otherId">
          <option v-if="hasOriginal" :value="ORIGINAL">{{ t("Original (before editing while held)") }}</option>
          <option v-if="baselineId" :value="baselineId">★ {{ t("Baseline #{id}", { id: baselineId }) }}</option>
          <option v-if="!history.length && !hasOriginal" :value="null">– {{ t("no earlier request of this endpoint") }} –</option>
          <option v-for="h in history" :key="h.id" :value="h.id">{{ label(h) }}</option>
        </select>
      </label>
      <select v-if="flow.kind === 'ws'" v-model="part">
        <option value="request">{{ t("Message") }}</option>
      </select>
      <select v-else v-model="part">
        <option value="request">{{ t("Request body") }}</option>
        <option value="response">{{ t("Response body") }}</option>
        <option value="req_headers">{{ t("Request headers") }}</option>
        <option value="resp_headers">{{ t("Response headers") }}</option>
      </select>
      <label><input v-model="onlyChanges" type="checkbox" /> {{ t("changes only") }}</label>
      <span class="spacer" />
      <span v-if="dt !== null" class="badge ts">Δt {{ fmtDuration(dt) }}</span>
      <span v-if="result" class="badge chg">{{ t("{n} changes", { n: totalChanges(result) }) }}</span>
      <span v-else-if="lines" class="badge chg">{{ t("{n} changed lines", { n: lineChanges }) }}</span>
    </div>
    <div v-if="!other" class="empty">{{ t("No request to compare with.") }}</div>
    <div v-else-if="lines" class="tree linediff">
      <div class="legend dim">
        <span class="removed">− {{ t("removed") }}</span> <span class="added">+ {{ t("new") }}</span> · {{ t("left {a}, right #{b}", { a: leftLabel, b: flow.id }) }}
      </div>
      <div v-for="(l, i) in shownLines" :key="i" class="lrow" :class="l.op">
        <span class="ln">{{ l.a ?? "" }}</span><span class="ln">{{ l.b ?? "" }}</span>
        <span class="sign">{{ l.op === "added" ? "+" : l.op === "removed" ? "−" : " " }}</span>
        <span class="ltext">{{ l.text }}</span>
      </div>
    </div>
    <div v-else-if="result" class="tree">
      <div class="legend dim">
        <span class="removed">− {{ t("removed") }}</span> <span class="added">+ {{ t("new") }}</span> <span class="changed">~ {{ t("changed") }}</span>
        · {{ t("left {a}, right #{b}", { a: leftLabel, b: flow.id }) }}
      </div>
      <DiffNode :node="result" :depth="0" :only-changes="onlyChanges" />
    </div>
  </div>
</template>
