<script setup lang="ts">
import { onMounted, ref } from "vue";
import { initApi, waitForCore } from "./api";
import { closeDialog, dialog, loadSessions, loadSettings, loadStatus, startLive, state } from "./state";
import TopBar from "./components/TopBar.vue";
import EndpointList from "./components/EndpointList.vue";
import FlowList from "./components/FlowList.vue";
import FlowDetail from "./components/FlowDetail.vue";
import SettingsDialog from "./components/SettingsDialog.vue";

const coreLog = ref<string[]>([]);

onMounted(async () => {
  try {
    await initApi();
    await waitForCore();
    await loadStatus();
    await loadSettings();
    await loadSessions();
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
      <h2>Kern nicht erreichbar</h2>
      <p>{{ state.bootError }}</p>
      <pre v-if="coreLog.length" class="code boot-log">{{ coreLog.join("\n") }}</pre>
    </div>
    <div v-else>Starte Kern …</div>
  </div>
  <div v-else class="layout">
    <TopBar />
    <main class="panes">
      <EndpointList />
      <FlowList />
      <FlowDetail />
    </main>
    <SettingsDialog v-if="state.showSettings" />
    <div v-if="state.lightbox" class="lightbox" @click="state.lightbox = null">
      <img :src="state.lightbox" />
    </div>
    <div v-if="dialog.open" class="modal-bg" @click.self="closeDialog(false)">
      <div class="modal small">
        <p>{{ dialog.text }}</p>
        <input v-if="dialog.input !== null" v-model="dialog.input" autofocus @keydown.enter="closeDialog(true)" />
        <div class="modal-actions">
          <button @click="closeDialog(false)">Abbrechen</button>
          <button class="primary" @click="closeDialog(true)">OK</button>
        </div>
      </div>
    </div>
    <div class="toasts">
      <div v-for="t in state.toasts" :key="t.id" class="toast" :class="t.kind">{{ t.text }}</div>
    </div>
  </div>
</template>
