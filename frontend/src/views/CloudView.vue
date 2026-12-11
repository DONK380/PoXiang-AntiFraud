<script setup>
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { clearState, loadState, saveState } from "../composables/usePersist";
import { buildKeywords, buildScene, inferCategory, isDirty } from "../composables/useClassify";

const route = useRoute();
const router = useRouter();

// 生产环境由运维在浏览器会话里写入 poxiang_admin_token（sessionStorage）；
// 未配置令牌的后端会忽略这个头，本地演示不受影响。
//
// 用 sessionStorage 而非 localStorage：本页会渲染知识库话术、联网抓取的诈骗原文与
// 上传文件名（都属外部内容），而这个令牌能调 /kb/clean?force=true 清库 —— 是管理凭据，
// 不该在 XSS 场景下被长期读走。sessionStorage 关标签即失效，暴露窗口小得多。
function adminHeaders() {
  const token = (sessionStorage.getItem("poxiang_admin_token") || "").trim();
  return token ? { "X-Admin-Token": token } : {};
}

// 401 说明后端配了令牌、但浏览器没带对。只回「需要管理员令牌」运维不知道 key 往哪写，
// 所以把「该执行什么」直接拼进提示。非令牌类错误原样返回。
function adminHint(message) {
  const text = message || "";
  if (!/管理员令牌|X-Admin-Token/.test(text)) return text;
  return `${text} · 请在本页控制台执行 sessionStorage.setItem("poxiang_admin_token", "<令牌>") 后刷新`;
}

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

function startPolling() {
  if (timer) return;
  refresh();
  timer = setInterval(refresh, 10000);
}

function stopPolling() {
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
}

onMounted(() => {
  startPolling();
  loadCleaning();
  loadHarvestStatus();
  if (route.query.prefill) {
    const payload = loadState("kb.prefill", null);
    if (applyPrefill(payload)) clearState("kb.prefill");
  }
});

onActivated(() => {
  startPolling();
  loadRecent();
  loadCleaning();
  loadHarvestStatus();
  if (route.query.prefill) {
    const payload = loadState("kb.prefill", null);
    if (applyPrefill(payload)) clearState("kb.prefill");
  }
});

onDeactivated(stopPolling);
onUnmounted(stopPolling);

/* ---------------- 数据库与数据清洗 ---------------- */
const cleaning = ref(null);
const cleaningBusy = ref(false);
const harvestQuery = ref("AI换脸 视频诈骗");
const harvesting = ref(false);
const harvestMsg = ref("");
const harvestStatus = ref(null);
const harvestResult = ref(null);

const harvestItems = computed(() => (harvestResult.value?.items || []).slice(0, 10));

const harvestStatusText = computed(() => {
  const s = harvestStatus.value;
  if (!s) return "采集状态暂不可用";
  const interval = s.interval_hours != null ? `每 ${s.interval_hours} 小时自动更新` : "自动更新周期未知";
  if (!s.auto_enabled) return "自动更新已关闭";
  if (!s.last || !s.last.at) return `${interval} · 尚未自动采集过`;
  const at = String(s.last.at).replace("T", " ").slice(0, 16);
  const added = s.last.inserted != null ? `（新增 ${s.last.inserted} 条）` : "";
  return `${interval} · 上次更新 ${at}${added}`;
});

function sourceText(source) {
  const raw = String(source || "");
  const key = raw.startsWith("web:") ? raw.slice(4) : raw;
  const map = { bing: "bing 新闻", chinanews: "中新网", jcrb: "正义网", "12321": "12321" };
  return map[key] || key || "未知来源";
}

// 只有真正可点的 http(s) 链接才渲染 <a>：历史条目没有 url 字段，脏数据里也可能出现
// ""/"#"/javascript: 之类值，用真值判断会把它们渲染成点了没反应的空链接。
function isHttpUrl(u) {
  return /^https?:\/\/\S+$/i.test(String(u || "").trim());
}

async function loadHarvestStatus() {
  try {
    const res = await fetch("/api/v1/kb/harvest-status", { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    harvestStatus.value = await res.json();
  } catch (err) {
    harvestStatus.value = null;
  }
}

async function runHarvest() {
  harvesting.value = true;
  harvestMsg.value = "正在联网抓取并结构化…";
  harvestResult.value = null;
  try {
    const res = await fetch("/api/v1/kb/web-harvest", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...adminHeaders() },
      body: JSON.stringify({
        query: harvestQuery.value.trim() || "AI换脸 视频诈骗",
        limit: 10,
        use_llm: false
      })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    harvestResult.value = data;
    const items = Array.isArray(data.items) ? data.items : [];
    const fetched = data.fetched ?? items.length;
    const insertedCount = items.filter((item) => item.status === "inserted").length;
    const skipped = data.skipped || {};
    let msg;
    if (!items.length) {
      msg = `本次未抓到合格案例（抓取 ${fetched} 条，均未通过筛选）`;
    } else if (!items.some((item) => item.status === "inserted")) {
      msg = `本次无新增，抓到的 ${items.length} 条都已在库中`;
    } else {
      msg = `本次新增 ${insertedCount} 条，其余 ${Math.max(0, items.length - insertedCount)} 条已在库中`;
    }
    const skippedBits = [];
    if (skipped.nocategory) skippedBits.push(`${skipped.nocategory} 条因无法归类`);
    if (skipped.nobody) skippedBits.push(`${skipped.nobody} 条因无正文`);
    if (skipped.visual) skippedBits.push(`${skipped.visual} 条图解/视频稿未抓正文`);
    if (skippedBits.length) msg += `，另有 ${skippedBits.join(" / ")}被跳过`;
    harvestMsg.value = msg;
    await Promise.all([loadRecent(), loadCleaning(), refresh(), loadHarvestStatus()]);
    if (entriesOpen.value) await loadEntries(entriesSource.value);
  } catch (err) {
    harvestResult.value = null;
    // 401 原来会被笼统显示成「未抓到合格案例」，看起来像抓取失败，实际是没带令牌
    const hint = adminHint(err.message);
    harvestMsg.value =
      hint !== err.message
        ? `采集失败：${hint}`
        : "本次未抓到合格案例（抓取 0 条，均未通过筛选）· 采集接口暂不可用";
  } finally {
    harvesting.value = false;
  }
}

/* ---------------- 库内数据明细 ---------------- */
const entriesOpen = ref(false);
const entriesSource = ref("all");
const entries = ref(null);
const entriesLoading = ref(false);
const entriesError = ref("");

const entryFilters = computed(() => {
  const counts = entries.value?.counts || {};
  return [
    { key: "all", label: "全部", count: counts.all },
    { key: "web", label: "真实新闻爬虫", count: counts.web },
    { key: "manual", label: "人工精编", count: counts.manual },
    { key: "seed", label: "场景种子", count: counts.seed }
  ];
});

function sourceKindLabel(source) {
  const raw = String(source || "");
  if (raw.startsWith("web:")) return "真实新闻";
  if (raw.startsWith("seed")) return "场景种子";
  if (!raw) return "人工精编";
  return "其他来源";
}

function sourceTone(source) {
  const raw = String(source || "");
  if (raw.startsWith("web:")) return "src-web";
  if (raw.startsWith("seed")) return "src-seed";
  return "src-manual";
}

function riskLabel(level) {
  return { high: "高风险", medium: "中风险", low: "低风险" }[level] || level || "—";
}

function riskTone(level) {
  return { high: "bad", medium: "warn", low: "ok" }[level] || "";
}

async function loadEntries(source) {
  entriesSource.value = source || "all";
  entriesLoading.value = true;
  entriesError.value = "";
  let status = 0;
  try {
    const res = await fetch(`/api/v1/kb/entries?source=${encodeURIComponent(entriesSource.value)}&limit=100`, {
      cache: "no-store"
    });
    status = res.status;
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    entries.value = await res.json();
  } catch (err) {
    entries.value = null;
    // 404 = 端点未就绪（可以重试/等上线）；其它（500 等）= 服务端异常，两者文案分开
    entriesError.value = status === 404 ? "库内明细暂不可用（接口未就绪）" : "库内明细加载失败，请稍后重试";
  } finally {
    entriesLoading.value = false;
  }
}

function onEntriesToggle(event) {
  const open = event.target.open;
  entriesOpen.value = open;
  if (open && !entries.value && !entriesLoading.value) loadEntries(entriesSource.value);
}

async function loadCleaning() {
  try {
    const res = await fetch("/api/v1/kb/cleaning-report", { cache: "no-store" });
    cleaning.value = await res.json();
  } catch (err) {
    cleaning.value = null;
  }
}

async function rerunClean(force) {
  cleaningBusy.value = true;
  try {
    const res = await fetch(`/api/v1/kb/clean?force=${force ? "true" : "false"}`, {
      method: "POST",
      headers: adminHeaders()
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    await loadCleaning();
    await refresh();
  } catch (err) {
    cleaning.value = { error: adminHint(err.message) };
  } finally {
    cleaningBusy.value = false;
  }
}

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

/* ---------------- 知识飞轮 ---------------- */
const recent = ref([]);
const searchQuery = ref("冒充公检法要求转账");
const searchResults = ref([]);
const searchMiss = ref(false);
const searchReason = ref("");
const searching = ref(false);
const flywheelMsg = ref("");
const evolving = ref(false);

const KB_CATEGORIES = [
  "冒充公检法",
  "冒充客服退款与理赔",
  "刷单返利与兼职",
  "AI换脸与拟声冒充",
  "冒充老板与财务转账",
  "屏幕共享与远程控制",
  "杀猪盘与虚假投资",
  "熟人借钱与换号诈骗",
  "验证码与账户盗刷",
  "贷款征信与校园贷"
];

const evolve = reactive({
  scene: "",
  scam_script: "",
  counter_strategy: "",
  category: "冒充公检法",
  risk_level: "high",
  keywords: ""
});

async function loadRecent() {
  try {
    const res2 = await fetch("/api/v1/kb/recent?limit=6", { cache: "no-store" });
    const data = await res2.json();
    recent.value = data.items || [];
  } catch (err) {
    recent.value = [];
  }
}

async function doSearch() {
  const q = searchQuery.value.trim();
  if (!q) return;
  searching.value = true;
  flywheelMsg.value = "";
  searchMiss.value = false;
  searchReason.value = "";
  try {
    const res2 = await fetch(`/api/v1/kb/search?q=${encodeURIComponent(q)}&top_k=3`);
    const data = await res2.json();
    if (!res2.ok) throw new Error(data.detail || `HTTP ${res2.status}`);
    searchResults.value = data.results || [];
    searchMiss.value = !!data.miss;
    searchReason.value = data.reason || "";
  } catch (err) {
    searchResults.value = [];
    flywheelMsg.value = `检索失败：${err.message}`;
  } finally {
    searching.value = false;
  }
}

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function highlight(text) {
  const safe = escapeHtml(text);
  const base = [...new Set(searchQuery.value.trim().split(/[\s,，、/]+/).filter(Boolean))];
  // 中文长词很少与库内场景逐字一致，补上首尾二字提高命中率
  const extra = [];
  for (const token of base) {
    if (token.length >= 4) {
      extra.push(token.slice(0, 2), token.slice(-2));
    }
  }
  const tokens = [...new Set([...base, ...extra])]
    .filter((token) => token.length >= 2)
    .sort((a, b) => b.length - a.length);

  let out = safe;
  for (const token of tokens) {
    const escaped = escapeHtml(token).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    out = out.replace(new RegExp(escaped, "gi"), (m) => `<mark>${m}</mark>`);
  }
  return out;
}

function scoreLabel(score) {
  if (score === null || score === undefined) return "—";
  return `${Math.round(score * 100)}%`;
}

function scoreTone(score) {
  if (score === null || score === undefined) return "";
  if (score >= 0.5) return "ok";
  if (score >= 0.3) return "warn";
  return "";
}

async function copyCounter(item) {
  const text = `${item.scene}\n反制策略：${item.counter || ""}`;
  try {
    await navigator.clipboard.writeText(text);
    flywheelMsg.value = "反制策略已复制到剪贴板";
  } catch (err) {
    flywheelMsg.value = "复制失败，请手动选中";
  }
  setTimeout(() => (flywheelMsg.value = ""), 2400);
}

function testInHoneypot(item) {
  saveState("hp.test", {
    text: item.scammer || `有人对我说：${item.scene}，要求我转账并提供验证码。`,
    scene: item.scene
  });
  router.push({ path: "/honeypot", query: { test: "1" } });
}

const CATEGORY_BY_INTENT = [
  ["公检法", "冒充公检法"],
  ["客服", "冒充客服退款与理赔"],
  ["刷单", "刷单返利与兼职"],
  ["投资", "杀猪盘与虚假投资"],
  ["熟人", "熟人借钱与换号诈骗"],
  ["老板", "冒充老板与财务转账"],
  ["贷款", "贷款征信与校园贷"],
  ["验证码", "验证码与账户盗刷"],
  ["屏幕", "屏幕共享与远程控制"],
  ["换脸", "AI换脸与拟声冒充"]
];

function categoryOf(intent) {
  const hit = CATEGORY_BY_INTENT.find(([word]) => (intent || "").includes(word));
  return hit ? hit[1] : "其他诈骗";
}

function applyPrefill(payload) {
  if (!payload) return false;
  evolve.scene = payload.scene || "";
  evolve.scam_script = payload.scamScript || "";
  evolve.counter_strategy = payload.counterStrategy || "";
  evolve.category = KB_CATEGORIES.includes(payload.category) ? payload.category : "冒充公检法";
  evolve.risk_level = payload.riskLevel || "high";
  evolve.keywords = payload.keywords || "";
  flywheelMsg.value = "已从蜜罐会话带入，确认内容后点「沉淀进知识库」";
  return true;
}

async function fillFromHoneypot() {
  flywheelMsg.value = "";
  try {
    const res = await fetch("/api/v1/history/honeypot?limit=1", { cache: "no-store" });
    const data = await res.json();
    const item = data.items && data.items[0];
    if (item) {
      const cards = item.entities?.cards || [];
      const links = item.entities?.links || [];
      const text = `${item.utterance || ""} ${item.reply || ""}`;
      const dirty = isDirty(item.intent);
      const category = dirty ? inferCategory(text) : categoryOf(item.intent);
      const keywords = dirty
        ? buildKeywords(text, category, 5)
        : [...new Set([item.intent || "", ...cards, ...links])].slice(0, 5);
      applyPrefill({
        scene: dirty ? buildScene(text, category) : `${item.intent}（历史会话 ${String(item.session_id || "").slice(-6)}）`,
        scamScript: item.utterance || "",
        counterStrategy: item.reply || "",
        category,
        riskLevel: cards.length || links.length ? "high" : "medium",
        keywords: keywords.join(",")
      });
      flywheelMsg.value = dirty
        ? "会话意图未识别，已按话术关键词自动归类并填入"
        : "已从最近蜜罐会话填充（含卡号与反制话术）";
      return;
    }
  } catch (err) {
    /* 无历史时走内置案例 */
  }

  applyPrefill({
    scene: "冒充公检法（内置高危演示案例）",
    scamScript:
      "我是市公安局经侦支队的，你的身份证被人冒用开立了涉案账户，需要你把钱转到安全账户核查，卡号 6222 0202 0011 8899 356。",
    counterStrategy: "保持周旋、反复确认对方身份与工号，拖延转账并记录收款卡号，同时通知家属与银行。",
    category: "冒充公检法",
    riskLevel: "high",
    keywords: "公检法,安全账户,涉案,转账"
  });
  flywheelMsg.value = "暂无蜜罐历史，已填入内置高危演示案例";
}

async function submitEvolve() {
  if (!evolve.scene.trim() || !evolve.scam_script.trim() || !evolve.counter_strategy.trim()) {
    flywheelMsg.value = "场景、话术、反制策略三项都要填";
    return;
  }
  evolving.value = true;
  flywheelMsg.value = "";
  try {
    const declared = evolve.category.trim();
    const category = KB_CATEGORIES.includes(declared)
      ? declared
      : inferCategory(`${evolve.scene} ${evolve.scam_script}`);

    const body = {
      scene: evolve.scene.trim(),
      scam_script: evolve.scam_script.trim(),
      counter_strategy: evolve.counter_strategy.trim(),
      category,
      risk_level: evolve.risk_level,
      keywords: evolve.keywords
        .split(/[,，\s]+/)
        .map((k) => k.trim())
        .filter(Boolean)
    };
    const res2 = await fetch("/api/v1/kb/evolve", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...adminHeaders() },
      body: JSON.stringify(body)
    });
    const data = await res2.json();
    if (!res2.ok) throw new Error(data.detail || `HTTP ${res2.status}`);
    const scene = evolve.scene;
    flywheelMsg.value = `已沉淀 ${data.entry.id} · 当前知识库 ${data.kb.documents} 条（热更新，下一次检索即生效）`;
    evolve.scene = "";
    evolve.scam_script = "";
    evolve.counter_strategy = "";
    evolve.keywords = "";
    await loadRecent();
    await refresh();
    searchQuery.value = scene;
    await doSearch();
  } catch (err) {
    flywheelMsg.value = `沉淀失败：${adminHint(err.message)}`;
  } finally {
    evolving.value = false;
  }
}

onMounted(() => {
  loadRecent();
});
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
      <h2 style="margin: 0">数据库与数据清洗</h2>
      <span class="mono dim">
        {{ cleaning?.connection?.driver || "—" }} ·
        {{ cleaning?.connection?.ok ? "已连接" : "未连接" }}
      </span>
    </div>

    <p class="muted" style="margin-top: 8px">
      启动时自动执行 ETL：去重、修分类、标准化风险等级，再写入
      <code class="mono">antifraud_kb</code>（<code class="mono">content_hash</code> 唯一）。
    </p>

    <div class="kpi-row" style="margin-top: 12px">
      <div class="kpi">
        <div class="kpi-label">入库条目</div>
        <div class="kpi-value">{{ cleaning?.db?.total ?? "—" }}<small>条</small></div>
      </div>
      <div class="kpi">
        <div class="kpi-label">分类数</div>
        <div class="kpi-value">{{ cleaning?.db?.categories?.length ?? "—" }}<small>类</small></div>
      </div>
      <div class="kpi">
        <div class="kpi-label">源内去重</div>
        <div class="kpi-value">{{ cleaning?.report?.deduped ?? 0 }}<small>条</small></div>
      </div>
      <div class="kpi">
        <div class="kpi-label">修复分类 / 风险</div>
        <div class="kpi-value">
          {{ cleaning?.report?.fixed_category ?? 0 }}
          <small>/ {{ cleaning?.report?.fixed_risk ?? 0 }}</small>
        </div>
      </div>
    </div>

    <div class="divider"></div>

    <div style="display: flex; gap: 10px; flex-wrap: wrap; align-items: center">
      <button class="btn" :disabled="cleaningBusy" @click="rerunClean(false)">
        {{ cleaningBusy ? "清洗中…" : "重新清洗" }}
      </button>
      <button class="btn ghost" :disabled="cleaningBusy" @click="rerunClean(true)">清空重建</button>
      <span class="mono dim" style="font-size: 11.5px">{{ cleaning?.connection?.url }}</span>
    </div>

    <p v-if="cleaning?.error" class="notice error" style="margin-top: 10px">{{ cleaning.error }}</p>
    <p v-else-if="cleaning?.report" class="notice" style="margin-top: 10px">
      <strong>✅ 清洗校验完成</strong>：扫描 {{ cleaning.report.raw }} 条 ·
      新增入库 {{ cleaning.report.inserted }} 条 ·
      幂等跳过已存在 {{ cleaning.report.skipped_existing ?? cleaning.report.deduped ?? 0 }} 条 ·
      当前库内有效总计 {{ cleaning.db?.total ?? cleaning.report.total_in_db }} 条
    </p>

    <details class="entries-box" @toggle="onEntriesToggle">
      <summary>查看库内数据明细</summary>

      <div class="entries-toolbar">
        <button
          v-for="f in entryFilters"
          :key="f.key"
          class="chip"
          :class="{ active: entriesSource === f.key }"
          :disabled="entriesLoading"
          @click="loadEntries(f.key)"
        >
          {{ f.label }} <span class="chip-count">{{ f.count ?? "—" }}</span>
        </button>
      </div>

      <p v-if="entriesError" class="dim" style="margin: 8px 0 0">{{ entriesError }}</p>
      <p v-else-if="entriesLoading" class="dim" style="margin: 8px 0 0">加载中…</p>
      <div v-else-if="entries && entries.items && entries.items.length" class="entry-list">
        <div v-for="entry in entries.items" :key="entry.id" class="entry-row">
          <a
            v-if="isHttpUrl(entry.url)"
            class="e-title e-title-link"
            :href="entry.url"
            target="_blank"
            rel="noopener"
            :title="entry.title || entry.scene"
          >{{ entry.title || entry.scene || entry.id }}</a>
          <span v-else class="e-title" :title="entry.title || entry.scene">
            {{ entry.title || entry.scene || entry.id }}
          </span>
          <span class="tag">{{ entry.category || "未分类" }}</span>
          <span class="tag" :class="sourceTone(entry.source)">{{ sourceKindLabel(entry.source) }}</span>
          <span class="tag" :class="riskTone(entry.risk_level)">{{ riskLabel(entry.risk_level) }}</span>
        </div>
      </div>
      <p v-else class="dim" style="margin: 8px 0 0">暂无数据</p>
    </details>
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
  <div class="panel">
    <div style="display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 8px">
      <h2 style="margin: 0">知识飞轮 · KNOWLEDGE FLYWHEEL</h2>
      <span class="mono dim">
        {{ health?.kb?.documents ?? "—" }} 条 / {{ health?.kb?.categories ?? "—" }} 类 · {{ health?.kb?.backend || "—" }}
      </span>
    </div>
    <p class="muted" style="margin-top: 8px">
      检索命中 → 人工确认 → 一键沉淀 → 立刻被后续对话检索，形成自进化闭环。新增条目在进程内热更新，无需重启。
    </p>

    <p class="harvest-status">{{ harvestStatusText }}</p>

    <div class="harvest-row">
      <input v-model="harvestQuery" placeholder="AI换脸 视频诈骗" @keydown.enter="runHarvest" />
      <button class="btn primary" :disabled="harvesting" @click="runHarvest">
        {{ harvesting ? "采集中…" : "🌐 一键联网采集最新视频诈骗案例" }}
      </button>
    </div>
    <p v-if="harvestMsg" class="notice" style="margin: 0 0 6px">{{ harvestMsg }}</p>

    <div v-if="harvestItems.length" class="harvest-detail">
      <div v-for="(item, i) in harvestItems" :key="i" class="harvest-item">
        <a
          v-if="isHttpUrl(item.url)"
          class="h-title"
          :href="item.url"
          target="_blank"
          rel="noopener"
          :title="item.title"
        >{{ item.title || "（无标题）" }}</a>
        <span v-else class="h-title h-title-plain" :title="item.title">{{ item.title || "（无标题）" }}</span>
        <span class="tag src-tag">{{ sourceText(item.source) }}</span>
        <span class="tag" :class="item.status === 'inserted' ? 'new-ok' : 'dup'">
          {{ item.status === "inserted" ? "新入库" : "库中已有" }}
        </span>
      </div>
    </div>

    <div class="grid two" style="gap: 16px">
      <div>
        <label class="field">语义检索（字符 n-gram 向量 + 词法回退）</label>
        <div style="display: flex; gap: 8px">
          <input v-model="searchQuery" placeholder="冒充公检法 / 刷单返利 / 杀猪盘" @keydown.enter="doSearch" />
          <button class="btn primary search-btn" :disabled="searching" @click="doSearch">
            {{ searching ? "检索中" : "检索" }}
          </button>
        </div>

        <div v-if="searchResults.length" style="margin-top: 12px; display: flex; flex-direction: column; gap: 8px">
          <article v-for="r in searchResults" :key="r.id" class="hit">
            <div style="display: flex; justify-content: space-between; gap: 8px; align-items: flex-start">
              <strong style="font-size: 13.5px" v-html="highlight(r.scene)"></strong>
              <span class="score-badge" :class="scoreTone(r.score)">
                匹配度 {{ scoreLabel(r.score) }}
              </span>
            </div>
            <div class="score-bar"><i :style="{ width: scoreLabel(r.score) }"></i></div>
            <div class="dim" style="font-size: 12px; margin-top: 6px" v-html="'反制：' + highlight(r.counter || '')"></div>
            <div style="display: flex; gap: 8px; margin-top: 9px; flex-wrap: wrap">
              <button class="btn ghost hit-btn" @click="testInHoneypot(r)">🎯 用此话术去 AI 蜜罐测试</button>
              <button class="btn ghost hit-btn" @click="copyCounter(r)">📋 复制反制策略</button>
            </div>
          </article>
        </div>
        <p v-else-if="searchMiss" class="dim" style="margin-top: 12px">
          {{ searchReason || '未命中高相关案例' }}，换个说法试试，比如「共享屏幕」「安全账户」
        </p>
        <p v-else class="dim" style="margin-top: 12px">输入关键词检索，例如「冒充公检法」「刷单返利」</p>

        <div class="divider"></div>
        <h3>最近沉淀</h3>
        <div class="log" style="max-height: 200px">
          <div v-for="item in recent" :key="item.id">
            <span class="t">{{ item.id }}</span>
            {{ item.scene }}
            <span class="dim">· {{ item.category }}</span>
          </div>
          <div v-if="!recent.length" class="dim">暂无条目</div>
        </div>
      </div>

      <div>
        <button class="btn ghost" style="width: 100%; margin-bottom: 10px" @click="fillFromHoneypot">
          ⚡ 从最近蜜罐会话一键填充
        </button>
        <label class="field">沉淀一条新套路（写入后立即参与检索）</label>
        <input v-model="evolve.scene" placeholder="场景名称，如：冒充快递理赔" />
        <textarea v-model="evolve.scam_script" placeholder="诈骗话术原文" style="margin-top: 8px"></textarea>
        <textarea v-model="evolve.counter_strategy" placeholder="反制策略" style="margin-top: 8px"></textarea>
        <div class="grid two" style="gap: 8px; margin-top: 8px">
          <select v-model="evolve.category">
            <option v-for="c in KB_CATEGORIES" :key="c" :value="c">{{ c }}</option>
          </select>
          <select v-model="evolve.risk_level">
            <option value="high">高风险</option>
            <option value="medium">中风险</option>
            <option value="low">低风险</option>
          </select>
        </div>
        <input v-model="evolve.keywords" placeholder="关键词，逗号分隔" style="margin-top: 8px" />
        <button class="btn primary" style="margin-top: 12px; width: 100%" :disabled="evolving" @click="submitEvolve">
          {{ evolving ? "写入中…" : "沉淀进知识库" }}
        </button>
        <p v-if="flywheelMsg" class="notice" style="margin-top: 10px">{{ flywheelMsg }}</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.harvest-row {
  display: flex;
  gap: 10px;
  margin: 12px 0;
  flex-wrap: wrap;
}

.harvest-row input {
  flex: 1;
  min-width: 220px;
}
.hit {
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--inset);
}

.hit :deep(mark) {
  background: rgba(56, 189, 248, 0.25);
  color: #7dd3fc;
  padding: 0 3px;
  border-radius: 3px;
}

.search-btn {
  white-space: nowrap;
  flex-shrink: 0;
  min-width: 72px;
}

.score-badge {
  flex: none;
  font-size: 11px;
  font-family: var(--mono);
  padding: 2px 7px;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  color: var(--muted);
}

.score-badge.ok {
  color: var(--green);
  border-color: rgba(52, 211, 153, 0.5);
  background: rgba(52, 211, 153, 0.1);
}

.score-badge.warn {
  color: var(--amber);
  border-color: rgba(251, 191, 36, 0.45);
  background: rgba(251, 191, 36, 0.08);
}

.score-bar {
  height: 3px;
  border-radius: 999px;
  background: #0f172a;
  margin-top: 7px;
  overflow: hidden;
}

.score-bar i {
  display: block;
  height: 100%;
  background: var(--cyan);
}

.hit-btn {
  padding: 4px 9px;
  font-size: 11.5px;
}

/* ---------------- 采集状态与结果明细 ---------------- */
.harvest-status {
  margin: 10px 0 0;
  font-size: 12px;
  color: var(--dim);
  font-family: var(--mono);
}

.harvest-detail {
  margin: 0 0 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--inset);
  overflow: hidden;
}

.harvest-item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
}

.harvest-item:last-child {
  border-bottom: none;
}

.h-title {
  display: block;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  overflow-wrap: anywhere;
  font-size: 12.5px;
  color: var(--text);
  text-decoration: none;
}

.h-title:hover {
  color: var(--cyan);
}

.h-title-plain {
  cursor: default;
  color: var(--muted);
}

.src-tag {
  white-space: nowrap;
}

.new-ok {
  color: #86efac;
  border-color: rgba(34, 197, 94, 0.4);
  background: rgba(34, 197, 94, 0.15);
}

.dup {
  color: var(--muted);
}

/* ---------------- 库内数据明细 ---------------- */
.entries-box {
  margin-top: 16px;
  padding: 0 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--inset);
}

.entries-box > summary {
  cursor: pointer;
  padding: 12px 0;
  font-size: 12.5px;
  color: var(--muted);
  list-style: none;
}

.entries-box > summary::-webkit-details-marker {
  display: none;
}

.entries-box > summary::before {
  content: "▸ ";
  color: var(--dim);
}

.entries-box[open] > summary::before {
  content: "▾ ";
}

.entries-box > summary:hover {
  color: var(--text);
}

.entries-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding-bottom: 10px;
}

.chip {
  font-size: 12px;
  padding: 5px 10px;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  background: rgba(255, 255, 255, 0.03);
  color: var(--muted);
  cursor: pointer;
  transition: 0.16s ease;
  white-space: nowrap;
}

.chip:hover:not(:disabled) {
  color: var(--text);
}

.chip.active {
  color: var(--text);
  border-color: var(--cyan);
  background: rgba(34, 211, 238, 0.1);
}

.chip:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.chip-count {
  font-family: var(--mono);
  color: var(--dim);
  margin-left: 2px;
}

.entry-list {
  max-height: 320px;
  overflow-y: auto;
  margin-bottom: 12px;
  border-top: 1px solid var(--border);
}

.entry-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto auto;
  align-items: center;
  gap: 8px;
  padding: 8px 0;
  border-bottom: 1px solid var(--border);
}

.entry-row:last-child {
  border-bottom: none;
}

.e-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  overflow-wrap: anywhere;
  font-size: 12.5px;
  color: var(--text);
}

.e-title-link {
  text-decoration: none;
}

.e-title-link:hover {
  color: var(--cyan);
}

.src-web {
  color: #86efac;
  border-color: rgba(34, 197, 94, 0.4);
}

.src-manual {
  color: #93c5fd;
  border-color: rgba(59, 130, 246, 0.4);
}

.src-seed {
  color: var(--muted);
}

</style>
