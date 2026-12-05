<script setup>
import { onMounted, onUnmounted, ref } from "vue";
import ConfigModal from "./components/ConfigModal.vue";
import { modelConfig, openConfig } from "./composables/useConfig";

const online = ref(null);
const version = ref("");
let timer = null;

async function probe() {
  try {
    const res = await fetch("/health", { cache: "no-store" });
    if (!res.ok) throw new Error(String(res.status));
    const data = await res.json();
    online.value = data.status === "ok";
    version.value = data.version || "";
  } catch (err) {
    online.value = false;
  }
}

onMounted(() => {
  probe();
  timer = setInterval(probe, 30000);
});

onUnmounted(() => {
  if (timer) clearInterval(timer);
});
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="topbar-inner">
        <RouterLink to="/" class="brand">
          <span class="brand-mark">◈</span>
          <span>
            破相 PoXiang
            <small>AIGC ANTI-FRAUD</small>
          </span>
        </RouterLink>

        <nav class="nav-links">
          <RouterLink class="nav-link" to="/">总览</RouterLink>
          <RouterLink class="nav-link" to="/liveness">活体鉴伪</RouterLink>
          <RouterLink class="nav-link" to="/honeypot">AI 蜜罐</RouterLink>
          <RouterLink class="nav-link" to="/evidence">司法举证</RouterLink>
          <RouterLink class="nav-link" to="/cloud">云原生观测台</RouterLink>
        </nav>

        <button class="btn ghost config-btn" @click="openConfig">
          <span class="dot" :class="modelConfig.apiKey ? 'on' : ''"></span>
          {{ modelConfig.apiKey ? "模型已配置" : "模型配置" }}
        </button>

        <div class="nav-status">
          <span class="dot" :class="online === null ? '' : online ? 'on' : 'off'"></span>
          <span v-if="online === null">probe…</span>
          <span v-else-if="online">engine {{ version }} online</span>
          <span v-else>engine offline</span>
        </div>
      </div>
    </header>

    <ConfigModal />

    <main class="page">
      <RouterView v-slot="{ Component }">
        <KeepAlive>
          <component :is="Component" />
        </KeepAlive>
      </RouterView>
    </main>

    <footer class="footer">
      破相 PoXiang · v5.0 云原生版 · rPPG + MediaPipe + LangGraph + FastMCP · Vue 3 + FastAPI + Docker / K8s
    </footer>
  </div>
</template>

<style scoped>
.config-btn {
  padding: 6px 11px;
  font-size: 12.5px;
  gap: 7px;
  white-space: nowrap;
}
</style>
