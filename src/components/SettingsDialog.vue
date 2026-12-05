<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { api } from "../api";
import { setLang, t } from "../i18n";
import { run, state, toast } from "../state";
import type { Settings } from "../types";
import { fmtDateTime, isValidZone, zoneNames } from "../util/format";

const s = reactive<Settings>(JSON.parse(JSON.stringify(state.settings)));
const include = ref(s.capture.include.join("\n"));
const exclude = ref(s.capture.exclude.join("\n"));
const maskList = ref(s.ui.mask_list.join(", "));
// ---------- devices in the local network ----------
const lan = ref<{ addresses: string[] }>({ addresses: [] });
async function loadLan() {
  if (!s.lan_access) return;
  const r = await run(() => api.get<{ addresses: string[] }>("/api/lan"));
  if (r) lan.value = r;
}
loadLan();

// ---------- date/time display ----------
const zones = zoneNames();
const zoneOk = computed(() => isValidZone(s.ui.time_zone || "local"));
const timePreview = computed(() =>
  fmtDateTime(Date.now(), { zone: s.ui.time_zone || "local", format: s.ui.date_format, ms: s.ui.show_ms }),
);
const ignoreKeys = ref(s.repeat.ignore_keys.join(", "));
const detected = ref<{ chromium: string[]; firefox: string[] } | null>(null);
const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"];

function toggleMethod(m: string) {
  const i = s.capture.methods.indexOf(m);
  if (i >= 0) s.capture.methods.splice(i, 1);
  else s.capture.methods.push(m);
}

async function detect() {
  detected.value = (await run(() => api.get<{ chromium: string[]; firefox: string[] }>("/api/browser/detect"))) ?? null;
}

const lines = (text: string) => text.split("\n").map((x) => x.trim()).filter(Boolean);

async function save() {
  s.capture.include = lines(include.value);
  s.capture.exclude = lines(exclude.value);
  s.ui.mask_list = maskList.value.split(",").map((x) => x.trim()).filter(Boolean);
  s.repeat.ignore_keys = ignoreKeys.value.split(",").map((x) => x.trim()).filter(Boolean);
  const r = await run(() => api.put<{ settings: Settings; notes: string[] }>("/api/settings", s));
  if (r) {
    state.settings = r.settings;
    setLang(r.settings.ui.language);
    for (const n of r.notes) toast(n);
    state.showSettings = false;
  }
}
</script>

<template>
  <div class="modal-bg" @click.self="state.showSettings = false">
    <div class="modal">
      <h2>{{ t("Settings") }}</h2>

      <fieldset>
        <legend>{{ t("Capture") }}</legend>
        <div class="field">
          <span>{{ t("Methods") }}</span>
          <div class="chips">
            <label v-for="m in METHODS" :key="m" class="chip" :class="{ on: s.capture.methods.includes(m) }">
              <input type="checkbox" :checked="s.capture.methods.includes(m)" @change="toggleMethod(m)" />{{ m }}
            </label>
          </div>
          <small>{{ t("None selected = all methods") }}</small>
        </div>
        <div class="field">
          <span>{{ t("Only these endpoints (one per line)") }}</span>
          <textarea v-model="include" rows="3" placeholder="/api/login&#10;*.example.com/api/*&#10;re:^https://api\.foo\.de/v[12]/" />
          <small>{{ t("Text = contains · glob with * ? ·") }} <code>re:</code> = regex · {{ t("empty = everything") }}</small>
        </div>
        <div class="field">
          <span>{{ t("Exclude") }}</span>
          <textarea v-model="exclude" rows="2" placeholder="/telemetry&#10;*google-analytics*" />
        </div>
        <label class="check"><input v-model="s.capture.store_responses" type="checkbox" /> {{ t("Store responses") }}</label>
        <label class="check"><input v-model="s.capture.websocket" type="checkbox" /> {{ t("Capture WebSocket messages (ws/wss)") }}</label>
        <template v-if="s.capture.websocket">
          <div class="field inline">
            <span>{{ t("Direction") }}</span>
            <select v-model="s.capture.ws_directions">
              <option value="both">{{ t("both") }}</option>
              <option value="client">{{ t("only browser → server") }}</option>
              <option value="server">{{ t("only server → browser") }}</option>
            </select>
          </div>
          <label class="check"><input v-model="s.capture.ws_skip_ping" type="checkbox" /> {{ t("Skip ping/pong/heartbeat messages") }}</label>
          <small>{{ t("For WebSockets, include/exclude apply (to the socket URL), the methods don't.") }}</small>
        </template>
        <label class="check"><input v-model="s.capture.graphql" type="checkbox" />
          {{ t("GraphQL: group requests per operation (e.g. \"mutation CreateOrder\"), applies to new requests") }}</label>
        <div class="field inline">
          <span>{{ t("Max. body size (MB)") }}</span>
          <input type="number" min="1" :value="s.capture.max_body_bytes / 1048576"
            @input="s.capture.max_body_bytes = Number(($event.target as HTMLInputElement).value) * 1048576" />
        </div>
      </fieldset>

      <fieldset>
        <legend>{{ t("Browser") }}</legend>
        <div class="field inline">
          <span>{{ t("Browser") }}</span>
          <select v-model="s.browser.kind">
            <option value="chromium">Chromium / Chrome / Edge</option>
            <option value="firefox">Firefox</option>
          </select>
        </div>
        <div class="field">
          <span>{{ t("Path (empty = automatic)") }}</span>
          <div class="row-inline">
            <input v-model="s.browser.path" :placeholder="t('detect automatically')" />
            <button @click="detect">{{ t("Search") }}</button>
          </div>
          <div v-if="detected" class="detected">
            <div v-for="p in detected[s.browser.kind]" :key="p" class="link" @click="s.browser.path = p">{{ p }}</div>
            <div v-if="!detected[s.browser.kind].length" class="dim">{{ t("Nothing found") }}</div>
          </div>
        </div>
        <div class="field">
          <span>{{ t("Profile folder (empty = in the data folder)") }}</span>
          <input v-model="s.browser.profile_dir" />
        </div>
        <div class="field">
          <span>{{ t("Additional start parameters") }}</span>
          <input v-model="s.browser.extra_args" placeholder="--auto-open-devtools-for-tabs" />
        </div>
        <div class="field">
          <span>{{ t("Start page") }}</span>
          <input v-model="s.browser.start_url" />
        </div>
        <template v-if="s.browser.kind === 'chromium'">
          <div class="field inline">
            <span>{{ t("Connection") }}</span>
            <select v-model="s.browser.mode">
              <option value="proxy">{{ t("through the proxy (rules, every browser)") }}</option>
              <option value="direct">{{ t("direct, without proxy (realistic, observe only)") }}</option>
            </select>
          </div>
          <small class="dim">{{ s.browser.mode === "direct"
            ? t("The browser connects to the servers itself: QUIC/HTTP3, DNS, connection pooling, retries and timeouts behave like for real users, and no certificate is needed. Recorded through DevTools; the packet simulation (Linux) acts on the browser's own packets. Rules and holding have no effect on it (resending still works, it goes through the proxy). Applies from the next browser start.")
            : t("All traffic goes through PostScope: rules, holding and resending work, also with Firefox and devices in the LAN. The leg browser → PostScope stays perfect, the browser always speaks HTTP/1.1 or HTTP/2 over TCP to the proxy.") }}</small>
          <div class="field inline">
            <span>{{ t("DevTools port (throttling, automation)") }}</span>
            <input v-model.number="s.browser.cdp_port" type="number" min="0" max="65535" />
          </div>
          <small class="dim">{{ t("For \"Network: …\" and automation (and the recording in direct mode). 127.0.0.1 only, 0 = off. Applies from the next browser start.") }}</small>
        </template>
      </fieldset>

      <fieldset>
        <legend>{{ t("Network simulation") }}</legend>
        <div class="field inline">
          <span>{{ t("Custom throttling: latency (ms)") }}</span>
          <input v-model.number="s.throttle.latency_ms" type="number" min="0" />
        </div>
        <div class="field inline">
          <span>{{ t("Download / upload (KB/s, 0 = unlimited)") }}</span>
          <input v-model.number="s.throttle.down_kbs" type="number" min="0" />
          <input v-model.number="s.throttle.up_kbs" type="number" min="0" />
        </div>
        <label class="check" :class="{ dim: !state.netsim.available }"><input v-model="s.throttle.packet_level" type="checkbox" :disabled="!state.netsim.available && !s.throttle.packet_level" />
          {{ t("Network presets as packet simulation (Linux)") }}</label>
        <small class="dim">{{ state.netsim.available
          ? t("\"Network: …\" in the top bar then runs via tc netem instead of DevTools: works with every browser and acts on real packets (loss, TCP slow start). Asks for the root password once. On by default on Linux; if the packet level is not possible (password prompt cancelled), the preset runs as Chromium throttling.")
          : t("Not available: {what}", { what: state.netsim.missing.join(", ") }) }}</small>
        <label class="check"><input v-model="s.streaming.responses" type="checkbox" /> {{ t("Pass responses through while loading") }}</label>
        <div v-if="s.streaming.responses" class="field inline">
          <span>{{ t("From size (KB, 0 = all)") }}</span>
          <input v-model.number="s.streaming.responses_min_kb" type="number" min="0" />
        </div>
        <label class="check"><input v-model="s.streaming.requests" type="checkbox" /> {{ t("Pass uploads through while sending") }}</label>
        <div v-if="s.streaming.requests" class="field inline">
          <span>{{ t("From size (KB, 0 = all)") }}</span>
          <input v-model.number="s.streaming.requests_min_kb" type="number" min="0" />
        </div>
        <small class="dim">{{ t("Otherwise PostScope receives each body completely before passing it on: the browser gets responses in one piece (server-sent events only at the end), the server gets uploads in one piece. Requests and responses with a rule of that phase stay buffered.") }}</small>
      </fieldset>

      <fieldset>
        <legend>{{ t("Network") }}</legend>
        <div class="field inline">
          <span>{{ t("Proxy port") }}</span>
          <input v-model.number="s.proxy_port" type="number" min="1" max="65535" />
        </div>
        <div class="field inline">
          <span>{{ t("API port") }}</span>
          <input v-model.number="s.api_port" type="number" min="1" max="65535" />
          <small>{{ t("Restart required") }}</small>
        </div>
        <label class="check"><input v-model="s.lan_access" type="checkbox" @change="loadLan" />
          {{ t("Allow devices in the local network (phones, tablets, other PCs)") }}</label>
        <div v-if="s.lan_access" class="lan-box">
          <div>{{ t("On the device, set the Wi-Fi proxy to:") }}
            <b v-for="a in lan.addresses" :key="a" class="mono lan-addr">{{ a }}:{{ s.proxy_port }}</b>
            <span v-if="!lan.addresses.length" class="dim">{{ t("no private network address found") }}</span>
          </div>
          <ol>
            <li>{{ t("Open http://mitm.it in the device's browser and install the certificate for its system.") }}</li>
            <li>{{ t("iOS: then enable it under Settings → General → About → Certificate Trust Settings.") }}</li>
            <li>{{ t("Android: browsers accept it; apps only if they trust user certificates (debug builds / network security config).") }}</li>
          </ol>
          <small class="dim">{{ t("Only private networks may connect, and devices can't reach this PC's local services through the proxy. Windows may ask once whether to allow network access. Turn it off when you're done.") }}</small>
        </div>
        <div class="field">
          <span>{{ t("Upstream proxy (corporate proxy), empty = direct") }}</span>
          <input v-model.trim="s.upstream_proxy" class="mono" placeholder="http://proxy.example.com:3128" />
        </div>
        <div v-if="s.upstream_proxy" class="field">
          <span>{{ t("Proxy credentials (optional, user:password)") }}</span>
          <input v-model="s.upstream_auth" type="password" autocomplete="off" class="mono" />
          <small>{{ t("Stored in config.json in the data folder. All requests, including resends, go through this proxy.") }}</small>
        </div>
        <label class="check"><input v-model="s.upstream_insecure" type="checkbox" />
          {{ t("Accept invalid/self-signed certificates of target servers (local test servers)") }}</label>
        <div class="field inline">
          <span>{{ t("Intercept timeout (s)") }}</span>
          <input v-model.number="s.intercept_timeout_s" type="number" min="0" />
          <small>{{ t("Held requests/responses are then released unchanged. 0 = never.") }}</small>
        </div>
      </fieldset>

      <fieldset>
        <legend>{{ t("Display") }}</legend>
        <div class="field inline">
          <span>{{ t("Language") }}</span>
          <select v-model="s.ui.language">
            <option value="en">English</option>
            <option value="de">Deutsch</option>
          </select>
        </div>
        <label class="check"><input v-model="s.ui.mask_headers" type="checkbox" /> {{ t("Mask sensitive headers") }}</label>
        <div class="field">
          <span>{{ t("Masked headers") }}</span>
          <input v-model="maskList" />
        </div>
        <div class="field inline">
          <span>{{ t("Expand JSON tree up to level") }}</span>
          <input v-model.number="s.ui.tree_expand_depth" type="number" min="0" max="20" />
        </div>
        <div class="field inline">
          <span>{{ t("Time zone") }}</span>
          <input v-model.trim="s.ui.time_zone" list="ps-zones" :class="{ invalid: !zoneOk }" placeholder="local" />
          <datalist id="ps-zones"><option v-for="z in zones" :key="z" :value="z" /></datalist>
        </div>
        <small v-if="!zoneOk" class="st-err">{{ t("Unknown time zone, local time is used") }}</small>
        <div class="field inline">
          <span>{{ t("Date format") }}</span>
          <select v-model="s.ui.date_format">
            <option value="iso">ISO (2026-11-30 14:03:22)</option>
            <option value="eu">{{ t("European") }} (30.11.2026 14:03:22)</option>
            <option value="us">US (11/30/2026 02:03:22 PM)</option>
          </select>
        </div>
        <label class="check"><input v-model="s.ui.show_ms" type="checkbox" /> {{ t("Show milliseconds") }}</label>
        <small>{{ t("Example") }}: {{ timePreview }} · {{ t("also used in report exports") }}</small>
      </fieldset>

      <fieldset>
        <legend>{{ t("Repeats") }}</legend>
        <label class="check"><input v-model="s.repeat.highlight" type="checkbox" /> {{ t("Highlight repeated requests") }}</label>
        <small>{{ t("Same endpoint and same content (body + query) as the previous request of this endpoint.") }}</small>
        <label class="check"><input v-model="s.repeat.ignore_timestamps" type="checkbox" /> {{ t("Don't count timestamps as a difference") }}</label>
        <div class="field">
          <span>{{ t("Ignored fields (body and query, any level)") }}</span>
          <input v-model="ignoreKeys" placeholder="t, ts, nonce" />
        </div>
      </fieldset>

      <div class="dim small-info">{{ t("Data folder: {path}", { path: state.status?.data_dir ?? "" }) }}</div>

      <div class="modal-actions">
        <button @click="state.showSettings = false">{{ t("Cancel") }}</button>
        <button class="primary" @click="save">{{ t("Save") }}</button>
      </div>
    </div>
  </div>
</template>
