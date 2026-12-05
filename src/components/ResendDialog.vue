<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, apiBase } from "../api";
import { t } from "../i18n";
import { run, state, toast } from "../state";
import type { FlowDetail } from "../types";
import { flowUrl } from "../util/curl";

const flow = ref<FlowDetail | null>(null);
const method = ref("POST");
const url = ref("");
const headers = ref("");
const body = ref("");
const binary = ref(false); // body isn't text: sent unchanged
const truncated = ref(false);
const count = ref(1);
const interval = ref(0);
const busy = ref(false);

onMounted(async () => {
  const id = state.resendId;
  if (id === null) return;
  const f = await run(() => api.get<FlowDetail>(`/api/flows/${id}`));
  if (!f) return;
  flow.value = f;
  method.value = f.method;
  url.value = flowUrl(f);
  headers.value = f.req_headers
    .filter(([k]) => !k.startsWith(":") && !["content-length", "transfer-encoding", "content-encoding"].includes(k.toLowerCase()))
    .map(([k, v]) => `${k}: ${v}`)
    .join("\n");
  truncated.value = !!f.req_truncated;
  if (f.req_size) {
    const r = await fetch(`${apiBase()}/api/flows/${id}/raw/request`);
    const bytes = new Uint8Array(await r.arrayBuffer());
    try {
      body.value = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    } catch {
      binary.value = true;
    }
  }
});

const parsedHeaders = computed(() =>
  headers.value
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.includes(":"))
    .map((l) => {
      const i = l.indexOf(":");
      return [l.slice(0, i).trim(), l.slice(i + 1).trim()] as [string, string];
    })
    .filter(([k]) => k),
);

function prettyJson() {
  try {
    body.value = JSON.stringify(JSON.parse(body.value), null, 2);
  } catch {
    toast(t("Body is not valid JSON"), "error");
  }
}

async function send() {
  const f = flow.value;
  if (!f) return;
  busy.value = true;
  const edits: Record<string, unknown> = { method: method.value, url: url.value, headers: parsedHeaders.value };
  if (!binary.value) edits.body = body.value;
  const r = await run(() =>
    api.post<{ started: number }>(`/api/flows/${f.id}/resend`, { edits, count: count.value, interval_ms: interval.value }),
  );
  busy.value = false;
  if (r) {
    toast(t("Sent {n}× – the requests appear in the list", { n: r.started }));
    state.resendId = null;
  }
}
</script>

<template>
  <div class="modal-bg" @click.self="state.resendId = null">
    <div class="modal wide">
      <h2>{{ t("Edit and resend") }} <span v-if="flow" class="dim">#{{ flow.id }}</span></h2>
      <div v-if="!flow" class="empty">{{ t("Loading …") }}</div>
      <template v-else>
        <div class="row-inline">
          <input v-model.trim="method" class="rs-method mono" list="rs-methods" />
          <datalist id="rs-methods"><option v-for="m in ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']" :key="m" :value="m" /></datalist>
          <input v-model.trim="url" class="mono rs-url" />
        </div>
        <div class="field">
          <span>{{ t("Headers (one per line, Name: value; Content-Length is set automatically)") }}</span>
          <textarea v-model="headers" rows="7" class="mono" spellcheck="false" />
        </div>
        <div class="field">
          <span>Body
            <a v-if="!binary" class="link dim small-link" @click="prettyJson">{{ t("Format JSON") }}</a>
          </span>
          <div v-if="binary" class="dim">{{ t("Binary body ({size} bytes): sent unchanged", { size: flow.req_size }) }}</div>
          <textarea v-else v-model="body" rows="9" class="mono" spellcheck="false" />
          <small v-if="truncated" class="st-err">{{ t("The body was stored truncated. Complete it before sending.") }}</small>
        </div>
        <div class="row-inline rs-count">
          <label class="field inline"><span>{{ t("Send") }}</span><input v-model.number="count" type="number" min="1" max="100" /> ×</label>
          <label class="field inline"><span>{{ t("Interval (ms)") }}</span><input v-model.number="interval" type="number" min="0" step="100" /></label>
          <small class="dim">{{ t("0 ms = all at the same moment (double-submit test)") }}</small>
        </div>
        <small class="dim">{{ t("Resent requests pass the rules and are always captured (marked ↻).") }}</small>
        <small class="dim">{{ t("Resending tests the server only: a real double click also tests the app (is the button disabled, does a second request leave at all?). For that use a test script with a click step \"count\": 2, see examples/double-click.postscope.json.") }}</small>
      </template>
      <div class="modal-actions">
        <button @click="state.resendId = null">{{ t("Cancel") }}</button>
        <button class="primary" :disabled="busy || !flow" @click="send">↻ {{ t("Send") }}</button>
      </div>
    </div>
  </div>
</template>
