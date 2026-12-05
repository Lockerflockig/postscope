<script setup lang="ts">
import { computed } from "vue";
import { t } from "../i18n";
import type { Timings } from "../types";
import { fmtDuration } from "../util/format";

const props = defineProps<{ timings: Timings }>();

const PHASES: { key: keyof Timings; label: string; hint: string; cls: string }[] = [
  { key: "queued", label: "Queued", hint: "Waiting inside the browser before the request could start (connection limit, priorities); direct mode", cls: "ph-blocked" },
  { key: "dns", label: "DNS", hint: "Name resolution; direct mode", cls: "ph-dns" },
  { key: "blocked", label: "PostScope", hint: "Time inside PostScope before the server connection was opened (rules, held requests)", cls: "ph-blocked" },
  { key: "connect", label: "Connect", hint: "TCP connection to the server, including DNS", cls: "ph-connect" },
  { key: "tls", label: "TLS", hint: "TLS handshake with the server", cls: "ph-tls" },
  { key: "upload", label: "Upload", hint: "Reading the request from the browser", cls: "ph-upload" },
  { key: "wait", label: "Waiting", hint: "Request sent until the first response byte: server processing + network (rule delays count here too)", cls: "ph-wait" },
  { key: "download", label: "Download", hint: "Receiving the response body", cls: "ph-download" },
];

const parts = computed(() =>
  PHASES.filter((p) => typeof props.timings[p.key] === "number").map((p) => ({ ...p, ms: props.timings[p.key] as number })),
);
const total = computed(() => parts.value.reduce((a, p) => a + p.ms, 0));
</script>

<template>
  <div v-if="parts.length" class="timing">
    <div class="tbar">
      <span v-for="p in parts" :key="p.key" class="tseg" :class="p.cls"
        :style="{ flexGrow: Math.max(p.ms, total * 0.004) }" :title="`${t(p.label)}: ${fmtDuration(p.ms)} – ${t(p.hint)}`" />
    </div>
    <div class="tlegend">
      <span v-if="timings.reused" class="dim" :title="t('The server connection was already open (keep-alive), so no connect/TLS time')">{{ t("connection reused") }}</span>
      <span v-for="p in parts" :key="p.key" :title="t(p.hint)"><i :class="p.cls" />{{ t(p.label) }} {{ fmtDuration(p.ms) }}</span>
    </div>
  </div>
</template>
