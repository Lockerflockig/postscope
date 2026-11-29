<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { t } from "../i18n";
import { state, visibleFlows } from "../state";
import { fmtBytes, fmtDuration, fmtTime, methodClass, statusClass } from "../util/format";

const scroller = ref<HTMLElement | null>(null);
const highlightRepeats = computed(() => state.settings?.repeat?.highlight ?? true);
// WebSocket endpoints end with " · <message label>" (e.g. "type:subscribe")
const wsLabel = (endpoint: string) => {
  const i = endpoint.lastIndexOf(" · ");
  return i >= 0 ? endpoint.slice(i + 3) : "";
};

watch(
  () => visibleFlows.value.length,
  async () => {
    if (!state.follow) return;
    await nextTick();
    if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight;
  },
);

function onKey(e: KeyboardEvent) {
  const list = visibleFlows.value;
  if (!list.length) return;
  const i = list.findIndex((f) => f.id === state.selectedId);
  if (e.key === "ArrowDown") state.selectedId = list[Math.min(list.length - 1, i + 1)].id;
  else if (e.key === "ArrowUp") state.selectedId = list[Math.max(0, i - 1)].id;
  else return;
  e.preventDefault();
  nextTick(() => scroller.value?.querySelector(".row.sel")?.scrollIntoView({ block: "nearest" }));
}
</script>

<template>
  <section class="pane flows" tabindex="0" @keydown="onKey">
    <div class="pane-head">
      <span>Requests ({{ visibleFlows.length }})</span>
      <label class="follow"><input v-model="state.follow" type="checkbox" /> {{ t("Follow live") }}</label>
    </div>
    <div class="row head">
      <span>#</span><span>{{ t("Time") }}</span><span>{{ t("Meth.") }}</span><span>{{ t("Path") }}</span>
      <span>{{ t("Status") }}</span><span>{{ t("Duration") }}</span><span>{{ t("Size") }}</span><span>Δt</span>
    </div>
    <div ref="scroller" class="list">
      <div v-for="f in visibleFlows" :key="f.id" class="row"
        :class="{ sel: f.id === state.selectedId, repeat: highlightRepeats && f.repeat }"
        @click="state.selectedId = f.id">
        <span class="dim" :title="highlightRepeats && f.repeat ? t('Repeat: same content as #{id}', { id: f.prev_id ?? '' }) : undefined">{{ f.id }}</span>
        <span class="mono">{{ fmtTime(f.ts) }}</span>
        <span class="method" :class="methodClass(f.method)">{{ f.method }}</span>
        <span class="path" :title="f.host + f.path + (f.query ? '?' + f.query : '')">
          <template v-if="f.kind === 'ws' && wsLabel(f.endpoint)"><span class="m-WS">{{ wsLabel(f.endpoint) }}</span> <span class="dim">{{ f.path }}</span></template>
          <template v-else>{{ f.path }}<span v-if="f.query" class="dim">?{{ f.query }}</span></template>
        </span>
        <span v-if="f.kind === 'ws'" class="dim">ws<span v-if="f.comment" class="comment-mark" :title="f.comment">💬</span></span>
        <span v-else :class="statusClass(f.status, f.error)" :title="f.rules?.length ? t('Rules: {list}', { list: f.rules.join(', ') }) : undefined">
          {{ f.error ? "ERR" : f.status ?? "…" }}<span v-if="f.rules?.length" class="rule-mark">⚑</span><span v-if="f.is_baseline" class="baseline-mark" :title="t('Baseline')">★</span><span v-if="f.comment" class="comment-mark" :title="f.comment">💬</span>
        </span>
        <span class="num">{{ fmtDuration(f.duration_ms) }}</span>
        <span class="num">{{ fmtBytes(f.req_size) }}</span>
        <span class="num" :title="f.prev_id ? t('since #{id}', { id: f.prev_id }) : t('first request of this endpoint')">
          {{ f.dt_prev_ms === null ? "–" : fmtDuration(f.dt_prev_ms) }}
        </span>
      </div>
    </div>
  </section>
</template>
