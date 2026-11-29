<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from "vue";
import { initApi, waitForCore } from "./api";
import { t } from "./i18n";
import { isInterceptPopout, startHeartbeat } from "./util/popout";
import { closeDialog, dialog, loadAutomation, loadNetSim, loadIntercepts, loadRules, loadThrottle, loadSessions, loadSettings, loadStatus, startLive, state } from "./state";
import RulesDialog from "./components/RulesDialog.vue";
import InterceptPanel from "./components/InterceptPanel.vue";
import ExportDialog from "./components/ExportDialog.vue";
import AutomationPanel from "./components/AutomationPanel.vue";
import NetSimDialog from "./components/NetSimDialog.vue";
import TopBar from "./components/TopBar.vue";
import EndpointList from "./components/EndpointList.vue";
import FlowList from "./components/FlowList.vue";
import FlowDetail from "./components/FlowDetail.vue";
import SettingsDialog from "./components/SettingsDialog.vue";

const coreLog = ref<string[]>([]);

// text dialogs: focus + select the input (autofocus doesn't work for elements added later)
const dialogInput = ref<HTMLInputElement | null>(null);
watch(
  () => dialog.open,
  async (open) => {
    if (!open) return;
    await nextTick();
    dialogInput.value?.focus();
    dialogInput.value?.select();
  },
);

// ---------- resizable panes (widths of endpoint + flow list, detail takes the rest) ----------
const WIDTHS_KEY = "postscope.paneWidths";
const DEFAULT_WIDTHS = [250, 520];
const MIN_WIDTHS = [140, 260];
const MIN_DETAIL = 300;
const panesEl = ref<HTMLElement | null>(null);

function loadWidths(): number[] {
  try {
    const w = JSON.parse(localStorage.getItem(WIDTHS_KEY) ?? "null");
    if (Array.isArray(w) && w.length === 2 && w.every((x) => typeof x === "number" && x > 0)) return w;
  } catch {
    /* ignore broken value */
  }
  return [...DEFAULT_WIDTHS];
}
const widths = ref<number[]>(loadWidths());
const saveWidths = () => localStorage.setItem(WIDTHS_KEY, JSON.stringify(widths.value));

function clampWidth(i: number, w: number): number {
  const total = panesEl.value?.clientWidth ?? window.innerWidth;
  const other = widths.value[1 - i];
  const max = total - other - 10 - MIN_DETAIL;
  return Math.round(Math.max(MIN_WIDTHS[i], Math.min(w, max)));
}

function startDrag(i: number, ev: PointerEvent): void {
  const el = ev.currentTarget as HTMLElement;
  el.setPointerCapture(ev.pointerId);
  const startX = ev.clientX;
  const startW = widths.value[i];
  document.body.classList.add("resizing");
  const move = (e: PointerEvent) => {
    widths.value[i] = clampWidth(i, startW + e.clientX - startX);
  };
  const up = () => {
    el.removeEventListener("pointermove", move);
    el.removeEventListener("pointerup", up);
    el.removeEventListener("pointercancel", up);
    document.body.classList.remove("resizing");
    saveWidths();
  };
  el.addEventListener("pointermove", move);
  el.addEventListener("pointerup", up);
  el.addEventListener("pointercancel", up);
}

function resetWidth(i: number): void {
  widths.value[i] = clampWidth(i, DEFAULT_WIDTHS[i]);
  saveWidths();
}

// keep the detail pane visible when the window gets smaller (not persisted)
window.addEventListener("resize", () => {
  widths.value = widths.value.map((w, i) => clampWidth(i, w));
});

onMounted(async () => {
  try {
    await initApi();
    await waitForCore();
    await loadStatus();
    await loadSettings();
    await loadSessions();
    await loadRules();
    await loadIntercepts();
    await loadThrottle();
    await loadAutomation();
    await loadNetSim();
    if (isInterceptPopout) {
      startHeartbeat();
      document.title = "PostScope – " + t("Held");
    }
    state.ready = true;
    startLive();
  } catch (e) {
    state.bootError = e instanceof Error ? e.message : String(e);
    if ("__TAURI_INTERNALS__" in window) {
      const { invoke } = await import("@tauri-apps/api/core");
      coreLog.value = await invoke<string[]>("core_log").catch(() => []);
    }
  }
});
</script>

<template>
  <div v-if="!state.ready" class="boot">
    <div v-if="state.bootError" class="boot-err">
      <h2>{{ t("Core not reachable") }}</h2>
      <p>{{ state.bootError }}</p>
      <pre v-if="coreLog.length" class="code boot-log">{{ coreLog.join("\n") }}</pre>
    </div>
    <div v-else>{{ t("Starting core …") }}</div>
  </div>
  <div v-else-if="isInterceptPopout" class="popout">
    <InterceptPanel standalone />
    <div class="toasts">
      <div v-for="t in state.toasts" :key="t.id" class="toast" :class="t.kind">{{ t.text }}</div>
    </div>
  </div>
  <div v-else class="layout">
    <TopBar />
    <main ref="panesEl" class="panes" :style="{ gridTemplateColumns: `${widths[0]}px 5px ${widths[1]}px 5px minmax(${MIN_DETAIL}px, 1fr)` }">
      <EndpointList />
      <div class="splitter" :title="t('Drag to change the width, double-click = default')" @pointerdown="startDrag(0, $event)" @dblclick="resetWidth(0)" />
      <FlowList />
      <div class="splitter" :title="t('Drag to change the width, double-click = default')" @pointerdown="startDrag(1, $event)" @dblclick="resetWidth(1)" />
      <FlowDetail />
    </main>
    <SettingsDialog v-if="state.showSettings" />
    <RulesDialog v-if="state.showRules" />
    <ExportDialog v-if="state.showExport" />
    <AutomationPanel v-if="state.showAutomation" />
    <NetSimDialog v-if="state.showNetSim" />
    <InterceptPanel v-if="state.showIntercepts && state.intercepts.length" />
    <div v-if="state.lightbox" class="lightbox" @click="state.lightbox = null">
      <img :src="state.lightbox" />
    </div>
    <div v-if="dialog.open" class="modal-bg" @click.self="closeDialog(false)">
      <div class="modal small">
        <p>{{ dialog.text }}</p>
        <input v-if="dialog.input !== null" ref="dialogInput" v-model="dialog.input" @keydown.enter="closeDialog(true)" @keydown.esc="closeDialog(false)" />
        <div class="modal-actions">
          <button @click="closeDialog(false)">{{ t("Cancel") }}</button>
          <button class="primary" @click="closeDialog(true)">OK</button>
        </div>
      </div>
    </div>
    <div class="toasts">
      <div v-for="t in state.toasts" :key="t.id" class="toast" :class="t.kind">{{ t.text }}</div>
    </div>
  </div>
</template>
