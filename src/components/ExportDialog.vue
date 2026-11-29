<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { run, state, toast, visibleFlows } from "../state";
import { saveBytes } from "../util/save";

type Scope = "visible" | "session" | "selected";
type Format = "html" | "md" | "json" | "har";

const session = computed(() => state.sessions.find((s) => s.id === state.viewSessionId));
const filtered = computed(() => visibleFlows.value.length !== state.flows.length);
const scope = ref<Scope>(filtered.value ? "visible" : "session");
const format = ref<Format>("html");
const title = ref(session.value?.name ?? t("PostScope report"));
const comment = ref("");
const mask = ref(true);
const fields = reactive({
  req_headers: true,
  req_body: true,
  resp_headers: true,
  resp_body: true,
  timings: true,
  diff_prev: true,
  rules: true,
  comments: true,
});
const FIELD_LABELS: [keyof typeof fields, string][] = [
  ["req_headers", "Request headers"],
  ["req_body", "Request body / message"],
  ["resp_headers", "Response headers"],
  ["resp_body", "Response body"],
  ["timings", "Times and sizes"],
  ["diff_prev", "Changes to the previous request"],
  ["rules", "Rules that applied"],
  ["comments", "Comments"],
];
const FORMATS: { value: Format; label: string; hint: string }[] = [
  { value: "html", label: "HTML", hint: "One file, images embedded, ready to print. PDF: open in a browser → Print → Save as PDF." },
  { value: "md", label: "Markdown", hint: "For tickets and wikis. Bodies as code blocks, headers as tables." },
  { value: "json", label: "JSON", hint: "Structured, for further processing." },
  { value: "har", label: "HAR", hint: "HAR 1.2 for browser DevTools and other tools (raw requests and responses, no report text)." },
];

const ids = computed<number[]>(() => {
  if (scope.value === "selected") return state.selectedId !== null ? [state.selectedId] : [];
  return (scope.value === "visible" ? visibleFlows.value : state.flows).map((f) => f.id);
});
const busy = ref(false);

function fileName(): string {
  const base = (title.value || "postscope-report").replace(/[\\/:*?"<>|]+/g, "_").trim().slice(0, 80) || "postscope-report";
  return `${base}.${format.value}`;
}

async function doExport() {
  if (!ids.value.length) {
    toast(t("No requests selected"), "error");
    return;
  }
  busy.value = true;
  await run(async () => {
    const bytes = await api.postBytes("/api/export", {
      flow_ids: ids.value,
      format: format.value,
      title: title.value,
      comment: comment.value,
      fields,
      mask: mask.value,
    });
    const mime = { html: "text/html", md: "text/markdown", json: "application/json", har: "application/json" }[format.value];
    const saved = await saveBytes(bytes, fileName(), mime);
    toast(saved ? t("Export saved: {path}", { path: saved }) : t("Export created ({n} requests)", { n: ids.value.length }));
    if (saved || !("__TAURI_INTERNALS__" in window)) state.showExport = false;
  });
  busy.value = false;
}
</script>

<template>
  <div class="modal-bg" @click.self="state.showExport = false">
    <div class="modal">
      <h2>{{ t("Export") }}</h2>

      <fieldset>
        <legend>{{ t("What") }}</legend>
        <label class="check"><input v-model="scope" type="radio" value="visible" />
          {{ t("Shown requests ({n})", { n: visibleFlows.length }) }}{{ filtered ? " – " + t("with the current filter/search") : "" }}</label>
        <label class="check"><input v-model="scope" type="radio" value="session" /> {{ t("Whole session \"{name}\" ({n})", { name: session?.name ?? "", n: state.flows.length }) }}</label>
        <label class="check"><input v-model="scope" type="radio" value="selected" :disabled="state.selectedId === null" />
          {{ t("Only the selected request") }}{{ state.selectedId !== null ? ` (#${state.selectedId})` : " (" + t("none selected") + ")" }}</label>
      </fieldset>

      <fieldset>
        <legend>{{ t("Content") }}</legend>
        <div class="export-grid">
          <label v-for="[key, label] in FIELD_LABELS" :key="key" class="check"><input v-model="fields[key]" type="checkbox" /> {{ t(label) }}</label>
        </div>
        <label class="check"><input v-model="mask" type="checkbox" /> {{ t("Mask sensitive headers") }} ({{ state.settings?.ui.mask_list.join(", ") }})</label>
      </fieldset>

      <fieldset>
        <legend>{{ t("Report") }}</legend>
        <div class="field"><span>{{ t("Title") }}</span><input v-model="title" /></div>
        <div class="field"><span>{{ t("Introduction / comment on the report") }}</span><textarea v-model="comment" rows="3" /></div>
      </fieldset>

      <fieldset>
        <legend>Format</legend>
        <div class="chips">
          <label v-for="f in FORMATS" :key="f.value" class="chip" :class="{ on: format === f.value }">
            <input v-model="format" type="radio" :value="f.value" />{{ f.label }}
          </label>
        </div>
        <small class="dim">{{ t(FORMATS.find((f) => f.value === format)?.hint ?? "") }}</small>
      </fieldset>

      <div class="modal-actions">
        <button @click="state.showExport = false">{{ t("Cancel") }}</button>
        <button class="primary" :disabled="busy || !ids.length" @click="doExport">
          {{ busy ? t("Creating …") : t("Export ({n})", { n: ids.length }) }}
        </button>
      </div>
    </div>
  </div>
</template>
