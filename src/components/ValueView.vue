<script setup lang="ts">
import { t } from "../i18n";
import { computed, ref } from "vue";
import { state } from "../state";
import { detectImage, detectTimestamp } from "../util/detect";
import { fmtBytes, fmtDateTime, fmtRelative } from "../util/format";

const props = defineProps<{ v: unknown }>();
const expanded = ref(false);
const dims = ref("");
const LIMIT = 300;

const ts = computed(() => detectTimestamp(props.v));
const img = computed(() => detectImage(props.v));
const type = computed(() => (props.v === null ? "null" : typeof props.v));
const display = computed(() => {
  if (typeof props.v === "string") {
    const s = props.v;
    return !expanded.value && s.length > LIMIT ? s.slice(0, LIMIT) : s;
  }
  return String(props.v);
});
const long = computed(() => typeof props.v === "string" && props.v.length > LIMIT);

function onLoad(e: Event) {
  const i = e.target as HTMLImageElement;
  dims.value = `${i.naturalWidth}×${i.naturalHeight}`;
}
</script>

<template>
  <span class="val">
    <template v-if="img">
      <span class="img-wrap">
        <img class="thumb" :src="img.src" @load="onLoad" @click.stop="state.lightbox = img.src" />
        <span class="badge img">{{ img.mime.replace("image/", "").toUpperCase() }} {{ dims }} · {{ fmtBytes(img.bytes) }}</span>
        <span v-if="!expanded" class="link" @click.stop="expanded = true">{{ t("show base64") }}</span>
        <span v-else class="link" @click.stop="expanded = false">{{ t("hide") }}</span>
      </span>
      <span v-if="expanded" class="v-string wrap">"{{ v }}"</span>
    </template>
    <template v-else>
      <span :class="'v-' + type">{{ type === "string" ? `"${display}"` : display }}</span>
      <span v-if="long" class="link" @click.stop="expanded = !expanded">
        {{ expanded ? t("less") : t("… +{n} characters", { n: (v as string).length - LIMIT }) }}
      </span>
      <span v-if="ts" class="badge ts" :title="new Date(ts.ms).toISOString() + ' (UTC) · ' + fmtRelative(ts.ms)">
        🕑 {{ fmtDateTime(ts.ms) }} <span class="dim">{{ ts.unit }}</span>
      </span>
    </template>
  </span>
</template>
