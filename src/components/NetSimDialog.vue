<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { run, state } from "../state";
import type { NetSimDns, NetSimHost, NetSimProfile, NetSimStatus } from "../types";

const EMPTY: NetSimProfile = {
  latency_ms: 0, jitter_ms: 0, loss_pct: 0, burst: false, burst_len: 3, dup_pct: 0, reorder_pct: 0, rate_kbit: 0,
  rate_up_kbit: 0, keep_order: true, slot_ms: 0, buffer_ms: 1000, vary_pct: 0, vary_every_s: 1, trace: null,
  outage_every_min_s: 0, outage_every_max_s: 0, outage_min_s: 0, outage_max_s: 0, outage_longtail: false,
  wake_idle_s: 0, wake_ms: 0, hosts: [], dns: null,
};
const DNS_EMPTY: NetSimDns = { delay_ms: 0, jitter_ms: 0, fail_pct: 0, fail_mode: "nxdomain", ttl_s: 0, hosts: [] };
const MAX_HOSTS = 4;
const PRESET_LABELS: Record<string, string> = {
  light: "Slightly bad",
  mobile_weak: "Weak mobile",
  train: "Train / dead zone",
  wifi_busy: "Busy Wi-Fi",
};

const initial: Partial<NetSimProfile> = state.netsim.draft ?? state.netsim.profile ?? state.netsim.presets.mobile_weak ?? {};
// profiles from before separate rates: upload = download
const p = reactive<NetSimProfile>({ ...EMPTY, rate_up_kbit: initial.rate_kbit ?? 0, ...initial });
// the form always has the DNS fields; all zero = off (the core then gets null)
p.dns = { ...DNS_EMPTY, ...(p.dns ?? {}) };
const busy = ref(false);
const now = ref(Date.now());
const timer = setInterval(() => (now.value = Date.now()), 500);
onBeforeUnmount(() => clearInterval(timer));
const outageText = computed(() => (state.netsim.outage_left_s > 0 ? t("Outage active ({s} s)", { s: state.netsim.outage_left_s }) : ""));

function preset(name: string) {
  const pr = state.netsim.presets[name] ?? {};
  // host entries and DNS faults belong to the app under test, not to the network preset
  const { hosts, dns } = p;
  Object.assign(p, EMPTY, { rate_up_kbit: pr.rate_kbit ?? 0 }, pr);
  p.hosts = hosts;
  p.dns = dns;
}

// ---------- single hosts ----------
function addHost() {
  if (p.hosts.length >= MAX_HOSTS) return;
  const h: NetSimHost = { pattern: "", latency_ms: 600, jitter_ms: 0, loss_pct: 0, rate_kbit: 200, rate_up_kbit: 100 };
  p.hosts = [...p.hosts, h];
}

function removeHost(i: number) {
  p.hosts = p.hosts.filter((_, j) => j !== i);
}

// ---------- DNS faults ----------
const dns = computed(() => p.dns ?? DNS_EMPTY);
const dnsPatterns = computed({
  get: () => dns.value.hosts.join("\n"),
  set: (v: string) => {
    if (p.dns) p.dns.hosts = v.split(/[\n,]/).map((x) => x.trim()).filter(Boolean);
  },
});
const dnsOn = computed(() => !!(dns.value.delay_ms || dns.value.jitter_ms || dns.value.fail_pct || dns.value.ttl_s));
const dnsUnsupported = computed(() => state.netsim.running && !!state.netsim.profile?.dns && state.netsim.dns?.active === false);
const dnsBypass = computed(() => state.netsim.running && !!state.netsim.dns?.active && !!state.netsim.dns?.bypass);

const hostsUnsupported = computed(() => state.netsim.running && state.netsim.mode.includes("hosts: no") && p.hosts.length > 0);

// ---------- recorded traces ----------
// CSV: one line per step "down_kbit, up_kbit, rtt_ms, loss_pct" (empty = keep the profile value).
// Mahimahi (cellular traces of the Mahimahi project): one line per delivery opportunity of a
// 1500-byte packet, as milliseconds since the start; converted into kbit/s per step.
const traceStep = ref(p.trace?.step_ms ?? 100);
const traceRaw = reactive<{ down: string; up: string; name: string }>({ down: "", up: "", name: "" });
const traceError = ref("");

function isMahimahi(lines: string[]): boolean {
  let last = -1;
  for (const l of lines) {
    if (!/^\d+$/.test(l)) return false;
    const v = Number(l);
    if (v < last) return false;
    last = v;
  }
  return lines.length > 0;
}

function mahimahiRates(lines: string[], step: number): number[] {
  const counts: number[] = [];
  for (const l of lines) {
    const i = Math.floor(Number(l) / step);
    counts[i] = (counts[i] ?? 0) + 1;
  }
  return Array.from(counts, (c) => Math.round(((c ?? 0) * 1500 * 8) / step)); // bits per ms = kbit/s
}

function buildTrace() {
  traceError.value = "";
  const step = Math.min(10000, Math.max(50, Number(traceStep.value) || 100));
  const lines = (text: string) => text.split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith("#"));
  const down = lines(traceRaw.down);
  if (!down.length) return;
  let points: number[][];
  if (isMahimahi(down)) {
    const d = mahimahiRates(down, step);
    const upLines = lines(traceRaw.up);
    const u = upLines.length && isMahimahi(upLines) ? mahimahiRates(upLines, step) : [];
    const n = Math.max(d.length, u.length);
    points = Array.from({ length: n }, (_, i) => [d[i] ?? 0, u.length ? u[i] ?? 0 : -1, -1, -1]);
  } else {
    points = [];
    for (const l of down) {
      const cols = l.split(/[,;\t ]+/);
      if (cols[0] !== "" && isNaN(Number(cols[0]))) continue; // header
      points.push([0, 1, 2, 3].map((i) => (cols[i] === undefined || cols[i] === "" || isNaN(Number(cols[i])) ? -1 : Number(cols[i]))));
    }
  }
  if (!points.length) {
    traceError.value = t("No usable lines in the file.");
    return;
  }
  if (points.length > 36000) {
    points = points.slice(0, 36000);
    traceError.value = t("Only the first 36000 steps are used.");
  }
  p.trace = { step_ms: step, points };
}

async function loadTrace(ev: Event, which: "down" | "up") {
  const f = (ev.target as HTMLInputElement).files?.[0];
  if (!f) return;
  if (f.size > 20 * 1024 * 1024) {
    traceError.value = t("File too large (max. 20 MB).");
    return;
  }
  traceRaw[which] = await f.text();
  if (which === "down") traceRaw.name = f.name;
  buildTrace();
}

function clearTrace() {
  p.trace = null;
  traceRaw.down = traceRaw.up = traceRaw.name = "";
  traceError.value = "";
}

const traceInfo = computed(() => {
  const tr = p.trace;
  if (!tr) return "";
  return t("{n} steps of {ms} ms = {s} s, repeated", { n: tr.points.length, ms: tr.step_ms, s: Math.round((tr.points.length * tr.step_ms) / 1000) });
});

async function start() {
  busy.value = true;
  const r = await run(() => api.put<NetSimStatus>("/api/netsim", { profile: { ...p, dns: dnsOn.value ? p.dns : null } }));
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
            <label>{{ t("Download (kbit/s, 0 = unlimited)") }} <input v-model.number="p.rate_kbit" type="number" min="0" /></label>
            <label>{{ t("Upload (kbit/s, 0 = unlimited)") }} <input v-model.number="p.rate_up_kbit" type="number" min="0" /></label>
            <label>{{ t("Buffer (ms of data, 0 = unlimited)") }} <input v-model.number="p.buffer_ms" type="number" min="0" /></label>
            <label>{{ t("Bursts every (ms, 0 = off)") }} <input v-model.number="p.slot_ms" type="number" min="0" /></label>
          </div>
          <label class="check"><input v-model="p.keep_order" type="checkbox" /> {{ t("Jitter keeps the packet order (like a real link)") }}</label>
          <small class="dim">{{ t("Buffer: queue in front of the bottleneck, as time at the bandwidth; full = packets are dropped, otherwise the delay grows (bufferbloat). Bursts: packets leave in groups like on Wi-Fi/LTE.") }}</small>
        </fieldset>
        <fieldset>
          <legend>{{ t("Changes over time") }}</legend>
          <div class="au-cfg">
            <label>{{ t("Drift of bandwidth and latency (± %)") }} <input v-model.number="p.vary_pct" type="number" min="0" max="90" /></label>
            <label>{{ t("New values every (s)") }} <input v-model.number="p.vary_every_s" type="number" min="0.1" step="0.1" :disabled="!p.vary_pct" /></label>
          </div>
          <div class="au-cfg">
            <label>{{ t("Trace (CSV or Mahimahi download)") }} <input type="file" accept=".csv,.txt,.down,.up,*" @change="loadTrace($event, 'down')" /></label>
            <label>{{ t("Mahimahi upload (optional)") }} <input type="file" :disabled="!traceRaw.down" @change="loadTrace($event, 'up')" /></label>
            <label>{{ t("Step (ms)") }} <input v-model.number="traceStep" type="number" min="50" max="10000" @change="buildTrace" /></label>
          </div>
          <div v-if="p.trace" class="au-bar">
            <span class="badge chg">{{ traceRaw.name || t("Trace") }} · {{ traceInfo }}</span>
            <button class="small" @click="clearTrace">{{ t("Remove trace") }}</button>
          </div>
          <span v-if="traceError" class="st-err small-info">{{ traceError }}</span>
          <small class="dim">{{ t("CSV: one line per step \"download kbit/s, upload kbit/s, round trip ms, loss %\" (empty = profile value). Mahimahi: cellular traces with one line per packet opportunity. The trace runs in a loop; drift applies on top of it.") }}</small>
          <div v-if="state.netsim.running && state.netsim.current" class="au-bar">
            <span class="badge">{{ t("Now") }}: ↓{{ state.netsim.current.rate_kbit || "∞" }} ↑{{ state.netsim.current.rate_up_kbit || "∞" }} kbit/s · {{ state.netsim.current.latency_ms }} ms · {{ state.netsim.current.loss_pct }} %</span>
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
          <label class="check"><input v-model="p.outage_longtail" type="checkbox" /> {{ t("Durations with a long tail (mostly short, now and then close to the maximum)") }}</label>
        </fieldset>
        <fieldset>
          <legend>{{ t("Radio wake-up") }}</legend>
          <div class="au-cfg">
            <label>{{ t("After idle (s), 0 = off") }} <input v-model.number="p.wake_idle_s" type="number" min="0" step="0.5" /></label>
            <label>{{ t("Wake-up delay (ms)") }} <input v-model.number="p.wake_ms" type="number" min="0" step="100" /></label>
          </div>
          <small class="dim">{{ t("A mobile radio goes to sleep after a few seconds without traffic; the first packets afterwards wait until it is connected again (typically 0.1–2 s). Detected from the real packets, so it also hits a server push or WebSocket message after a pause.") }}</small>
        </fieldset>
        <fieldset>
          <legend>{{ t("Single hosts") }}</legend>
          <div v-for="(h, i) in p.hosts" :key="i" class="ns-host">
            <label>{{ t("Host") }} <input v-model.trim="h.pattern" class="mono" placeholder="api.example.com" /></label>
            <label>{{ t("Round trip (ms)") }} <input v-model.number="h.latency_ms" type="number" min="0" /></label>
            <label>{{ t("Jitter (ms)") }} <input v-model.number="h.jitter_ms" type="number" min="0" /></label>
            <label>{{ t("Loss (%)") }} <input v-model.number="h.loss_pct" type="number" min="0" max="100" step="0.1" /></label>
            <label>↓ kbit/s <input v-model.number="h.rate_kbit" type="number" min="0" /></label>
            <label>↑ kbit/s <input v-model.number="h.rate_up_kbit" type="number" min="0" /></label>
            <button class="small" :title="t('Remove')" @click="removeHost(i)">✕</button>
          </div>
          <button v-if="p.hosts.length < 4" class="small" @click="addHost">＋ {{ t("Host") }}</button>
          <small class="dim">{{ t("Traffic to these hosts gets their own values instead of the general ones (bandwidth 0 = unlimited); outages, buffer, bursts and the radio wake-up still apply. * and ? are wildcards (*.cdn.example.net). Works per server address: everything else on the same address is affected too. Linux with nftables only; not through an upstream proxy.") }}</small>
          <small v-if="hostsUnsupported" class="st-err small-info">{{ t("Not active on this system: needs nftables with cgroup matching (the status shows \"hosts: no\").") }}</small>
        </fieldset>
        <fieldset v-if="p.dns">
          <legend>{{ t("DNS") }}</legend>
          <div class="au-cfg">
            <label>{{ t("Delay (ms)") }} <input v-model.number="p.dns.delay_ms" type="number" min="0" step="50" /></label>
            <label>{{ t("Jitter (ms)") }} <input v-model.number="p.dns.jitter_ms" type="number" min="0" step="50" /></label>
            <label>{{ t("Failures (%)") }} <input v-model.number="p.dns.fail_pct" type="number" min="0" max="100" /></label>
            <label>{{ t("Failure") }}
              <select v-model="p.dns.fail_mode">
                <option value="nxdomain">{{ t("name does not exist (NXDOMAIN)") }}</option>
                <option value="servfail">{{ t("resolver error (SERVFAIL)") }}</option>
                <option value="timeout">{{ t("no answer (timeout)") }}</option>
              </select>
            </label>
            <label>{{ t("Max. TTL (s), 0 = unchanged") }} <input v-model.number="p.dns.ttl_s" type="number" min="0" /></label>
          </div>
          <label>{{ t("Only these names (one per line, * and ? as wildcards; empty = all)") }}
            <textarea v-model="dnsPatterns" class="mono" rows="2" placeholder="api.example.com&#10;*.cdn.example.net"></textarea>
          </label>
          <small class="dim">{{ t("The DNS queries of PostScope (proxy mode) and of the test browser (direct mode) go through a small resolver that delays or fails them; the browser then shows real name resolution errors (ERR_NAME_NOT_RESOLVED). The browser caches answers itself: a delay only hits names it hasn't resolved recently, a lower TTL makes it ask again sooner. Linux with nftables or iptables cgroup matching.") }}</small>
          <small v-if="dnsUnsupported" class="st-err small-info">{{ t("Not active on this system: needs nftables or iptables with cgroup matching.") }}</small>
          <small v-if="dnsBypass" class="st-err small-info">{{ t("This system resolves names through systemd-resolved directly (nss-resolve in /etc/nsswitch.conf): PostScope's own lookups in proxy mode don't send DNS packets and bypass the faults. The test browser in direct mode uses its own DNS client and is covered.") }}</small>
        </fieldset>

        <div class="au-bar">
          <span v-if="state.netsim.running" class="badge chg">
            {{ t("Active") }}<template v-if="state.netsim.interfaces.length"> · {{ state.netsim.interfaces.join(", ") }}</template>
            <template v-if="state.netsim.mode"> · {{ state.netsim.mode }}</template>
          </span>
          <span v-if="outageText" class="badge warn">⚡ {{ outageText }}</span>
          <span v-if="state.netsim.running && state.netsim.radio_asleep" class="badge" :title="t('No traffic for a while: the next packets wait for the radio wake-up.')">☾ {{ t("Radio idle") }}</span>
          <span v-if="state.netsim.running && state.netsim.dns_stats" class="badge"
            :title="t('DNS queries through the resolver: delayed, failed (simulated), upstream errors')">
            DNS {{ state.netsim.dns_stats.queries }} · ⏱ {{ state.netsim.dns_stats.delayed }} · ✕ {{ state.netsim.dns_stats.failed }}<template v-if="state.netsim.dns_stats.upstream_errors"> · ⚠ {{ state.netsim.dns_stats.upstream_errors }}</template>
          </span>
          <span v-if="state.netsim.starting" class="dim">{{ t("Waiting for the password prompt …") }}</span>
          <span v-if="state.netsim.error" class="st-err small-info">{{ state.netsim.error }}</span>
        </div>
        <small class="dim">{{ t("Local test servers (localhost) and containers on Docker/Podman bridges are included when the system supports it (nftables with cgroup matching): the status above then shows \"lo: yes\". With \"lo: no\" connections to localhost stay unaffected.") }}</small>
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
