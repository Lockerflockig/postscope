<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { api } from "../api";
import { run, state } from "../state";
import type { FlowDetail } from "../types";
import { fmtBytes, fmtDateTime, fmtDuration, methodClass, statusClass } from "../util/format";
import BodyView from "./BodyView.vue";
import DiffView from "./DiffView.vue";
import HeadersTable from "./HeadersTable.vue";

type Tab = "request" | "response" | "diff" | "headers";
const tab = ref<Tab>("request");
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

const url = computed(() => {
  const f = flow.value;
  if (!f) return "";
  const defPort = (f.scheme === "https" && f.port === 443) || (f.scheme === "http" && f.port === 80);
  return `${f.scheme}://${f.host}${defPort ? "" : ":" + f.port}${f.path}${f.query ? "?" + f.query : ""}`;
});
</script>

<template>
  <section class="pane detail">
    <div v-if="!flow" class="empty big">{{ loading ? "Lade …" : "Request auswählen" }}</div>
    <template v-else>
      <div class="detail-head">
        <div class="url">
          <span class="method" :class="methodClass(flow.method)">{{ flow.method }}</span>
          <span class="mono sel-text">{{ url }}</span>
        </div>
        <div v-if="flow.kind === 'ws'" class="facts">
          <span>#{{ flow.id }}</span>
          <span class="m-WS">{{ flow.method === "WS↑" ? "Browser → Server" : "Server → Browser" }}</span>
          <span>{{ fmtDateTime(flow.ts * 1000) }}</span>
          <span>{{ fmtBytes(flow.req_size) }}</span>
          <span v-if="flow.prev_id">
            Δt zur vorigen Nachricht dieser Art {{ fmtDuration(flow.dt_prev_ms) }}
            <a class="link" @click="state.selectedId = flow.prev_id">#{{ flow.prev_id }}</a>
          </span>
          <span class="dim" :title="flow.endpoint">{{ flow.endpoint }}</span>
        </div>
        <div v-else class="facts">
          <span>#{{ flow.id }}</span>
          <span :class="statusClass(flow.status, flow.error)">
            {{ flow.error ? "Fehler: " + flow.error : flow.status !== null ? `${flow.status} ${flow.reason ?? ""}` : "wartet …" }}
          </span>
          <span>{{ fmtDateTime(flow.ts * 1000) }}</span>
          <span>Dauer {{ fmtDuration(flow.duration_ms) }}</span>
          <span>↑ {{ fmtBytes(flow.req_size) }} ↓ {{ fmtBytes(flow.resp_size) }}</span>
          <span v-if="flow.rules?.length" class="rule-mark">⚑ {{ flow.rules.join(", ") }}</span>
          <span v-if="flow.prev_id">
            Δt zum Vorgänger {{ fmtDuration(flow.dt_prev_ms) }}
            <a class="link" @click="state.selectedId = flow.prev_id">#{{ flow.prev_id }}</a>
          </span>
          <span class="dim" :title="flow.endpoint">{{ flow.endpoint }}</span>
        </div>
        <div class="comment-row">
          <textarea v-if="editingComment || comment" ref="commentEl" v-model="comment" rows="2" class="comment-box"
            placeholder="Kommentar zu diesem Request (erscheint im Export)" @focus="editingComment = true" @blur="saveComment" />
          <button v-else class="small" @click="startComment">💬 Kommentar</button>
        </div>
      </div>
      <nav class="tabs">
        <button :class="{ on: tab === 'request' }" @click="tab = 'request'">{{ isWs ? "Nachricht" : "Request" }}</button>
        <button v-if="!isWs" :class="{ on: tab === 'response' }" @click="tab = 'response'">Response</button>
        <button :class="{ on: tab === 'diff' }" @click="tab = 'diff'">Diff</button>
        <button :class="{ on: tab === 'headers' }" @click="tab = 'headers'">{{ isWs ? "Verbindung" : "Header" }}</button>
      </nav>
      <div class="tab-body">
        <BodyView v-if="tab === 'request'" :key="'rq' + flow.id" :body="flow.request_body" :flow-id="flow.id" part="request" />
        <BodyView v-else-if="tab === 'response'" :key="'rs' + flow.id" :body="flow.response_body" :flow-id="flow.id" part="response" />
        <DiffView v-else-if="tab === 'diff'" :flow="flow" />
        <div v-else class="headers-wrap">
          <HeadersTable :title="isWs ? 'Handshake: Request-Header' : 'Request-Header'" :headers="flow.req_headers" />
          <HeadersTable :title="isWs ? 'Handshake: Response-Header' : 'Response-Header'" :headers="flow.resp_headers" />
        </div>
      </div>
    </template>
  </section>
</template>
