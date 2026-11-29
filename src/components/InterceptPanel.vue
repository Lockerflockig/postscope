<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { run, state, toast } from "../state";
import type { Intercept } from "../types";
import { openInterceptWindow } from "../util/popout";

// standalone = rendered as the whole page of the popout window
const props = defineProps<{ standalone?: boolean }>();
const maximized = ref(false);

async function popout() {
  await run(openInterceptWindow);
  state.showIntercepts = false;
}

const selectedId = ref<number | null>(null);
const now = ref(Date.now() / 1000);
const timer = setInterval(() => (now.value = Date.now() / 1000), 500);
onBeforeUnmount(() => clearInterval(timer));

const current = computed<Intercept | null>(
  () => state.intercepts.find((i) => i.id === selectedId.value) ?? state.intercepts[0] ?? null,
);

// editor state, reset when another item is selected
const form = reactive({ method: "", url: "", status: 200, reason: "", headers: "", body: "" });
watch(
  () => current.value?.id,
  () => {
    const c = current.value;
    if (!c) return;
    selectedId.value = c.id;
    form.method = c.method;
    form.url = c.url;
    form.status = c.status ?? 200;
    form.reason = c.reason ?? "";
    form.headers = c.headers.map(([k, v]) => `${k}: ${v}`).join("\n");
    form.body = c.body ?? "";
  },
  { immediate: true },
);

function remaining(i: Intercept): string {
  if (!i.timeout_s) return t("no timeout");
  const s = Math.max(0, Math.ceil(i.created + i.timeout_s - now.value));
  return `${s} s`;
}

function parseHeaders(text: string): [string, string][] {
  return text
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.includes(":"))
    .map((l) => {
      const i = l.indexOf(":");
      return [l.slice(0, i).trim(), l.slice(i + 1).trim()] as [string, string];
    })
    .filter(([k]) => k);
}

function formatJson() {
  try {
    form.body = JSON.stringify(JSON.parse(form.body), null, 2);
  } catch {
    toast(t("Body is not valid JSON"), "error");
  }
}

async function decide(decision: "resume" | "drop", withEdits: boolean) {
  const c = current.value;
  if (!c) return;
  const edits = withEdits
    ? c.phase === "request"
      ? { method: form.method, url: form.url, headers: parseHeaders(form.headers), body: c.binary ? null : form.body }
      : { status: Number(form.status), reason: form.reason, headers: parseHeaders(form.headers), body: c.binary ? null : form.body }
    : null;
  const ok = await run(() => api.post(`/api/intercepts/${c.id}`, { decision, edits }));
  if (ok) selectedId.value = null;
}

async function releaseAll() {
  await run(() => api.post("/api/intercepts/release-all"));
}
</script>

<template>
  <div :class="props.standalone ? 'ic-standalone' : 'modal-bg'">
    <div class="intercept" :class="{ modal: !props.standalone, max: maximized && !props.standalone }">
      <div class="ic-head">
        <h2>{{ t("Held") }} ({{ state.intercepts.length }})</h2>
        <span class="spacer" />
        <button v-if="state.intercepts.length > 1" @click="releaseAll">{{ t("Release all unchanged") }}</button>
        <template v-if="!props.standalone">
          <button :title="maximized ? t('Normal size') : t('Use the whole window')" @click="maximized = !maximized">{{ maximized ? t("Restore") : t("Maximize") }}</button>
          <button :title="t('Open the editor in its own window (e.g. on a second monitor)')" @click="popout">{{ t("Own window") }} ↗</button>
          <button :title="t('Close the window, requests stay held')" @click="state.showIntercepts = false">{{ t("Hide") }}</button>
        </template>
      </div>
      <div v-if="!state.intercepts.length" class="empty big">{{ t("Nothing held. Newly held requests/responses appear here.") }}</div>
      <div v-else class="ic-body">
        <div class="ic-list">
          <div v-for="i in state.intercepts" :key="i.id" class="ic-item" :class="{ sel: current?.id === i.id }"
            @click="selectedId = i.id">
            <div>
              <span class="badge" :class="i.phase === 'request' ? 'ts' : 'chg'">{{ i.phase === "request" ? "Request" : "Response" }}</span>
              <span class="method mono">{{ i.method }}</span>
              <span v-if="i.status" class="mono"> {{ i.status }}</span>
            </div>
            <div class="mono small-info ic-url" :title="i.url">{{ i.url }}</div>
            <div class="dim small-info">{{ i.rule }} · {{ remaining(i) }}</div>
          </div>
        </div>

        <div v-if="current" class="ic-edit">
          <template v-if="current.phase === 'request'">
            <div class="field ic-line">
              <input v-model="form.method" class="ic-method mono" />
              <input v-model="form.url" class="mono" />
            </div>
          </template>
          <template v-else>
            <div class="dim mono small-info ic-url">{{ current.method }} {{ current.url }}</div>
            <div class="field ic-line">
              <input v-model.number="form.status" type="number" min="100" max="599" class="ic-method mono" />
              <input v-model="form.reason" placeholder="Reason" />
            </div>
          </template>
          <div class="field">
            <span>{{ t("Headers (one per line)") }}</span>
            <textarea v-model="form.headers" rows="6" />
          </div>
          <div class="field ic-bodyfield">
            <span>
              Body
              <button v-if="!current.binary" class="small" @click="formatJson">{{ t("Format JSON") }}</button>
            </span>
            <textarea v-if="!current.binary" v-model="form.body" rows="12" />
            <div v-else class="empty">{{ t("Binary body ({n} B), not editable. Passed on unchanged.", { n: current.size }) }}</div>
          </div>
          <small class="dim">{{ t("Content-Length is adjusted to the body automatically on release.") }}</small>
          <div class="modal-actions">
            <button :title="t('Cut connection')" @click="decide('drop', false)">{{ t("Drop") }}</button>
            <button @click="decide('resume', false)">{{ t("Release unchanged") }}</button>
            <button class="primary" @click="decide('resume', true)">{{ t("Release") }}</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
