<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { run } from "../state";
import { closeMenu, menu, type MenuItem } from "../util/menu";

const el = ref<HTMLElement | null>(null);
const pos = ref({ left: 0, top: 0 });

// keep the menu inside the window
watch(
  () => [menu.open, menu.x, menu.y],
  async () => {
    if (!menu.open) return;
    pos.value = { left: menu.x, top: menu.y };
    await nextTick();
    const r = el.value?.getBoundingClientRect();
    if (!r) return;
    pos.value = {
      left: Math.max(4, Math.min(menu.x, window.innerWidth - r.width - 4)),
      top: Math.max(4, Math.min(menu.y, window.innerHeight - r.height - 4)),
    };
  },
);

async function pick(item: MenuItem) {
  closeMenu();
  await run(async () => item.action());
}

const onDown = (e: Event) => {
  if (menu.open && !el.value?.contains(e.target as Node)) closeMenu();
};
const onKey = (e: KeyboardEvent) => {
  if (menu.open && e.key === "Escape") closeMenu();
};
onMounted(() => {
  window.addEventListener("pointerdown", onDown, true);
  window.addEventListener("keydown", onKey, true);
  window.addEventListener("blur", closeMenu);
  window.addEventListener("resize", closeMenu);
});
onBeforeUnmount(() => {
  window.removeEventListener("pointerdown", onDown, true);
  window.removeEventListener("keydown", onKey, true);
  window.removeEventListener("blur", closeMenu);
  window.removeEventListener("resize", closeMenu);
});
</script>

<template>
  <div v-if="menu.open" ref="el" class="ctxmenu" :style="{ left: pos.left + 'px', top: pos.top + 'px' }" @contextmenu.prevent>
    <div v-for="(item, i) in menu.items" :key="i" class="ctxitem" @click="pick(item)">
      <span>{{ item.label }}</span>
      <span v-if="item.hint" class="dim ctxhint">{{ item.hint }}</span>
    </div>
  </div>
</template>
