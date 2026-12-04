<script setup>
import { computed, onMounted, onUnmounted, ref } from "vue";

const health = ref(null);
const latency = ref(null);
const loading = ref(false);
const error = ref("");
const lastAt = ref("");

const qps = ref(6);
let timer = null;

const POLICY = { min: 2, max: 6, threshold: 70, perPod: 8 };

async function refresh() {
  loading.value = true;
  error.value = "";
  const t0 = performance.now();
  try {
    const res = await fetch("/health", { cache: "no-store" });
    const data = await res.json();
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    health.value = data;
    latency.value = Math.round(performance.now() - t0);
    lastAt.value = new Date().toLocaleTimeString();
  } catch (err) {
    error.value = err.message || String(err);
    health.value = null;
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  refresh();
  timer = setInterval(refresh, 10000);
});

onUnmounted(() => {
  if (timer) clearInterval(timer);
});

const replicas = computed(() => {
  const need = Math.ceil(qps.value / (POLICY.perPod * (POLICY.threshold / 100)));
  return Math.min(POLICY.max, Math.max(POLICY.min, need));
});

const perPodLoad = computed(() => {
  const load = (qps.value / (replicas.value * POLICY.perPod)) * 100;
  return Math.min(160, Math.round(load));
});

const scaleReason = computed(() => {
  if (perPodLoad.value > POLICY.threshold) return "CPU 超阈值，触发扩容";
  if (qps.value === 1) return "低负载，保持最小副本";
  return "负载在阈值内，副本稳定";
});

const res = computed(() => health.value?.resources || {});
</script>

<template>
  <section class="page-head">
    <div class="eyebrow">CLOUD-NATIVE · OBSERVABILITY</div>
    <h1>云原生观测台</h1>
    <p class="lead">
      上半部分是当前容器的真实探针：CPU、内存、知识库条数与接口延迟，全部来自 <code class="mono">/health</code>。
      下半部分是 HPA 并发扩容沙盘，用滑块模拟 QPS，观察 2→6 副本的扩缩容决策。
    </p>
  </section>

  <div class="panel">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px">
      <h2 style="margin: 0">实时探针</h2>
      <div style="display: flex; align-items: center; gap: 12px">
        <span class="dim" style="font-size: 12px">
          {{ lastAt ? `更新于 ${lastAt}` : "尚未获取" }} · 每 10s 自动刷新
        </span>
        <button class="btn" :disabled="loading" @click="refresh">
          {{ loading ? "探测中…" : "立即刷新" }}
        </button>
      </div>
    </div>

    <p v-if="error" class="notice error" style="margin-top: 12px">{{ error }}</p>

    <div class="kpi-row" style="margin-top: 16px">
      <div class="kpi">
        <div class="kpi-label">CPU 占用</div>
        <div class="kpi-value">
          {{ res.cpu_percent != null ? res.cpu_percent : "—" }}<small>%</small>
        </div>
      </div>
      <div class="kpi">
        <div class="kpi-label">内存占用</div>
        <div class="kpi-value">
          {{ res.memory_mb != null ? res.memory_mb : "—" }}<small>MB</small>
        </div>
      </div>
      <div class="kpi">
        <div class="kpi-label">探针延迟</div>
        <div class="kpi-value">{{ latency ?? "—" }}<small>ms</small></div>
      </div>
      <div class="kpi">
        <div class="kpi-label">知识库</div>
        <div class="kpi-value">
          {{ health?.kb?.documents ?? "—" }}<small>条</small>
        </div>
      </div>
    </div>

    <div class="divider"></div>

    <div class="grid two" style="gap: 14px">
      <table class="mini">
        <tr><th>引擎版本</th><td>{{ health?.version || "—" }}</td></tr>
        <tr><th>运行时长</th><td>{{ health?.uptime_seconds ?? "—" }} s</td></tr>
        <tr><th>检索后端</th><td>{{ health?.kb?.backend || "—" }}</td></tr>
        <tr><th>分类数</th><td>{{ health?.kb?.categories ?? "—" }}</td></tr>
      </table>
      <table class="mini">
        <tr>
          <th>rPPG</th>
          <td><span class="tag" :class="health?.modules?.rppg ? 'ok' : 'bad'">{{ health?.modules?.rppg ? "可用" : "缺失" }}</span></td>
        </tr>
        <tr>
          <th>MediaPipe</th>
          <td><span class="tag" :class="health?.modules?.mediapipe ? 'ok' : 'bad'">{{ health?.modules?.mediapipe ? "可用" : "缺失" }}</span></td>
        </tr>
        <tr>
          <th>LangGraph</th>
          <td><span class="tag" :class="health?.modules?.langgraph ? 'ok' : 'bad'">{{ health?.modules?.langgraph ? "可用" : "缺失" }}</span></td>
        </tr>
        <tr>
          <th>FastMCP</th>
          <td><span class="tag" :class="health?.modules?.mcp ? 'ok' : 'bad'">{{ health?.modules?.mcp ? "可用" : "缺失" }}</span></td>
        </tr>
      </table>
    </div>
  </div>

  <div class="panel">
    <div style="display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 8px">
      <h2 style="margin: 0">K8s HPA 并发扩容沙盘</h2>
      <span class="mono dim">k8s/hpa.yaml · min 2 / max 6 / targetCPU 70%</span>
    </div>

    <p class="muted" style="margin-top: 8px">
      拖动滑块模拟并发请求量。沙盘按「单副本约 8 QPS 达到 70% CPU」估算所需副本数，
      与 <code class="mono">hpa.yaml</code> 里的 min / max / 阈值一致。
    </p>

    <div style="margin-top: 14px">
      <div style="display: flex; justify-content: space-between; font-size: 12px" class="dim">
        <span>QPS = {{ qps }}</span>
        <span>单副本 CPU ≈ {{ perPodLoad }}%</span>
        <span>副本 {{ replicas }} / {{ POLICY.max }}</span>
      </div>
      <input v-model.number="qps" type="range" min="1" max="50" step="1" style="margin-top: 8px" />
    </div>

    <div class="pod-grid">
      <div v-for="n in replicas" :key="`${replicas}-${n}`" class="pod" :class="{ new: n > POLICY.min }">
        pod-{{ n }}
      </div>
    </div>

    <div style="margin-top: 14px" class="notice">
      {{ scaleReason }} · 期望副本 = ceil(QPS ÷ (8 × 70%))，并夹在 [{{ POLICY.min }}, {{ POLICY.max }}] 之间
    </div>

    <div class="divider"></div>

    <table class="mini">
      <thead>
        <tr><th>HPA 字段</th><th>值</th><th>含义</th></tr>
      </thead>
      <tbody>
        <tr><td class="mono">minReplicas</td><td class="mono">2</td><td>常态保底两副本，保证滚动发布不断流</td></tr>
        <tr><td class="mono">maxReplicas</td><td class="mono">6</td><td>上限，防止突发流量打爆节点</td></tr>
        <tr><td class="mono">metrics[0].resource</td><td class="mono">cpu 70%</td><td>平均 CPU 超 70% 触发扩容</td></tr>
        <tr><td class="mono">behavior.scaleDown</td><td class="mono">300s</td><td>缩容冷却 5 分钟，避免抖动</td></tr>
      </tbody>
    </table>
  </div>
</template>
