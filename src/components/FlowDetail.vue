<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { resendFlow, run, state } from "../state";
import type { FlowDetail } from "../types";
import { fmtBytes, fmtDateTime, fmtDuration, methodClass, statusClass } from "../util/format";
import { toCurl, flowUrl } from "../util/curl";
import { apiBase } from "../api";
import { copyText, openMenu } from "../util/menu";
import BodyView from "./BodyView.vue";
import DiffView from "./DiffView.vue";
import HeadersTable from "./HeadersTable.vue";
import TimingBar from "./TimingBar.vue";

// tab lives in the global state so keyboard shortcuts (1-4) can switch it
const tab = computed({ get: () => state.detailTab, set: (v) => (state.detailTab = v) });
const flow = ref<FlowDetail | null>(null);
const loading = ref(false);

async function load(id: number | null) {
  if (id === null) {
    flow.value = null;
    return;
  }
  loading.value = true;
  flow.value = (await run(() => api.get<FlowDetail>(`/api/flows/${id}`))) ?? null;
  loading.value = false;
}

watch(() => state.selectedId, load, { immediate: true });
const isWs = computed(() => flow.value?.kind === "ws");

// ---------- comment (saved on blur, exported in reports) ----------
const comment = ref("");
const editingComment = ref(false);
watch(flow, (f) => {
  comment.value = f?.comment ?? "";
  editingComment.value = false;
});
async function toggleBaseline() {
  const f = flow.value;
  if (!f) return;
  const on = f.baseline_id === f.id;
  if (await run(() => (on ? api.del(`/api/flows/${f.id}/baseline`) : api.put(`/api/flows/${f.id}/baseline`, {})))) {
    f.baseline_id = on ? null : f.id;
  }
}

const commentEl = ref<HTMLTextAreaElement | null>(null);
async function startComment() {
  editingComment.value = true;
  await nextTick();
  commentEl.value?.focus();
}
async function saveComment() {
  const f = flow.value;
  editingComment.value = false;
  if (!f || (f.comment ?? "") === comment.value.trim()) return;
  const r = await run(() => api.patch<{ comment: string | null }>(`/api/flows/${f.id}`, { comment: comment.value }));
  if (r) f.comment = r.comment;
}
// WebSocket messages have no response tab
watch(isWs, (ws) => {
  if (ws && tab.value === "response") tab.value = "request";
});
// refetch when the selected flow got its response
watch(() => (state.selectedId !== null ? state.flowVersion[state.selectedId] : 0), () => load(state.selectedId));

const url = computed(() => (flow.value ? flowUrl(flow.value) : ""));

async function curl(): Promise<string> {
  const f = flow.value!;
  let body: Uint8Array | null = null;
  if (f.req_size) {
    const r = await fetch(`${apiBase()}/api/flows/${f.id}/raw/request`);
    if (r.ok) body = new Uint8Array(await r.arrayBuffer());
  }
  return toCurl(f, body);
}
function onUrlMenu(e: MouseEvent) {
  const f = flow.value;
  if (!f) return;
  const items = [{ label: t("Copy URL"), action: () => copyText(url.value) }];
  if (f.kind !== "ws") items.push({ label: t("Copy as curl"), action: async () => copyText(await curl()) });
  items.push({ label: t("Copy path"), action: () => copyText(f.path + (f.query ? "?" + f.query : "")) });
  openMenu(e, items);
}
</script>

<template>
  <section class="pane detail">
    <div v-if="!flow" class="empty big">{{ loading ? t("Loading …") : t("Select a request") }}</div>
    <template v-else>
      <div class="detail-head">
        <div class="url" @contextmenu="onUrlMenu">
          <span class="method" :class="methodClass(flow.method)">{{ flow.method }}</span>
          <span class="mono sel-text">{{ url }}</span>
        </div>
        <div v-if="flow.kind === 'ws'" class="facts">
          <span>#{{ flow.id }}</span>
          <span class="m-WS">{{ flow.method === "WS↑" ? t("Browser → server") : t("Server → browser") }}</span>
          <span>{{ fmtDateTime(flow.ts * 1000) }}</span>
          <span>{{ fmtBytes(flow.req_size) }}</span>
          <span v-if="flow.prev_id">
            {{ t("Δt to the previous message of this type") }} {{ fmtDuration(flow.dt_prev_ms) }}
            <a class="link" @click="state.selectedId = flow.prev_id">#{{ flow.prev_id }}</a>
          </span>
          <span class="dim" :title="flow.endpoint">{{ flow.endpoint }}</span>
        </div>
        <div v-else class="facts">
          <span>#{{ flow.id }}</span>
          <span v-if="flow.client" class="client-mark" :title="t('Sent by another device in the network')">📱 {{ flow.client }}</span>
          <span :class="statusClass(flow.status, flow.error)">
            {{ flow.error ? t("Error: {msg}", { msg: flow.error }) : flow.status !== null ? `${flow.status} ${flow.reason ?? ""}` : t("waiting …") }}
          </span>
          <span>{{ fmtDateTime(flow.ts * 1000) }}</span>
          <span>{{ t("Duration") }} {{ fmtDuration(flow.duration_ms) }}</span>
          <span>↑ {{ fmtBytes(flow.req_size) }} ↓ {{ fmtBytes(flow.resp_size) }}</span>
          <span v-if="flow.rules?.length" class="rule-mark">⚑ {{ flow.rules.join(", ") }}</span>
          <a class="link" :title="t('Resend this request (r) · Edit and resend: e')" @click="resendFlow(flow.id, 1)">↻ {{ t("Resend") }}</a>
          <a class="link" @click="state.resendId = flow.id">✎ {{ t("Edit and resend …") }}</a>
          <a v-if="flow.baseline_id === flow.id" class="link baseline-mark" :title="t('Remove the baseline mark')" @click="toggleBaseline">★ {{ t("Baseline") }}</a>
          <a v-else class="link dim" :title="t('Use this request as the fixed comparison reference for its endpoint (Diff tab)')" @click="toggleBaseline">☆ {{ t("Set as baseline") }}</a>
          <span v-if="flow.prev_id">
            {{ t("Δt to previous") }} {{ fmtDuration(flow.dt_prev_ms) }}
            <a class="link" @click="state.selectedId = flow.prev_id">#{{ flow.prev_id }}</a>
          </span>
          <span class="dim" :title="flow.endpoint">{{ flow.endpoint }}</span>
        </div>
        <TimingBar v-if="flow.kind !== 'ws' && flow.timings" :timings="flow.timings" />
        <div class="comment-row">
          <textarea v-if="editingComment || comment" ref="commentEl" v-model="comment" rows="2" class="comment-box"
            :placeholder="t('Comment on this request (included in exports)')" @focus="editingComment = true" @blur="saveComment" />
          <button v-else class="small" @click="startComment">💬 {{ t("Comment") }}</button>
        </div>
      </div>
      <nav class="tabs">
        <button :class="{ on: tab === 'request' }" @click="tab = 'request'">{{ isWs ? t("Message") : "Request" }}</button>
        <button v-if="!isWs" :class="{ on: tab === 'response' }" @click="tab = 'response'">Response</button>
        <button :class="{ on: tab === 'diff' }" @click="tab = 'diff'">Diff</button>
        <button :class="{ on: tab === 'headers' }" @click="tab = 'headers'">{{ isWs ? t("Connection") : t("Headers") }}</button>
      </nav>
      <div class="tab-body">
        <BodyView v-if="tab === 'request'" :key="'rq' + flow.id" :body="flow.request_body" :flow-id="flow.id" part="request" />
        <BodyView v-else-if="tab === 'response'" :key="'rs' + flow.id" :body="flow.response_body" :flow-id="flow.id" part="response" />
        <DiffView v-else-if="tab === 'diff'" :flow="flow" />
        <div v-else class="headers-wrap">
          <HeadersTable :title="isWs ? t('Handshake: request headers') : t('Request headers')" :headers="flow.req_headers" />
          <HeadersTable :title="isWs ? t('Handshake: response headers') : t('Response headers')" :headers="flow.resp_headers" />
        </div>
      </div>
    </template>
  </section>
</template>
