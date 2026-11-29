<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { api } from "../api";
import { run, state, toast, visibleFlows } from "../state";
import { saveBytes } from "../util/save";

type Scope = "visible" | "session" | "selected";
type Format = "html" | "md" | "json";

const session = computed(() => state.sessions.find((s) => s.id === state.viewSessionId));
const filtered = computed(() => visibleFlows.value.length !== state.flows.length);
const scope = ref<Scope>(filtered.value ? "visible" : "session");
const format = ref<Format>("html");
const title = ref(session.value?.name ?? "PostScope-Bericht");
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
  ["req_headers", "Request-Header"],
  ["req_body", "Request-Body / Nachricht"],
  ["resp_headers", "Response-Header"],
  ["resp_body", "Response-Body"],
  ["timings", "Zeiten und Größen"],
  ["diff_prev", "Änderungen zum Vorgänger"],
  ["rules", "Gegriffene Regeln"],
  ["comments", "Kommentare"],
];
const FORMATS: { value: Format; label: string; hint: string }[] = [
  { value: "html", label: "HTML", hint: "Eine Datei, Bilder eingebettet, druckfertig. PDF: im Browser öffnen → Drucken → Als PDF speichern." },
  { value: "md", label: "Markdown", hint: "Für Tickets und Wikis. Bodies als Codeblöcke, Header als Tabellen." },
  { value: "json", label: "JSON", hint: "Strukturiert, zur Weiterverarbeitung." },
];

const ids = computed<number[]>(() => {
  if (scope.value === "selected") return state.selectedId !== null ? [state.selectedId] : [];
  return (scope.value === "visible" ? visibleFlows.value : state.flows).map((f) => f.id);
});
const busy = ref(false);

function fileName(): string {
  const base = (title.value || "postscope-bericht").replace(/[\\/:*?"<>|]+/g, "_").trim().slice(0, 80) || "postscope-bericht";
  return `${base}.${format.value}`;
}

async function doExport() {
  if (!ids.value.length) {
    toast("Keine Requests ausgewählt", "error");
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
    const mime = { html: "text/html", md: "text/markdown", json: "application/json" }[format.value];
    const saved = await saveBytes(bytes, fileName(), mime);
    toast(saved ? `Export gespeichert: ${saved}` : `Export erstellt (${ids.value.length} Requests)`);
    if (saved || !("__TAURI_INTERNALS__" in window)) state.showExport = false;
  });
  busy.value = false;
}
</script>

<template>
  <div class="modal-bg" @click.self="state.showExport = false">
    <div class="modal">
      <h2>Export</h2>

      <fieldset>
        <legend>Was</legend>
        <label class="check"><input v-model="scope" type="radio" value="visible" />
          Angezeigte Requests ({{ visibleFlows.length }}){{ filtered ? " – mit aktuellem Filter/Suche" : "" }}</label>
        <label class="check"><input v-model="scope" type="radio" value="session" /> Ganze Session „{{ session?.name }}“ ({{ state.flows.length }})</label>
        <label class="check"><input v-model="scope" type="radio" value="selected" :disabled="state.selectedId === null" />
          Nur ausgewählter Request{{ state.selectedId !== null ? ` (#${state.selectedId})` : " (keiner ausgewählt)" }}</label>
      </fieldset>

      <fieldset>
        <legend>Inhalt</legend>
        <div class="export-grid">
          <label v-for="[key, label] in FIELD_LABELS" :key="key" class="check"><input v-model="fields[key]" type="checkbox" /> {{ label }}</label>
        </div>
        <label class="check"><input v-model="mask" type="checkbox" /> Sensible Header maskieren ({{ state.settings?.ui.mask_list.join(", ") }})</label>
      </fieldset>

      <fieldset>
        <legend>Bericht</legend>
        <div class="field"><span>Titel</span><input v-model="title" /></div>
        <div class="field"><span>Einleitung / Kommentar zum Bericht</span><textarea v-model="comment" rows="3" /></div>
      </fieldset>

      <fieldset>
        <legend>Format</legend>
        <div class="chips">
          <label v-for="f in FORMATS" :key="f.value" class="chip" :class="{ on: format === f.value }">
            <input v-model="format" type="radio" :value="f.value" />{{ f.label }}
          </label>
        </div>
        <small class="dim">{{ FORMATS.find((f) => f.value === format)?.hint }}</small>
      </fieldset>

      <div class="modal-actions">
        <button @click="state.showExport = false">Abbrechen</button>
        <button class="primary" :disabled="busy || !ids.length" @click="doExport">
          {{ busy ? "Erstelle …" : `Exportieren (${ids.length})` }}
        </button>
      </div>
    </div>
  </div>
</template>
