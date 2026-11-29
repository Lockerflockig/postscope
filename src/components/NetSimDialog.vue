<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { run, state } from "../state";
import type { NetSimProfile, NetSimStatus } from "../types";

const EMPTY: NetSimProfile = {
  latency_ms: 0, jitter_ms: 0, loss_pct: 0, burst: false, burst_len: 3, dup_pct: 0, reorder_pct: 0, rate_kbit: 0,
  outage_every_min_s: 0, outage_every_max_s: 0, outage_min_s: 0, outage_max_s: 0,
};
const PRESET_LABELS: Record<string, string> = {
  light: "Slightly bad",
  mobile_weak: "Weak mobile",
  train: "Train / dead zone",
  wifi_busy: "Busy Wi-Fi",
};

const p = reactive<NetSimProfile>({ ...EMPTY, ...(state.netsim.draft ?? state.netsim.profile ?? state.netsim.presets.mobile_weak ?? {}) });
const busy = ref(false);
const now = ref(Date.now());
const timer = setInterval(() => (now.value = Date.now()), 500);
onBeforeUnmount(() => clearInterval(timer));
const outageText = computed(() => (state.netsim.outage_left_s > 0 ? t("Outage active ({s} s)", { s: state.netsim.outage_left_s }) : ""));

function preset(name: string) {
  Object.assign(p, EMPTY, state.netsim.presets[name] ?? {});
}

async function start() {
  busy.value = true;
  const r = await run(() => api.put<NetSimStatus>("/api/netsim", { profile: p }));
  if (r) state.netsim = r;
  busy.value = false;
}

async function stop() {
  busy.value = true;
  const r = await run(() => api.del<NetSimStatus>("/api/netsim"));
  if (r) state.netsim = r;
  busy.value = false;
}
</script>

<template>
  <div class="modal-bg" @click.self="state.showNetSim = false">
    <div class="modal wide">
      <h2>{{ t("Packet simulation") }}</h2>
      <p class="dim small-info">
        {{ t("Real network faults at packet level (Linux tc netem): latency, jitter, packet loss, bursts, duplicates, reordering, bandwidth and outages. Only PostScope's own connections are affected, i.e. the test browser's traffic, not the rest of the system. Needs root once per start (password prompt); everything is removed on stop and when PostScope exits.") }}
      </p>

      <div v-if="!state.netsim.available" class="au-warn">
        {{ t("Not available: {what}", { what: state.netsim.missing.join(", ") }) }}
      </div>
      <template v-else>
        <div class="au-bar">
          <span class="dim small-info">{{ t("Presets:") }}</span>
          <button v-for="(_, name) in state.netsim.presets" :key="name" class="small" @click="preset(String(name))">
            {{ t(PRESET_LABELS[name] ?? String(name)) }}
          </button>
        </div>

        <fieldset>
          <legend>{{ t("Connection") }}</legend>
          <div class="au-cfg">
            <label>{{ t("Latency, round trip (ms)") }} <input v-model.number="p.latency_ms" type="number" min="0" /></label>
            <label>{{ t("Jitter ± (ms)") }} <input v-model.number="p.jitter_ms" type="number" min="0" /></label>
            <label>{{ t("Bandwidth per direction (kbit/s, 0 = unlimited)") }} <input v-model.number="p.rate_kbit" type="number" min="0" /></label>
          </div>
        </fieldset>
        <fieldset>
          <legend>{{ t("Packets") }}</legend>
          <div class="au-cfg">
            <label>{{ t("Loss per direction (%)") }} <input v-model.number="p.loss_pct" type="number" min="0" max="100" step="0.1" /></label>
            <label>{{ t("Avg. burst length (packets)") }} <input v-model.number="p.burst_len" type="number" min="1" :disabled="!p.burst" /></label>
            <label>{{ t("Duplicates (%)") }} <input v-model.number="p.dup_pct" type="number" min="0" max="100" step="0.1" /></label>
            <label>{{ t("Reordering (%)") }} <input v-model.number="p.reorder_pct" type="number" min="0" max="100" step="0.1" /></label>
          </div>
          <label class="check"><input v-model="p.burst" type="checkbox" /> {{ t("Losses in bursts (radio-like, Gilbert-Elliott)") }}</label>
          <small class="dim">{{ t("Reordering needs latency > 0.") }}</small>
        </fieldset>
        <fieldset>
          <legend>{{ t("Outages (100 % loss)") }}</legend>
          <div class="au-cfg">
            <label>{{ t("Every min (s), 0 = off") }} <input v-model.number="p.outage_every_min_s" type="number" min="0" /></label>
            <label>{{ t("Every max (s)") }} <input v-model.number="p.outage_every_max_s" type="number" min="0" /></label>
            <label>{{ t("Duration min (s)") }} <input v-model.number="p.outage_min_s" type="number" min="0" /></label>
            <label>{{ t("Duration max (s)") }} <input v-model.number="p.outage_max_s" type="number" min="0" /></label>
          </div>
        </fieldset>

        <div class="au-bar">
          <span v-if="state.netsim.running" class="badge chg">
            {{ t("Active") }}<template v-if="state.netsim.interfaces.length"> · {{ state.netsim.interfaces.join(", ") }}</template>
            <template v-if="state.netsim.mode"> · {{ state.netsim.mode }}</template>
          </span>
          <span v-if="outageText" class="badge warn">⚡ {{ outageText }}</span>
          <span v-if="state.netsim.starting" class="dim">{{ t("Waiting for the password prompt …") }}</span>
          <span v-if="state.netsim.error" class="st-err small-info">{{ state.netsim.error }}</span>
        </div>
      </template>

      <div class="modal-actions">
        <button @click="state.showNetSim = false">{{ t("Close") }}</button>
        <button v-if="state.netsim.running" :disabled="busy" @click="stop">■ {{ t("Stop") }}</button>
        <button v-if="state.netsim.available" class="primary" :disabled="busy || state.netsim.starting" @click="start">
          {{ state.netsim.running ? t("Apply changes") : "▶ " + t("Start (root)") }}
        </button>
      </div>
    </div>
  </div>
</template>
