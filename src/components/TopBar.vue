<script setup lang="ts">
import { computed, ref } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { askConfirm, askText, loadFlows, loadSessions, run, state, toast, viewSession } from "../state";
import type { SequenceStatus, ThrottleStatus } from "../types";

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
  const name = await askText(t("Session name"), s.name);
  if (name && name !== s.name) await run(() => api.patch(`/api/sessions/${s.id}`, { name }));
}

async function clearSession() {
  if (!(await askConfirm(t("Delete all requests of this session?")))) return;
  await run(async () => {
    await api.del(`/api/sessions/${state.viewSessionId}/flows`);
    await loadFlows();
  });
}

async function deleteSession() {
  if (!(await askConfirm(t("Delete the whole session?")))) return;
  await run(() => api.del(`/api/sessions/${state.viewSessionId}`));
}

const harInput = ref<HTMLInputElement | null>(null);
async function importHar(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  await run(async () => {
    let har: unknown;
    try {
      har = JSON.parse(await file.text());
    } catch {
      throw new Error(t("Not a HAR file (log.entries missing)"));
    }
    const r = await api.post<{ session_id: number; count: number }>("/api/sessions/import-har", {
      name: file.name.replace(/\.har$/i, ""),
      har,
    });
    await loadSessions();
    await viewSession(r.session_id);
    toast(t("Imported {n} entries into a new session", { n: r.count }));
  });
}

// ---------- scenario sequence ----------
const seqTitle = computed(() => {
  const s = state.sequence;
  const it = s.items[s.index];
  const notes = s.notes[String(s.index)] ?? [];
  return [it?.note, ...notes, s.error].filter(Boolean).join("\n\n");
});
async function seqNext() {
  const r = await run(() => api.post<SequenceStatus>("/api/sequence/next", {}));
  if (r) state.sequence = r;
}
async function seqStop() {
  const r = await run(() => api.post<SequenceStatus>("/api/sequence/stop", {}));
  if (r) state.sequence = r;
}

async function toggleCapture() {
  const r = await run(() => api.post<{ enabled: boolean }>("/api/capture/toggle"));
  if (r && state.settings) state.settings.capture.enabled = r.enabled;
}

// packet mode: the presets run as packet simulation (Linux, any browser)
const packetMode = computed(() => !!state.settings?.throttle.packet_level && state.netsim.available);
const customLabel = computed(() => {
  const c = state.settings?.throttle;
  if (!c) return "";
  return `${c.latency_ms} ms, ↓${c.down_kbs || "∞"} ↑${c.up_kbs || "∞"} KB/s`;
});
const throttleTitle = computed(() => {
  const s = state.throttle;
  if (s.error) return s.error;
  if (s.notice) return s.notice;
  if (s.backend === "netem") return t("Network preset runs as packet simulation (tc netem)");
  if (packetMode.value) return t("Network presets as packet simulation (tc netem): every browser, asks for the root password once.");
  if (s.preset === "off") return t("Network throttling in the Chromium test browser (via DevTools). Loads progressively, like in DevTools.");
  return t("Throttling active in {n} tab(s)", { n: s.tabs });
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
      t("Test automation: only for testing your own or permitted sites. Get the site operator's permission first. Automated access can violate terms of use."),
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
    toast(t("{kind} started ({exe}).", { kind: r.kind, exe: r.exe }) + " " + (r.cert_message ?? ""));
    if (r.hint) toast(r.hint, "info", 20000);
  }
}

function fmtSession(id: number, name: string, count: number) {
  return `${id === state.currentSessionId ? "● " : ""}${name} (${count})`;
}

const automationLabel = computed(() =>
  state.automation.mode === "recording" ? t("● Recording test") : state.automation.mode === "running" ? t("▶ Test running") : t("Automation"),
);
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
      <button :title="t('Start a new session (becomes active)')" @click="newSession">＋ {{ t("Session") }}</button>
      <button v-if="!viewingCurrent" :title="t('Use this session for new requests')" @click="activate">{{ t("Activate") }}</button>
      <button :title="t('Rename')" @click="renameSession">✎</button>
      <button :title="t('Delete the requests of this session')" @click="clearSession">{{ t("Clear") }}</button>
      <button :title="t('Delete session')" @click="deleteSession">🗑</button>
      <button :title="t('Import a HAR file (e.g. from browser DevTools) as a new session')" @click="harInput?.click()">⤓ HAR</button>
      <input ref="harInput" type="file" accept=".har,application/json" hidden @change="importHar" />
    </div>

    <input id="ps-search" v-model="state.search" class="search" @keydown.esc="state.search = ''; ($event.target as HTMLInputElement).blur()" :placeholder="t('Search: path, host, status, #ID, */find/*/userdata, re:…')"
      :title="t('Text = contains; with * or ? = glob on host+path/URL/path; re: = regular expression')" />
    <button class="ft-toggle" :class="{ on: state.fullText, err: !!state.ftError }"
      :title="state.ftError || t('Also search request/response bodies and headers (text or re:…)')"
      @click="state.fullText = !state.fullText">{{ t("Bodies") }}<template v-if="state.fullText && state.search.trim()"> · {{ state.ftHits.size }}</template></button>

    <div class="group right">
      <span class="pill" :class="state.wsOpen && state.status?.proxy_running ? 'ok' : 'bad'"
        :title="state.status?.proxy_error || ''">
        Proxy 127.0.0.1:{{ state.settings?.proxy_port }}<template v-if="state.settings?.upstream_proxy"> → {{ t("via {proxy}", { proxy: state.settings.upstream_proxy.replace(/^https?:\/\//, "") }) }}</template>
      </span>
      <button :class="state.settings?.capture.enabled ? 'rec' : ''" @click="toggleCapture">
        {{ state.settings?.capture.enabled ? t("● Capturing") : t("❚❚ Paused") }}
      </button>
      <button @click="launchBrowser">{{ t("Launch browser") }}</button>
      <span v-if="state.settings?.browser.mode === 'direct'" class="pill" :class="state.status?.direct?.connected ? 'ok' : ''"
        :title="state.status?.direct?.connected ? t('Direct mode: the browser connects without proxy, recorded through DevTools. Rules have no effect on it.') : t('Direct mode: no browser started in direct mode is connected yet.')">{{ t("direct") }}</span>
      <button :title="t('Keyboard shortcuts')" @click="state.showShortcuts = true">⌨</button>
      <select v-if="state.settings?.browser.kind === 'chromium' || packetMode" class="throttle" :class="{ on: state.throttle.preset !== 'off', err: !!state.throttle.error || !!state.throttle.notice }"
        :value="state.throttle.preset" :title="throttleTitle" @change="setThrottle(($event.target as HTMLSelectElement).value)">
        <option value="off">{{ t("Network: normal") }}</option>
        <option value="fast3g">{{ t("Network: Fast 3G") }}</option>
        <option value="slow3g">{{ t("Network: Slow 3G") }}</option>
        <option value="offline">{{ t("Network: offline") }}</option>
        <option value="custom">{{ t("Network: custom ({label})", { label: customLabel }) }}</option>
      </select>
      <span v-if="state.throttle.offline_s" class="pill bad" :title="t('A rule put the test browser offline (flight mode); it comes back by itself.')">✈ {{ t("offline") }}</span>
      <button :title="t('Packet simulation: latency, loss, outages at packet level (Linux)')" :class="{ on: state.netsim.running }"
        @click="state.showNetSim = true">{{ state.netsim.running ? (state.netsim.outage_left_s > 0 ? "⚡ " : "≋ ") + t("Packet sim") : t("Packet sim") }}</button>
      <button v-if="state.intercepts.length" class="held" :title="t('Edit held requests/responses')" @click="state.showIntercepts = true">
        ⏸ {{ t("{n} held", { n: state.intercepts.length }) }}
      </button>
      <button :title="t('Rules: block, own response, delay, failures, truncate')" :class="{ on: activeRules }" @click="state.showRules = true">
        {{ t("Rules") }}{{ activeRules ? ` (${activeRules})` : "" }}
      </button>
      <button :title="t('Record tests and replay them repeatedly (Chromium)')" :class="{ on: state.automation.mode !== 'idle' }"
        @click="openAutomation">{{ automationLabel }}</button>
      <button :title="t('Export a report as HTML, Markdown or JSON')" @click="state.showExport = true">{{ t("Export") }}</button>
      <button :title="t('Export or import a scenario (rules, settings, simulation profiles, tests)')" @click="state.scenarioTab = state.sequence.running ? 'sequence' : state.scenarioTab; state.showScenario = true">⇅ {{ t("Scenario") }}</button>
      <span v-if="state.sequence.running" class="seq-bar" :title="seqTitle">
        <span class="seq-pos">{{ state.sequence.busy ? "…" : "▶" }} {{ state.sequence.index + 1 }}/{{ state.sequence.items.length }}</span>
        <span class="seq-cur">{{ state.sequence.items[state.sequence.index]?.name }}</span>
        <span v-if="state.sequence.auto" class="dim">{{ t("auto") }}</span>
        <button v-else class="small" :disabled="state.sequence.busy" @click="seqNext">{{ state.sequence.index + 1 < state.sequence.items.length ? t("Next ▸") : t("Finish") }}</button>
        <button class="small" :title="t('Stop sequence (restores your rules and session)')" @click="seqStop">■</button>
      </span>
      <button :title="t('Settings')" @click="state.showSettings = true">⚙</button>
    </div>
  </header>
</template>
