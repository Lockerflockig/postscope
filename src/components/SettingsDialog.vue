<script setup lang="ts">
import { reactive, ref } from "vue";
import { api } from "../api";
import { run, state, toast } from "../state";
import type { Settings } from "../types";

const s = reactive<Settings>(JSON.parse(JSON.stringify(state.settings)));
const include = ref(s.capture.include.join("\n"));
const exclude = ref(s.capture.exclude.join("\n"));
const maskList = ref(s.ui.mask_list.join(", "));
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

const lines = (t: string) => t.split("\n").map((x) => x.trim()).filter(Boolean);

async function save() {
  s.capture.include = lines(include.value);
  s.capture.exclude = lines(exclude.value);
  s.ui.mask_list = maskList.value.split(",").map((x) => x.trim()).filter(Boolean);
  s.repeat.ignore_keys = ignoreKeys.value.split(",").map((x) => x.trim()).filter(Boolean);
  const r = await run(() => api.put<{ settings: Settings; notes: string[] }>("/api/settings", s));
  if (r) {
    state.settings = r.settings;
    for (const n of r.notes) toast(n);
    state.showSettings = false;
  }
}
</script>

<template>
  <div class="modal-bg" @click.self="state.showSettings = false">
    <div class="modal">
      <h2>Einstellungen</h2>

      <fieldset>
        <legend>Mitschnitt</legend>
        <div class="field">
          <span>Methoden</span>
          <div class="chips">
            <label v-for="m in METHODS" :key="m" class="chip" :class="{ on: s.capture.methods.includes(m) }">
              <input type="checkbox" :checked="s.capture.methods.includes(m)" @change="toggleMethod(m)" />{{ m }}
            </label>
          </div>
          <small>Keine ausgewählt = alle Methoden</small>
        </div>
        <div class="field">
          <span>Nur diese Endpunkte (einer pro Zeile)</span>
          <textarea v-model="include" rows="3" placeholder="/api/login&#10;*.example.com/api/*&#10;re:^https://api\.foo\.de/v[12]/" />
          <small>Text = enthält · Glob mit * ? · <code>re:</code> = Regex · leer = alles</small>
        </div>
        <div class="field">
          <span>Ausschließen</span>
          <textarea v-model="exclude" rows="2" placeholder="/telemetry&#10;*google-analytics*" />
        </div>
        <label class="check"><input v-model="s.capture.store_responses" type="checkbox" /> Responses speichern</label>
        <label class="check"><input v-model="s.capture.websocket" type="checkbox" /> WebSocket-Nachrichten mitschneiden (ws/wss)</label>
        <template v-if="s.capture.websocket">
          <div class="field inline">
            <span>Richtung</span>
            <select v-model="s.capture.ws_directions">
              <option value="both">beide</option>
              <option value="client">nur Browser → Server</option>
              <option value="server">nur Server → Browser</option>
            </select>
          </div>
          <label class="check"><input v-model="s.capture.ws_skip_ping" type="checkbox" /> Ping/Pong/Heartbeat-Nachrichten überspringen</label>
          <small>Für WebSockets gelten Einschließen/Ausschließen (auf die Socket-URL), aber nicht die Methoden.</small>
        </template>
        <div class="field inline">
          <span>Max. Body-Größe (MB)</span>
          <input type="number" min="1" :value="s.capture.max_body_bytes / 1048576"
            @input="s.capture.max_body_bytes = Number(($event.target as HTMLInputElement).value) * 1048576" />
        </div>
      </fieldset>

      <fieldset>
        <legend>Browser</legend>
        <div class="field inline">
          <span>Browser</span>
          <select v-model="s.browser.kind">
            <option value="chromium">Chromium / Chrome / Edge</option>
            <option value="firefox">Firefox</option>
          </select>
        </div>
        <div class="field">
          <span>Pfad (leer = automatisch)</span>
          <div class="row-inline">
            <input v-model="s.browser.path" placeholder="automatisch erkennen" />
            <button @click="detect">Suchen</button>
          </div>
          <div v-if="detected" class="detected">
            <div v-for="p in detected[s.browser.kind]" :key="p" class="link" @click="s.browser.path = p">{{ p }}</div>
            <div v-if="!detected[s.browser.kind].length" class="dim">Nichts gefunden</div>
          </div>
        </div>
        <div class="field">
          <span>Profil-Ordner (leer = im Datenordner)</span>
          <input v-model="s.browser.profile_dir" />
        </div>
        <div class="field">
          <span>Zusätzliche Startparameter</span>
          <input v-model="s.browser.extra_args" placeholder="--auto-open-devtools-for-tabs" />
        </div>
        <div class="field">
          <span>Startseite</span>
          <input v-model="s.browser.start_url" />
        </div>
        <template v-if="s.browser.kind === 'chromium'">
          <div class="field inline">
            <span>DevTools-Port (Drosselung)</span>
            <input v-model.number="s.browser.cdp_port" type="number" min="0" max="65535" />
          </div>
          <small class="dim">Für „Netz: …“ oben. Nur 127.0.0.1, 0 = aus. Wirkt ab dem nächsten Browser-Start.</small>
          <div class="field inline">
            <span>Eigene Drosselung: Latenz (ms)</span>
            <input v-model.number="s.throttle.latency_ms" type="number" min="0" />
          </div>
          <div class="field inline">
            <span>Download / Upload (KB/s, 0 = unbegrenzt)</span>
            <input v-model.number="s.throttle.down_kbs" type="number" min="0" />
            <input v-model.number="s.throttle.up_kbs" type="number" min="0" />
          </div>
        </template>
      </fieldset>

      <fieldset>
        <legend>Netzwerk</legend>
        <div class="field inline">
          <span>Proxy-Port</span>
          <input v-model.number="s.proxy_port" type="number" min="1" max="65535" />
        </div>
        <div class="field inline">
          <span>API-Port</span>
          <input v-model.number="s.api_port" type="number" min="1" max="65535" />
          <small>Neustart nötig</small>
        </div>
        <label class="check"><input v-model="s.upstream_insecure" type="checkbox" />
          Ungültige/selbstsignierte Zertifikate der Zielserver akzeptieren (lokale Testserver)</label>
        <div class="field inline">
          <span>Intercept-Timeout (s)</span>
          <input v-model.number="s.intercept_timeout_s" type="number" min="0" />
          <small>Angehaltene Requests/Responses werden danach unverändert freigegeben. 0 = nie.</small>
        </div>
      </fieldset>

      <fieldset>
        <legend>Anzeige</legend>
        <label class="check"><input v-model="s.ui.mask_headers" type="checkbox" /> Sensible Header maskieren</label>
        <div class="field">
          <span>Maskierte Header</span>
          <input v-model="maskList" />
        </div>
        <div class="field inline">
          <span>JSON-Baum aufklappen bis Ebene</span>
          <input v-model.number="s.ui.tree_expand_depth" type="number" min="0" max="20" />
        </div>
      </fieldset>

      <fieldset>
        <legend>Wiederholungen</legend>
        <label class="check"><input v-model="s.repeat.highlight" type="checkbox" /> Wiederholte Requests hervorheben</label>
        <small>Gleicher Endpunkt und gleicher Inhalt (Body + Query) wie der vorherige Request dieses Endpunkts.</small>
        <label class="check"><input v-model="s.repeat.ignore_timestamps" type="checkbox" /> Timestamps nicht als Unterschied werten</label>
        <div class="field">
          <span>Ignorierte Felder (Body und Query, jede Ebene)</span>
          <input v-model="ignoreKeys" placeholder="t, ts, nonce" />
        </div>
      </fieldset>

      <div class="dim small-info">Datenordner: {{ state.status?.data_dir }}</div>

      <div class="modal-actions">
        <button @click="state.showSettings = false">Abbrechen</button>
        <button class="primary" @click="save">Speichern</button>
      </div>
    </div>
  </div>
</template>
