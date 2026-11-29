<script setup lang="ts">
import { computed } from "vue";
import { api } from "../api";
import { askConfirm, askText, loadFlows, loadSessions, run, state, toast, viewSession } from "../state";
import type { ThrottleStatus } from "../types";

const viewingCurrent = computed(() => state.viewSessionId === state.currentSessionId);
const activeRules = computed(() => state.rules.filter((r) => r.enabled).length);

async function newSession() {
  await run(async () => {
    await api.post("/api/sessions", {});
    await loadSessions();
    await viewSession(state.currentSessionId);
  });
}

async function activate() {
  await run(async () => {
    await api.post(`/api/sessions/${state.viewSessionId}/activate`);
    await loadSessions();
  });
}

async function renameSession() {
  const s = state.sessions.find((x) => x.id === state.viewSessionId);
  if (!s) return;
  const name = await askText("Session-Name", s.name);
  if (name && name !== s.name) await run(() => api.patch(`/api/sessions/${s.id}`, { name }));
}

async function clearSession() {
  if (!(await askConfirm("Alle Requests dieser Session löschen?"))) return;
  await run(async () => {
    await api.del(`/api/sessions/${state.viewSessionId}/flows`);
    await loadFlows();
  });
}

async function deleteSession() {
  if (!(await askConfirm("Session komplett löschen?"))) return;
  await run(() => api.del(`/api/sessions/${state.viewSessionId}`));
}

async function toggleCapture() {
  const r = await run(() => api.post<{ enabled: boolean }>("/api/capture/toggle"));
  if (r && state.settings) state.settings.capture.enabled = r.enabled;
}

const customLabel = computed(() => {
  const t = state.settings?.throttle;
  return t ? `${t.latency_ms} ms, ↓${t.down_kbs || "∞"} ↑${t.up_kbs || "∞"} KB/s` : "";
});
const throttleTitle = computed(() => {
  const t = state.throttle;
  if (t.error) return t.error;
  if (t.preset === "off") return "Netzwerk-Drosselung im Chromium-Testbrowser (über DevTools). Wirkt progressiv wie in den DevTools.";
  return `Drosselung aktiv in ${t.tabs} Tab(s)`;
});

async function setThrottle(preset: string) {
  const r = await run(() => api.put<ThrottleStatus>("/api/throttle", { preset }));
  if (r) {
    state.throttle = r;
    if (r.error) toast(r.error, "error", 10000);
  }
}

const AUTOMATION_ACK = "postscope.automationAck";
async function openAutomation() {
  if (!localStorage.getItem(AUTOMATION_ACK)) {
    const ok = await askConfirm(
      "Test-Automation: nur zum Testen eigener oder freigegebener Seiten. Vorher die Erlaubnis des Seitenbetreibers einholen. " +
        "Automatisierte Zugriffe können gegen Nutzungsbedingungen verstoßen.",
    );
    if (!ok) return;
    localStorage.setItem(AUTOMATION_ACK, "1");
  }
  state.showAutomation = true;
}

async function launchBrowser() {
  const r = await run(() =>
    api.post<{ kind: string; exe: string; hint?: string; cert_message?: string }>("/api/browser/launch"),
  );
  if (r) {
    toast(`${r.kind} gestartet (${r.exe}). ${r.cert_message ?? ""}`);
    if (r.hint) toast(r.hint, "info", 20000);
  }
}

function fmtSession(id: number, name: string, count: number) {
  return `${id === state.currentSessionId ? "● " : ""}${name} (${count})`;
}
</script>

<template>
  <header class="topbar">
    <div class="brand">PostScope</div>

    <div class="group">
      <select :value="state.viewSessionId" @change="viewSession(Number(($event.target as HTMLSelectElement).value))">
        <option v-for="s in state.sessions" :key="s.id" :value="s.id">
          {{ fmtSession(s.id, s.name, s.flow_count) }}
        </option>
      </select>
      <button title="Neue Session starten (wird aktiv)" @click="newSession">＋ Session</button>
      <button v-if="!viewingCurrent" title="Diese Session für neue Requests verwenden" @click="activate">Aktivieren</button>
      <button title="Umbenennen" @click="renameSession">✎</button>
      <button title="Requests dieser Session löschen" @click="clearSession">Leeren</button>
      <button title="Session löschen" @click="deleteSession">🗑</button>
    </div>

    <input v-model="state.search" class="search" placeholder="Suche: Pfad, Host, Status, #ID, */find/*/userdata, re:…" title="Text = enthält; mit * oder ? = Glob auf Host+Pfad/URL/Pfad; re: = regulärer Ausdruck" />

    <div class="group right">
      <span class="pill" :class="state.wsOpen && state.status?.proxy_running ? 'ok' : 'bad'"
        :title="state.status?.proxy_error || ''">
        Proxy 127.0.0.1:{{ state.settings?.proxy_port }}
      </span>
      <button :class="state.settings?.capture.enabled ? 'rec' : ''" @click="toggleCapture">
        {{ state.settings?.capture.enabled ? "● Aufnahme" : "❚❚ Pausiert" }}
      </button>
      <button @click="launchBrowser">Browser starten</button>
      <select v-if="state.settings?.browser.kind === 'chromium'" class="throttle" :class="{ on: state.throttle.preset !== 'off', err: !!state.throttle.error }"
        :value="state.throttle.preset" :title="throttleTitle" @change="setThrottle(($event.target as HTMLSelectElement).value)">
        <option value="off">Netz: normal</option>
        <option value="fast3g">Netz: Fast 3G</option>
        <option value="slow3g">Netz: Slow 3G</option>
        <option value="offline">Netz: offline</option>
        <option value="custom">Netz: eigene ({{ customLabel }})</option>
      </select>
      <button v-if="state.intercepts.length" class="held" title="Angehaltene Requests/Responses bearbeiten" @click="state.showIntercepts = true">⏸ {{ state.intercepts.length }} angehalten</button>
      <button title="Regeln: blockieren, eigene Antwort, verzögern, Ausfälle, kürzen" :class="{ on: activeRules }" @click="state.showRules = true">Regeln{{ activeRules ? ` (${activeRules})` : "" }}</button>
      <button title="Tests aufnehmen und wiederholt abspielen (Chromium)" :class="{ on: state.automation.mode !== 'idle' }"
        @click="openAutomation">{{ state.automation.mode === "recording" ? "● Aufnahme" : state.automation.mode === "running" ? "▶ Test läuft" : "Automation" }}</button>
      <button title="Bericht als HTML, Markdown oder JSON exportieren" @click="state.showExport = true">Export</button>
      <button title="Einstellungen" @click="state.showSettings = true">⚙</button>
    </div>
  </header>
</template>
