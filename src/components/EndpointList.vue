<script setup lang="ts">
import { endpoints, state } from "../state";
import { methodClass } from "../util/format";
import { t } from "../i18n";

function split(ep: string) {
  const i = ep.indexOf(" ");
  const rest = ep.slice(i + 1);
  const slash = rest.indexOf("/");
  return { method: ep.slice(0, i), host: rest.slice(0, slash), path: rest.slice(slash) };
}
</script>

<template>
  <aside class="pane endpoints">
    <div class="pane-head">{{ t("Endpoints") }}</div>
    <div class="list">
      <div class="ep" :class="{ active: state.endpointFilter === null }" @click="state.endpointFilter = null">
        <span class="ep-path">{{ t("All") }}</span>
        <span class="count">{{ state.flows.length }}</span>
      </div>
      <div v-for="e in endpoints" :key="e.endpoint" class="ep"
        :class="{ active: state.endpointFilter === e.endpoint }" :title="e.endpoint"
        @click="state.endpointFilter = e.endpoint">
        <div class="ep-main">
          <span class="method" :class="methodClass(split(e.endpoint).method)">{{ split(e.endpoint).method }}</span>
          <span class="ep-path">{{ split(e.endpoint).path }}</span>
        </div>
        <div class="ep-sub">
          <span class="host">{{ split(e.endpoint).host }}</span>
          <span class="count" :class="{ err: e.errors }">{{ e.count }}</span>
        </div>
      </div>
      <div v-if="!endpoints.length" class="empty">
        {{ t("No requests yet.") }}<br />{{ t("Launch the browser and open a page.") }}
      </div>
    </div>
  </aside>
</template>
