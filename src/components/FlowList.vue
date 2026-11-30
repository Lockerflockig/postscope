<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { t } from "../i18n";
import { moveSelection, resendFlow, state, visibleFlows } from "../state";
import { fmtBytes, fmtDateTime, fmtDuration, fmtTime, methodClass, statusClass } from "../util/format";
import type { FlowSummary } from "../types";
import { curlForFlow, rawText } from "../util/curl";
import { copyText, openMenu, type MenuItem } from "../util/menu";

const scroller = ref<HTMLElement | null>(null);
const highlightRepeats = computed(() => state.settings?.repeat?.highlight ?? true);
// WebSocket endpoints end with " · <message label>" (e.g. "type:subscribe"),
// GraphQL ones with " · <operation>" (e.g. "mutation CreateOrder")
const wsLabel = (endpoint: string) => {
  const i = endpoint.lastIndexOf(" · ");
  return i >= 0 ? endpoint.slice(i + 3) : "";
};

// ---------- virtual scrolling: only the rows in view (+ overscan) are rendered ----------
const ROW_H = 24; // fixed row height in px (also in style.css: .vrows .row)
const OVERSCAN = 15;
const scrollTop = ref(0);
const viewH = ref(600);
const range = computed(() => {
  const n = visibleFlows.value.length;
  const start = Math.max(0, Math.floor(scrollTop.value / ROW_H) - OVERSCAN);
  const end = Math.min(n, Math.ceil((scrollTop.value + viewH.value) / ROW_H) + OVERSCAN);
  return { start, end };
});
const shownFlows = computed(() => visibleFlows.value.slice(range.value.start, range.value.end));
const onScroll = () => {
  scrollTop.value = scroller.value?.scrollTop ?? 0;
};
let ro: ResizeObserver | null = null;
onMounted(() => {
  ro = new ResizeObserver(() => {
    viewH.value = scroller.value?.clientHeight ?? viewH.value;
  });
  if (scroller.value) ro.observe(scroller.value);
});
onBeforeUnmount(() => ro?.disconnect());

function setScroll(top: number) {
  const el = scroller.value;
  if (!el) return;
  el.scrollTop = top;
  scrollTop.value = el.scrollTop;
}

watch(
  () => visibleFlows.value.length,
  async () => {
    if (!state.follow) return;
    await nextTick();
    if (scroller.value) setScroll(scroller.value.scrollHeight);
  },
);

// keep the selected row visible (keyboard, "#prev" links in the detail view)
watch(
  () => state.selectedId,
  async (id) => {
    const el = scroller.value;
    if (id === null || !el) return;
    const i = visibleFlows.value.findIndex((f) => f.id === id);
    if (i < 0) return;
    await nextTick();
    const top = i * ROW_H;
    if (top < el.scrollTop) setScroll(top);
    else if (top + ROW_H > el.scrollTop + el.clientHeight) setScroll(top + ROW_H - el.clientHeight);
  },
);
// new session / filter: back to the top unless following live
watch(
  () => [state.viewSessionId, state.search],
  () => {
    if (!state.follow) setScroll(0);
  },
);

const FT_LABELS: Record<string, string> = {
  req_body: "request body", resp_body: "response body", req_headers: "request headers",
  resp_headers: "response headers", query: "query",
};
const ftLabel = (k: string) => t(FT_LABELS[k] ?? k);
function pathTitle(f: FlowSummary): string {
  const base = f.host + f.path + (f.query ? "?" + f.query : "");
  const hit = state.fullText ? state.ftHits.get(f.id) : undefined;
  return hit ? `${base}\n${t("Found in: {where}", { where: hit.map(ftLabel).join(", ") })}` : base;
}

// ---------- right-click menu ----------
function onRowMenu(e: MouseEvent, f: FlowSummary) {
  state.selectedId = f.id;
  const defPort = (f.scheme === "https" && f.port === 443) || (f.scheme === "http" && f.port === 80);
  const url = `${f.scheme}://${f.host}${defPort ? "" : ":" + f.port}${f.path}${f.query ? "?" + f.query : ""}`;
  const items: MenuItem[] = [];
  if (f.kind === "ws") {
    items.push({ label: t("Copy message"), action: async () => copyText(await rawText(f.id, "request")) });
  } else {
    items.push(
      { label: "↻ " + t("Resend"), hint: "r", action: () => resendFlow(f.id, 1) },
      { label: "↻↻ " + t("Send twice at the same moment"), action: () => resendFlow(f.id, 2) },
      { label: "✎ " + t("Edit and resend …"), hint: "e", action: () => (state.resendId = f.id) },
      { label: t("Copy URL"), action: () => copyText(url) },
      { label: t("Copy as curl"), action: async () => copyText(await curlForFlow(f.id)) },
      { label: t("Copy request body"), action: async () => copyText(await rawText(f.id, "request")) },
      { label: t("Copy response body"), action: async () => copyText(await rawText(f.id, "response")) },
    );
  }
  items.push({ label: t("Copy endpoint"), hint: f.endpoint, action: () => copyText(f.endpoint) });
  openMenu(e, items);
}

// ---------- column widths (Path takes the rest) ----------
const COLS_KEY = "postscope.listCols";
// #, time, method, [path], status, duration, size, Δt
const DEFAULT_COLS = [30, 90, 52, 42, 58, 58, 60];
const MIN_COL = 24;
function loadCols(): number[] {
  try {
    const w = JSON.parse(localStorage.getItem(COLS_KEY) ?? "null");
    if (Array.isArray(w) && w.length === DEFAULT_COLS.length && w.every((x) => typeof x === "number" && x >= MIN_COL)) return w;
  } catch {
    /* ignore */
  }
  return [...DEFAULT_COLS];
}
const cols = ref(loadCols());
const gridCols = computed(() => {
  const c = cols.value.map((w) => `${w}px`);
  return [...c.slice(0, 3), "minmax(60px, 1fr)", ...c.slice(3)].join(" ");
});
// columns left of Path grow to the right, columns right of Path grow to the left
function startColDrag(i: number, ev: PointerEvent) {
  const el = ev.currentTarget as HTMLElement;
  el.setPointerCapture(ev.pointerId);
  const startX = ev.clientX;
  const startW = cols.value[i];
  const sign = i < 3 ? 1 : -1;
  document.body.classList.add("resizing");
  const move = (e: PointerEvent) => {
    cols.value[i] = Math.max(MIN_COL, Math.min(600, Math.round(startW + sign * (e.clientX - startX))));
  };
  const up = () => {
    el.removeEventListener("pointermove", move);
    el.removeEventListener("pointerup", up);
    document.body.classList.remove("resizing");
    localStorage.setItem(COLS_KEY, JSON.stringify(cols.value));
  };
  el.addEventListener("pointermove", move);
  el.addEventListener("pointerup", up);
}
function resetCol(i: number) {
  cols.value[i] = DEFAULT_COLS[i];
  localStorage.setItem(COLS_KEY, JSON.stringify(cols.value));
}
const HEADS = computed(() => ["#", t("Time"), t("Meth."), t("Path"), t("Status"), t("Duration"), t("Size"), "Δt"]);
// header index -> index in cols (Path has none)
const colIndex = (h: number) => (h < 3 ? h : h === 3 ? -1 : h - 1);

function onKey(e: KeyboardEvent) {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    moveSelection(e.key === "ArrowDown" ? 1 : -1);
    e.preventDefault();
  }
}
</script>

<template>
  <section class="pane flows" tabindex="0" :style="{ '--cols': gridCols }" @keydown="onKey">
    <div class="pane-head">
      <span>Requests ({{ visibleFlows.length }})</span>
      <label class="follow"><input v-model="state.follow" type="checkbox" /> {{ t("Follow live") }}</label>
    </div>
    <div class="row head">
      <span v-for="(h, hi) in HEADS" :key="hi" class="col-head">{{ h }}<span v-if="colIndex(hi) >= 0" class="col-grip"
          :class="hi < 3 ? 'right' : 'left'" :title="t('Drag to change the width, double-click = default')"
          @pointerdown.stop="startColDrag(colIndex(hi), $event)" @dblclick="resetCol(colIndex(hi))" /></span>
    </div>
    <div ref="scroller" class="list" @scroll.passive="onScroll">
      <div class="vspace" :style="{ height: visibleFlows.length * ROW_H + 'px' }">
      <div class="vrows" :style="{ transform: `translateY(${range.start * ROW_H}px)` }">
      <div v-for="f in shownFlows" :key="f.id" class="row"
        :class="{ sel: f.id === state.selectedId, repeat: highlightRepeats && f.repeat, fthit: state.fullText && state.ftHits.has(f.id) }"
        @click="state.selectedId = f.id" @contextmenu="onRowMenu($event, f)">
        <span class="dim" :title="highlightRepeats && f.repeat ? t('Repeat: same content as #{id}', { id: f.prev_id ?? '' }) : undefined">{{ f.id }}</span>
        <span class="mono" :title="fmtDateTime(f.ts * 1000)">{{ fmtTime(f.ts) }}</span>
        <span class="method" :class="methodClass(f.method)">{{ f.method }}</span>
        <span class="path" :title="pathTitle(f)">
          <template v-if="wsLabel(f.endpoint)"><span :class="f.kind === 'ws' ? 'm-WS' : 'm-GQL'">{{ wsLabel(f.endpoint) }}</span> <span class="dim">{{ f.path }}</span></template>
          <template v-else>{{ f.path }}<span v-if="f.query" class="dim">?{{ f.query }}</span></template>
        </span>
        <span v-if="f.kind === 'ws'" class="dim">ws<span v-if="f.comment" class="comment-mark" :title="f.comment">💬</span></span>
        <span v-else :class="statusClass(f.status, f.error)" :title="f.rules?.length ? t('Rules: {list}', { list: f.rules.join(', ') }) : undefined">
          {{ f.error ? "ERR" : f.status ?? "…" }}<span v-if="f.rules?.length" class="rule-mark">⚑</span><span v-if="f.is_baseline" class="baseline-mark" :title="t('Baseline')">★</span><span v-if="f.comment" class="comment-mark" :title="f.comment">💬</span><span v-if="f.client" class="client-mark" :title="f.client">📱</span>
        </span>
        <span class="num">{{ fmtDuration(f.duration_ms) }}</span>
        <span class="num">{{ fmtBytes(f.req_size) }}</span>
        <span class="num" :title="f.prev_id ? t('since #{id}', { id: f.prev_id }) : t('first request of this endpoint')">
          {{ f.dt_prev_ms === null ? "–" : fmtDuration(f.dt_prev_ms) }}
        </span>
      </div>
      </div>
      </div>
    </div>
  </section>
</template>
