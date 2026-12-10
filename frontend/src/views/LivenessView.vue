<script setup>
import { computed, onActivated, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import ReportModal from "../components/ReportModal.vue";
import ImageForensics from "./ImageForensics.vue";
import { loadState, saveState, clearState } from "../composables/usePersist";
import {
  actionsOf,
  bannerOf,
  complianceLineOf,
  copySummaryOf,
  explainLiveness,
  levelOfScore,
  riskActionOf,
  sufficiencyOf
} from "../composables/verdict";
import { copyToClipboard } from "../composables/useClipboard";

const router = useRouter();

const file = ref(null);
const fileName = ref("");
const loading = ref(false);
const stage = ref("");
const error = ref("");
const result = ref(loadState("liveness.result", null));
const history = ref([]);
const reportOpen = ref(false);
const reportHash = ref("");
const sealing = ref(false);
const toast = ref("");
const dragging = ref(false);
const copied = ref(false);


/* ---------------- 解析流水线可视化 ---------------- */
const PIPELINE_NAMES = [
  "视频解码与预处理",
  "抽帧与人脸 ROI 定位",
  "rPPG 生理信号提取",
  "MediaPipe 物理破防扫描",
  "多模态加权融合与结论"
];

const pipeline = reactive({
  active: false,
  done: false,
  elapsedMs: 0,
  estimateMs: 12000,
  steps: PIPELINE_NAMES.map((name, i) => ({ id: i + 1, name, ms: 0, detail: "", status: "pending" })),
  logs: []
});
let pipelineTimer = null;
let pipelineStart = 0;

function pipelineLog(text) {
  const t = ((Date.now() - pipelineStart) / 1000).toFixed(1);
  pipeline.logs.push(`[${t.padStart(5, "0")}s] ${text}`);
  if (pipeline.logs.length > 40) pipeline.logs.shift();
}

function startPipeline() {
  stopPipelineTimer();
  pipeline.active = true;
  pipeline.done = false;
  pipeline.elapsedMs = 0;
  pipeline.logs = [];
  pipeline.steps = PIPELINE_NAMES.map((name, i) => ({ id: i + 1, name, ms: 0, detail: "", status: "pending" }));
  pipelineStart = Date.now();
  pipelineLog("开始解析视频，截取前 15 秒核心片段");
  pipeline.steps[0].status = "running";
  pipelineTimer = setInterval(() => {
    pipeline.elapsedMs = Date.now() - pipelineStart;
    const ratio = Math.min(0.95, pipeline.elapsedMs / Math.max(4000, pipeline.estimateMs));
    const activeIdx = Math.min(4, Math.floor(ratio * 5));
    pipeline.steps.forEach((step, i) => {
      if (i < activeIdx) step.status = "done";
      else if (i === activeIdx) step.status = "running";
    });
    if (activeIdx >= 1 && !pipeline.logs.some((l) => l.includes("ROI"))) pipelineLog("OpenCV 抽帧完成，定位额头 / 双颊 ROI");
    if (activeIdx >= 2 && !pipeline.logs.some((l) => l.includes("带通"))) pipelineLog("0.7–3.5 Hz 带通滤波，FFT 提取心率峰值");
    if (activeIdx >= 3 && !pipeline.logs.some((l) => l.includes("MediaPipe"))) pipelineLog("MediaPipe 逐帧扫描关键点与遮挡");
    if (activeIdx >= 4 && !pipeline.logs.some((l) => l.includes("加权"))) pipelineLog("物理 70% + 信号质量 30% 加权融合");
  }, 400);
}

function stopPipelineTimer() {
  if (pipelineTimer) {
    clearInterval(pipelineTimer);
    pipelineTimer = null;
  }
}

function finishPipeline(result) {
  stopPipelineTimer();
  pipeline.active = false;
  pipeline.done = true;
  const steps = result?.pipeline_steps || [];
  if (steps.length) {
    pipeline.steps = steps.map((s) => ({ ...s, status: "done" }));
    const total = steps.reduce((acc, s) => acc + s.ms, 0);
    pipeline.elapsedMs = total;
    pipeline.estimateMs = Math.max(4000, total);
  } else {
    pipeline.steps.forEach((s) => (s.status = "done"));
  }
  pipelineLog(`解析完成，共 ${pipeline.steps.length} 步`);
}

/* ---------------- 主动物理破防挑战 ---------------- */
const mode = ref(loadState("liveness.mode", "video") === "image" ? "image" : "video");
watch(mode, (value) => saveState("liveness.mode", value));

const CHALLENGE_ACTIONS = [
  { id: "nose", title: "捏鼻子 / 按压鼻梁", desc: "观察鼻梁阴影与手指边缘是否穿模、糊成一团。" },
  { id: "palm", title: "手掌遮脸晃动", desc: "观察 AI 换脸是否瞬间掉帧、闪现原脸或五官扭曲。" },
  { id: "side", title: "大角度侧头（≥45°）", desc: "观察下颌线与耳部轮廓是否出现锯齿或贴图脱落。" },
  { id: "mouth", title: "快速张嘴/眨眼 + 强光扫脸", desc: "检验面部反光与口腔内部是否自然。" }
];

const challenge = reactive({
  checked: [],
  verdict: "",
  phrase: ""
});

const PHRASES = [
  "请用左手捏住鼻子，同时向右转头 45 度，说一句「今天天气不错」。",
  "请用手掌快速遮住半张脸再移开，连续做三次。",
  "请把脸贴近镜头，张嘴并眨两下眼，然后慢慢向左转头。",
  "请用手比一个数字 3 放在鼻梁前，保持三秒不要动。",
  "请用强光（手机手电筒）从左到右扫过面部，同时说「我是本人」。"
];

function toggleChallenge(id) {
  const idx = challenge.checked.indexOf(id);
  if (idx >= 0) challenge.checked.splice(idx, 1);
  else challenge.checked.push(id);
}

async function randomPhrase() {
  const pick = PHRASES[Math.floor(Math.random() * PHRASES.length)];
  challenge.phrase = pick;
  try {
    await navigator.clipboard.writeText(pick);
    toast.value = "破防口令已生成并复制";
  } catch (err) {
    toast.value = "破防口令已生成（复制失败，请手动选中）";
  }
  setTimeout(() => (toast.value = ""), 2200);
}

const challengeVerdictText = computed(() => {
  if (challenge.verdict === "refuse") return "对方拒绝配合 —— 典型换脸特征";
  if (challenge.verdict === "artifact") return "出现穿模伪影 —— 高度疑似合成";
  if (challenge.verdict === "pass") return "动作自然通过 —— 支持真人判断";
  return "";
});

const pipelineProgress = computed(() =>
  pipeline.done ? 100 : Math.min(95, Math.round((pipeline.elapsedMs / Math.max(4000, pipeline.estimateMs)) * 100))
);

const effectiveRisk = computed(() => {
  const base = result.value?.risk_score ?? 0;
  if (challenge.verdict === "artifact") return Math.max(base, 85);
  if (challenge.verdict === "refuse") return Math.max(base, 70);
  return base;
});

const challengeLevel = computed(() => {
  if (challenge.verdict === "refuse") return "极高风险";
  if (challenge.verdict === "artifact") return "确认换脸";
  if (challenge.verdict === "pass") return "动作通过";
  return "";
});

const challengeAdvice = computed(() => {
  if (challenge.verdict === "refuse") {
    return "先挂断。用你原本就知道的号码回拨核实，不要用对方提供的任何联系方式继续沟通。";
  }
  if (challenge.verdict === "artifact") {
    return "立即挂断并录屏保存。不要转账，把视频、对方账号和聊天记录一起提交给平台或警方。";
  }
  if (challenge.verdict === "pass") {
    return "动作通过只说明这一环节没露破绽。转账前仍需换渠道核实：回拨、当面，或问只有本人知道的事。";
  }
  return "";
});

async function sealChallenge() {
  if (!challenge.verdict) return;
  if (result.value) {
    await sealToEvidence();
    return;
  }
  sealing.value = true;
  try {
    const actions = CHALLENGE_ACTIONS.filter((a) => challenge.checked.includes(a.id)).map((a) => a.title);
    const body = {
      kind: "人工复核意见",
      content: [
        `主动物理破防：${challengeLevel.value}（${challengeVerdictText.value}）`,
        actions.length ? `已要求动作：${actions.join("、")}` : "未记录动作",
        challenge.phrase ? `使用口令：${challenge.phrase}` : "未生成口令",
        `建议风险 ${effectiveRisk.value}`
      ].join("；"),
      operator: "analyst-01"
    };
    const res = await fetch("/api/v1/evidence/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    toast.value = `破防结果已固化为第 ${data.item.index} 块证据`;
    setTimeout(() => (toast.value = ""), 2600);
  } catch (err) {
    error.value = `固化失败：${err.message}`;
  } finally {
    sealing.value = false;
  }
}


const canRun = computed(() => !!file.value && !loading.value);

function acceptFile(f) {
  if (!f) return;
  file.value = f;
  fileName.value = f.name;
  error.value = "";
}

function onDrop(event) {
  dragging.value = false;
  const f = event.dataTransfer?.files?.[0];
  if (f) acceptFile(f);
}

function pick(event) {
  const f = event.target.files?.[0];
  if (!f) return;
  file.value = f;
  fileName.value = f.name;
  error.value = "";
}

const samples = ref([]);
const activeSample = ref("");

async function loadSamples() {
  try {
    const res = await fetch("/api/v1/samples", { cache: "no-store" });
    const data = await res.json();
    samples.value = data.items || [];
  } catch (err) {
    samples.value = [];
  }
}

async function runSample(item) {
  if (loading.value) return;
  error.value = "";
  activeSample.value = item.id;
  try {
    const res = await fetch(item.url || `/samples/${item.file}`, { cache: "no-store" });
    if (!res.ok) throw new Error("样本读取失败，请检查服务端是否内置了该样本");
    const blob = await res.blob();
    file.value = new File([blob], item.file, { type: "video/mp4" });
    fileName.value = `${item.file}（内置样本 · ${item.name}）`;
    await detect();
  } catch (err) {
    error.value = err.message || String(err);
  }
}

async function runDemo() {
  error.value = "";
  stage.value = "拉取演示样本…";
  try {
    const res = await fetch("/samples/face_sample_12s.mp4", { cache: "no-store" });
    if (!res.ok) throw new Error("服务端未内置演示样本，请手动上传视频");
    const blob = await res.blob();
    file.value = new File([blob], "face_sample_12s.mp4", { type: "video/mp4" });
    fileName.value = "face_sample_12s.mp4（内置样本）";
    await detect();
  } catch (err) {
    error.value = err.message || String(err);
    stage.value = "";
  }
}

async function detect() {
  if (!file.value) return;
  loading.value = true;
  error.value = "";
  result.value = null;
  stage.value = "上传并解码视频…";
  startPipeline();

  const body = new FormData();
  body.append("file", file.value);

  const timer = setTimeout(() => {
    stage.value = "rPPG 提取心跳 + MediaPipe 逐帧比对…";
  }, 1200);

  try {
    const res = await fetch("/api/v1/detect/video", { method: "POST", body });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    result.value = data;
    finishPipeline(data);
    saveState("liveness.result", data);
    stage.value = "";
    loadHistory();
  } catch (err) {
    error.value = err.message || String(err);
    stage.value = "";
    stopPipelineTimer();
    pipelineLog("解析失败：" + (err.message || err));
  } finally {
    clearTimeout(timer);
    loading.value = false;
  }
}

async function loadHistory() {
  try {
    const res = await fetch("/api/v1/history/videos?limit=8", { cache: "no-store" });
    const data = await res.json();
    history.value = data.items || [];
  } catch (err) {
    history.value = [];
  }
}

function restore(item) {
  if (!item.payload) return;
  result.value = item.payload;
  saveState("liveness.result", item.payload);
  toast.value = `已回看 ${item.filename || item.request_id}`;
  setTimeout(() => (toast.value = ""), 2000);
}

async function sealToEvidence() {
  if (!result.value) return;
  sealing.value = true;
  try {
    const r = result.value;
    const body = {
      kind: "鉴伪结论",
      content: [
        `视频 ${fileName.value || r.request_id} 综合风险 ${r.risk_score}（${r.verdict}）`,
        `心率 ${r.liveness.bpm} BPM，SNR ${r.liveness.snr_db} dB，信号质量 ${(r.liveness.quality * 100).toFixed(0)}%`,
        `物理破防：${r.physical ? r.physical.verdict : "未取得结果"}`,
        challenge.verdict ? `人工挑战：${challengeVerdictText.value}` : "人工挑战：未执行",
        `综合风险（含人工复核）：${effectiveRisk.value}`
      ].join("；"),
      operator: "analyst-01"
    };
    const res = await fetch("/api/v1/evidence/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    router.push({ path: "/evidence", query: { sealed: data.item.index } });
  } catch (err) {
    error.value = `固化失败：${err.message}`;
  } finally {
    sealing.value = false;
  }
}

function toHoneypot() {
  if (result.value) {
    saveState("hp.context", {
      risk: result.value.risk_score,
      verdict: result.value.verdict,
      bpm: result.value.liveness.bpm,
      filename: fileName.value || result.value.request_id
    });
  }
  router.push({ path: "/honeypot", query: { from: "liveness" } });
}

async function openFullReport() {
  try {
    const res = await fetch("/api/v1/evidence/list?limit=1", { cache: "no-store" });
    const data = await res.json();
    reportHash.value = data.head_hash || "";
  } catch (err) {
    reportHash.value = "";
  }
  reportOpen.value = true;
}

function resetAll() {
  clearState("liveness.result");
  result.value = null;
  file.value = null;
  fileName.value = "";
  error.value = "";
}

const riskColor = computed(() => {
  const r = result.value?.risk_score ?? 0;
  if (r >= 60) return "var(--red)";
  if (r >= 30) return "var(--amber)";
  return "var(--green)";
});

const riskTag = computed(() => {
  const r = result.value?.risk_score ?? 0;
  if (r >= 60) return "bad";
  if (r >= 30) return "warn";
  return "ok";
});

const plain = computed(() => {
  if (!result.value) return null;
  // 四段式：① 横幅按「含人工挑战后的建议风险」定性 ② 人话解释带具体数值 ③ 按档位给动作
  // 后端判数据不足时降级到第 4 档（不显示风险分，避免被读成「安全」）
  const insufficient = sufficiencyOf(result.value).level === "insufficient";
  // 静态图 / 冻结帧同时具备「样本不足」与「高风险」两种属性：风险已经判到高位时
  // 仍按高风险告警，避免把明确的攻击画面说成「没查清」；低/中分才降级为「暂无法判断」
  const level =
    insufficient && !challenge.verdict && Number(effectiveRisk.value) < 60
      ? "insufficient"
      : levelOfScore(effectiveRisk.value);
  const reasons = sufficiencyOf(result.value).reasons.map((reason) => `这次没能下结论：${reason}`);
  const why = [...reasons, ...explainLiveness(result.value)];
  return {
    ...bannerOf(level),
    level,
    scoreText: level === "insufficient" ? "暂无法判断" : effectiveRisk.value,
    why: why.slice(0, 3),
    actions: actionsOf(level)
  };
});

const physicalRisk = computed(() => Number(result.value?.physical?.risk_score ?? 50));
const qualityGap = computed(() => Number(((1 - (result.value?.liveness?.quality ?? 1)) * 100).toFixed(1)));
const physicalPart = computed(() => Number((physicalRisk.value * 0.7).toFixed(1)));
const gapPart = computed(() => Number((qualityGap.value * 0.3).toFixed(1)));

function toPath(arr, width = 600, height = 140) {
  if (!arr || arr.length < 2) return "";
  const max = Math.max(...arr.map((v) => Math.abs(v))) || 1;
  const step = width / (arr.length - 1);
  return arr
    .map((v, i) => `${i ? "L" : "M"}${(i * step).toFixed(1)},${(height / 2 - (v / max) * (height / 2 - 10)).toFixed(1)}`)
    .join(" ");
}

const wavePath = computed(() => toPath(result.value?.signal?.wave));
const refPath = computed(() => toPath(result.value?.signal?.reference));
const barStep = computed(() => 600 / Math.max(1, result.value?.signal?.spectrum?.mags?.length || 1));
const peakX = computed(() => {
  const spec = result.value?.signal?.spectrum;
  if (!spec?.freqs?.length) return 0;
  let idx = 0;
  let dist = Infinity;
  spec.freqs.forEach((f, i) => {
    const d = Math.abs(f - spec.peak_hz);
    if (d < dist) {
      dist = d;
      idx = i;
    }
  });
  return (idx + 0.5) * barStep.value;
});

const reportSections = computed(() => {
  if (!result.value) return [];
  const r = result.value;
  const plainVal = plain.value || { title: "", why: [], actions: [] };
  const physicalLines = r.physical
    ? [
        `物理风险 ${r.physical.risk_score}：${r.physical.verdict}`,
        ...r.physical.events.slice(0, 5).map((e) => `${e.t}s ${e.kind}：${e.detail}`)
      ]
    : ["本次未取得物理检测结果"];
  return [
    { title: "一句话结论", lines: [plainVal.title] },
    { title: "通俗分析要点", lines: plainVal.why },
    { title: "下一步建议", lines: plainVal.actions },
    {
      title: "案件摘要",
      tech: true,
      lines: [
        `检材：${fileName.value || r.request_id}`,
        `检测时间：${new Date().toLocaleString()}，请求号 ${r.request_id}`,
        `结论：${r.verdict}（综合风险 ${r.risk_score}）`
      ]
    },
    {
      title: "活体鉴伪摘要",
      tech: true,
      lines: [
        `综合风险 ${r.risk_score}（${r.verdict}）`,
        `心率 ${r.liveness.bpm} BPM，信噪比 ${r.liveness.snr_db} dB，信号质量 ${(r.liveness.quality * 100).toFixed(0)}%`,
        `分析帧数 ${r.liveness.frames}，耗时 ${r.elapsed_ms} ms，请求号 ${r.request_id}`
      ]
    },
    { title: "物理破防事件", tech: true, lines: physicalLines }
  ];
});

// 合规留痕 / 结论复制 / 服务端 PDF：数据全部来自后端返回值，前端只负责拼展示
const reportId = computed(() => result.value?.request_id || "");
const kindLabel = "视频活体鉴伪";
// 存证状态按事实写：视频检测只落 video_detections 检测记录表（无 hash 字段），不写
// judicial_evidences 证据链；证据链要用户点「一键固化」才新增一块。弹窗里那个哈希盒
// 明确标了「链头指纹」，是整条链的锚点，不能拿它冒充**本次**结果的存证。
const evidenceState = "未生成存证指纹";
const complianceLine = computed(() =>
  complianceLineOf({
    reportId: reportId.value,
    detectedAt: result.value?.detected_at,
    kindLabel,
    evidenceState
  })
);
const copySummary = computed(() => {
  if (!result.value || !plain.value) return "";
  return copySummaryOf({
    reportId: reportId.value,
    detectedAt: result.value.detected_at,
    kindLabel,
    level: plain.value.level,
    reasons: plain.value.why,
    action: riskActionOf(plain.value.level)
  });
});
const pdfUrl = computed(() =>
  reportId.value ? `/api/v1/report/pdf?kind=video&request_id=${encodeURIComponent(reportId.value)}` : ""
);

async function copyConclusion() {
  const ok = await copyToClipboard(copySummary.value);
  copied.value = ok;
  toast.value = ok ? "简明结论已复制，可直接粘贴到工单或转发" : "复制失败，请手动选中下方文字";
  setTimeout(() => {
    copied.value = false;
    toast.value = "";
  }, 2400);
}

onMounted(() => {
  loadSamples();
  loadHistory();
});

onActivated(() => {
  loadHistory();
});

onUnmounted(() => {
  stopPipelineTimer();
});
</script>

<template>
  <section class="page-head">
    <div class="eyebrow">LIVENESS · PHYSICAL BREAK</div>
    <h1>活体与物理破防鉴伪</h1>
    <p class="lead">
      上传一段正脸视频（≤ 500MB，≤ 15 秒），系统先做 rPPG 心跳提取，再用 MediaPipe 逐帧检查侧脸、
      遮挡与关键点跳变，最后加权给出综合风险分。照片和截图则走 ELA、EXIF 与边缘伪影取证，
      两种模式都给出大白话结论。
    </p>
  </section>

  <div class="mode-tabs">
    <button :class="{ active: mode === 'video' }" @click="mode = 'video'">🎬 视频活体鉴伪</button>
    <button :class="{ active: mode === 'image' }" @click="mode = 'image'">🖼️ 照片与截图鉴伪</button>
  </div>

  <div v-show="mode === 'video'">
  <div class="grid two">
    <div class="panel">
      <h2>① 选择样本</h2>

      <label class="field">上传视频（mp4 / mov / avi / mkv / webm）</label>
      <div
        class="dropzone"
        :class="{ dragging }"
        @dragover.prevent="dragging = true"
        @dragleave.prevent="dragging = false"
        @drop.prevent="onDrop"
      >
        <input type="file" accept="video/*" @change="pick" />
        <div class="dz-icon">⬆</div>
        <div class="dz-title">{{ fileName || "点击选择视频，或直接把文件拖进来" }}</div>
        <div class="dz-hint">≤ 500MB · 正脸、光线均匀、时长 3–15 秒效果最佳</div>
      </div>

      <div class="divider"></div>

      <div style="display: flex; gap: 10px; flex-wrap: wrap">
        <button class="btn primary" :disabled="!canRun" @click="detect">
          {{ loading ? "分析中…" : "开始鉴伪" }}
        </button>
        <button class="btn ghost" :disabled="!result" @click="resetAll">清空结果</button>
      </div>

      <div class="divider"></div>

      <div style="display: flex; justify-content: space-between; align-items: baseline; gap: 8px">
        <h3 style="margin: 0">内置对照样本库</h3>
        <span class="dim" style="font-size: 11.5px">{{ samples.length }} 个 · 点击即自动鉴伪</span>
      </div>
      <p class="dim" style="font-size: 12px; margin: 6px 0 10px">
        2 个正常、6 个异常。同一套算法各跑一遍，能直接看出「真人」和「换脸 / 异常」的分差。
      </p>

      <div class="sample-grid">
        <button
          v-for="s in samples"
          :key="s.id"
          class="sample-card"
          :class="[s.kind, { active: activeSample === s.id, busy: loading && activeSample === s.id }]"
          :disabled="loading"
          :title="s.desc"
          @click="runSample(s)"
        >
          <span class="s-badge">{{ s.kind === "normal" ? "正常" : "异常" }}</span>
          <span class="s-name">{{ s.name }}</span>
          <span class="s-meta">{{ s.expected }} · {{ s.size_mb }} MB</span>
        </button>
      </div>
      <p v-if="!samples.length" class="dim" style="font-size: 12px">
        样本库未加载（服务端缺少 data/samples），可手动上传视频。
      </p>

      <p v-if="fileName" class="mono" style="margin-top: 12px">已选：{{ fileName }}</p>
      <p v-if="stage" class="notice" style="margin-top: 12px">{{ stage }}</p>
      <p v-if="error" class="notice error" style="margin-top: 12px">{{ error }}</p>
      <p v-if="toast" class="notice" style="margin-top: 12px">{{ toast }}</p>

      <div class="divider"></div>
      <h3>判定口径</h3>
      <table class="mini">
        <tr><th>综合风险</th><td>&lt; 30 低风险 · 30–60 中风险 · ≥ 60 高风险</td></tr>
        <tr><th>权重</th><td>物理破防 70% + 信号质量缺口 30%</td></tr>
        <tr><th>强证据</th><td>关键点跳变 ≥8 次 / 人脸丢失 ≥20% / 遮挡 ≥1.5 秒 会直接抬升风险</td></tr>
        <tr><th>无生理信号</th><td>画面几乎无变化时判高风险（静态图 / 冻结帧）</td></tr>
        <tr><th>心率区间</th><td>0.7–3.5 Hz（42–210 BPM）</td></tr>
      </table>
    </div>

    <div class="panel">
      <h2>② 检测结果</h2>

      <div v-if="!result && !loading" class="dim" style="padding: 40px 0; text-align: center">
        还没有结果，先选一个视频，或点「一键加载演示样本」
      </div>

      <div v-if="loading" class="dim" style="padding: 40px 0; text-align: center">
        正在分析，首次运行需要加载 MediaPipe 模型…
      </div>

      <div v-if="pipeline.active || pipeline.done" class="pipeline">
        <div class="pipe-head">
          <span class="pipe-title">实时解析流水线</span>
          <span class="mono dim">{{ (pipeline.elapsedMs / 1000).toFixed(1) }} s</span>
        </div>
        <div class="pipe-bar"><div :style="{ width: pipelineProgress + '%' }"></div></div>
        <div class="pipe-steps">
          <div v-for="step in pipeline.steps" :key="step.id" class="pipe-step" :class="step.status">
            <span class="lamp"></span>
            <span class="idx">{{ String(step.id).padStart(2, "0") }}</span>
            <span class="name">{{ step.name }}</span>
            <span class="ms">{{ step.ms ? step.ms + " ms" : "" }}</span>
          </div>
        </div>
        <div class="log pipe-log">
          <div v-for="(line, i) in pipeline.logs" :key="i">{{ line }}</div>
        </div>
      </div>

      <template v-if="result">
        <p v-if="plain" class="compliance-line">{{ complianceLine }}</p>

        <div v-if="plain" class="vbanner" :class="plain.tone">
          <span class="vb-icon">{{ plain.icon }}</span>
          <strong class="vb-title">{{ plain.title }}</strong>
          <span class="vb-score">{{ plain.scoreText }}</span>
        </div>

        <section v-if="plain" class="vsec">
          <h3>为什么这么判</h3>
          <ul class="vpoints">
            <li v-for="(line, i) in plain.why" :key="i">{{ line }}</li>
            <li v-if="challengeVerdictText">人工挑战：{{ challengeVerdictText }} · 建议风险 {{ effectiveRisk }}</li>
          </ul>
        </section>

        <section v-if="plain" class="vsec">
          <h3>现在该怎么办</h3>
          <p class="risk-action" :class="plain.level">📌 {{ riskActionOf(plain.level) }}</p>
          <ol class="vactions">
            <li v-for="(line, i) in plain.actions" :key="i">{{ line }}</li>
          </ol>
        </section>

        <div class="flow-actions">
          <button class="btn" :disabled="sealing" @click="sealToEvidence">
            {{ sealing ? "固化中…" : "➡️ 一键固化到司法举证" }}
          </button>
          <button class="btn ghost" @click="copyConclusion">
            {{ copied ? "✅ 已复制" : "📋 一键复制简明结论" }}
          </button>
          <button class="btn ghost" @click="toHoneypot">🍯 转入 AI 蜜罐反制</button>
          <button class="btn ghost" @click="openFullReport">📄 一键生成完整取证报告</button>
        </div>

        <details class="vtech">
          <summary>展开专业技术与司法存证详情</summary>
          <div class="divider"></div>

        <div style="display: flex; align-items: baseline; gap: 12px">
          <div class="kpi-value" style="font-size: 40px; color: riskColor">
            {{ effectiveRisk }}
          </div>
          <div>
            <div class="tag" :class="riskTag">{{ result.verdict }}</div>
            <div class="dim" style="font-size: 12px; margin-top: 6px">
              耗时 {{ result.elapsed_ms }} ms · request {{ result.request_id }}
            </div>
          </div>
        </div>

        <div style="height: 8px; border-radius: 999px; background: var(--inset); margin: 14px 0 18px; overflow: hidden">
          <div
            :style="{
              width: result.risk_score + '%',
              height: '100%',
              background: riskColor,
              transition: 'width .5s ease'
            }"
          ></div>
        </div>

        <div class="kpi-row" style="grid-template-columns: repeat(2, minmax(0, 1fr))">
          <div class="kpi">
            <div class="kpi-label">心率 BPM</div>
            <div class="kpi-value">{{ result.liveness.bpm }}<small>bpm</small></div>
          </div>
          <div class="kpi">
            <div class="kpi-label">信噪比 SNR</div>
            <div class="kpi-value">{{ result.liveness.snr_db }}<small>dB</small></div>
          </div>
          <div class="kpi">
            <div class="kpi-label">信号质量</div>
            <div class="kpi-value">{{ (result.liveness.quality * 100).toFixed(0) }}<small>%</small></div>
          </div>
          <div class="kpi">
            <div class="kpi-label">分析帧数</div>
            <div class="kpi-value">{{ result.liveness.frames }}<small>帧</small></div>
          </div>
        </div>

        <div class="divider"></div>

        <h3>风险拆解</h3>
        <div class="breakdown">
          <div class="row">
            <span>物理破防 {{ physicalRisk }}</span>
            <span class="dim">× 70%</span>
            <strong>{{ physicalPart }}</strong>
          </div>
          <div class="row">
            <span>信号质量缺口 {{ qualityGap }}</span>
            <span class="dim">× 30%</span>
            <strong>{{ gapPart }}</strong>
          </div>
          <div class="row total">
            <span>综合风险（加权后）</span>
            <span></span>
            <strong :style="{ color: riskColor }">{{ result.risk_score }}</strong>
          </div>
        </div>

        <div class="divider"></div>

        <h3>rPPG 波形与频谱</h3>
        <template v-if="result.signal">
          <svg viewBox="0 0 600 140" class="chart" preserveAspectRatio="none">
            <path :d="wavePath" fill="none" stroke="#22d3ee" stroke-width="1.6" />
            <path :d="refPath" fill="none" stroke="#8b5cf6" stroke-width="1.2" stroke-dasharray="4 4" />
          </svg>
          <div class="legend">
            <span class="line cyan"></span>实测脉搏波
            <span class="line violet"></span>参考波（虚线）
          </div>

          <svg viewBox="0 0 600 110" class="chart" preserveAspectRatio="none" style="margin-top: 8px">
            <g v-for="(m, i) in result.signal.spectrum.mags" :key="i">
              <rect
                :x="i * barStep"
                :y="100 - m * 88"
                :width="Math.max(2, barStep - 2)"
                :height="m * 88"
                fill="rgba(34, 211, 238, 0.55)"
              />
            </g>
            <line :x1="peakX" y1="0" :x2="peakX" y2="100" stroke="#f87171" stroke-width="1" stroke-dasharray="3 3" />
          </svg>
          <div class="legend">
            频谱峰值 <strong>{{ (result.signal.spectrum.peak_hz * 60).toFixed(0) }}</strong> BPM
            <span class="dim">（0.5–3.5 Hz 频段内最大幅值）</span>
          </div>
        </template>
        <p v-else class="dim">本次未返回波形数据（rPPG 降级或信号不足）</p>

        <div class="divider"></div>

        <h3>物理破防事件</h3>
        <p v-if="!result.physical" class="dim">本次未拿到物理检测结果</p>
        <template v-else>
          <p class="muted" style="font-size: 13px">
            {{ result.physical.verdict }} · 物理风险 {{ result.physical.risk_score }} · 分析
            {{ result.physical.frames }} 帧
          </p>
          <table v-if="result.physical.events.length" class="mini">
            <thead>
              <tr><th>时间</th><th>类型</th><th>说明</th><th>级别</th></tr>
            </thead>
            <tbody>
              <tr v-for="(ev, i) in result.physical.events" :key="i">
                <td class="mono">{{ ev.t }}s</td>
                <td>{{ ev.kind }}</td>
                <td>{{ ev.detail }}</td>
                <td><span class="tag warn">{{ ev.severity }}</span></td>
              </tr>
            </tbody>
          </table>
          <p v-else class="dim">未检测到明显物理破防特征</p>
        </template>

        <p v-if="result.warnings?.length" class="notice" style="margin-top: 12px">
          {{ result.warnings.join("；") }}
        </p>
        </details>
      </template>
    </div>
  </div>

  <div class="panel">
    <h2>主动物理破防挑战 · 三步走</h2>
    <p class="muted" style="margin-top: 6px">
      视频里看到的不一定是真的。让对方现场做几个动作，穿模、掉帧、五官扭曲很难同时藏住。
      不需要任何设备，普通视频通话就能做。
    </p>

    <section class="step" :class="{ done: !!challenge.phrase }">
      <header class="step-head">
        <span class="step-no">1</span>
        <div>
          <h3>发起测试：把口令发给对方</h3>
          <p>随机生成一条，复制后念给对方或直接发过去。口令里同时包含 2–3 个动作，换脸很难全部跟上。</p>
        </div>
      </header>
      <div class="phrase-row">
        <button class="btn" @click="randomPhrase">🎲 随机生成破防口令</button>
        <input :value="challenge.phrase" readonly placeholder="生成后会显示在这里，并自动复制到剪贴板" />
      </div>
    </section>

    <section class="step" :class="{ done: challenge.checked.length > 0 }">
      <header class="step-head">
        <span class="step-no">2</span>
        <div>
          <h3>勾选你要求对方做的动作</h3>
          <p>让对方挑两三个做，做了哪些就勾哪些。下面写的是每个动作要看什么。</p>
        </div>
      </header>
      <div class="grid four">
        <div
          v-for="action in CHALLENGE_ACTIONS"
          :key="action.id"
          class="challenge-card"
          :class="{ on: challenge.checked.includes(action.id) }"
          @click="toggleChallenge(action.id)"
        >
          <div class="chk">{{ challenge.checked.includes(action.id) ? "✓" : "" }}</div>
          <h3>{{ action.title }}</h3>
          <p>{{ action.desc }}</p>
        </div>
      </div>
    </section>

    <section class="step" :class="{ done: !!challenge.verdict }">
      <header class="step-head">
        <span class="step-no">3</span>
        <div>
          <h3>记录对方现场表现</h3>
          <p>按你实际看到的情况选一张卡。选完下方会立刻给出判定与下一步建议。</p>
        </div>
      </header>
      <div class="verdict-cards">
        <button
          class="v-card"
          :class="{ active: challenge.verdict === 'refuse' }"
          @click="challenge.verdict = 'refuse'"
        >
          <span class="v-title">对方拒绝配合</span>
          <span class="v-desc">借口信号差、挂断、转移话题，或始终不肯做动作</span>
          <span class="v-result bad">判定：极高风险，疑似 AI 换脸心虚</span>
        </button>
        <button
          class="v-card"
          :class="{ active: challenge.verdict === 'artifact' }"
          @click="challenge.verdict = 'artifact'"
        >
          <span class="v-title">出现穿模伪影</span>
          <span class="v-desc">边缘模糊、五官扭曲、画面突然掉帧或闪现另一张脸</span>
          <span class="v-result bad">判定：确认 AI 换脸，立即挂断</span>
        </button>
        <button
          class="v-card"
          :class="{ active: challenge.verdict === 'pass' }"
          @click="challenge.verdict = 'pass'"
        >
          <span class="v-title">动作自然通过</span>
          <span class="v-desc">捏鼻、遮脸、侧头都连贯，没有明显破绽</span>
          <span class="v-result ok">判定：物理动作通过，仍需核实转账</span>
        </button>
      </div>
    </section>

    <div v-if="challenge.verdict" class="verdict-result" :class="challenge.verdict">
      <div class="vr-head">
        <span class="vr-level">{{ challengeLevel }}</span>
        <span class="vr-risk mono">建议风险 {{ effectiveRisk }}</span>
      </div>
      <p class="vr-main">{{ challengeVerdictText }}</p>
      <p class="vr-advice">{{ challengeAdvice }}</p>
      <button class="btn primary seal-wide" :disabled="sealing" @click="sealChallenge">
        {{ sealing ? "固化中…" : "🧾 一键将本次破防结果固化到司法举证" }}
      </button>
    </div>
  </div>

  <div class="panel">
    <div style="display: flex; justify-content: space-between; align-items: center">
      <h2 style="margin: 0">历史鉴伪记录</h2>
      <span class="dim" style="font-size: 12px">点击任意一条可回看完整报告</span>
    </div>

    <p v-if="!history.length" class="dim" style="padding: 18px 0">还没有历史记录，先跑一次鉴伪</p>

    <table v-else class="mini">
      <thead>
        <tr><th>时间</th><th>文件</th><th>风险</th><th>心率</th><th>结论</th><th></th></tr>
      </thead>
      <tbody>
        <tr v-for="item in history" :key="item.id">
          <td class="mono">{{ item.created_at.slice(11, 19) }}</td>
          <td>{{ item.filename || item.request_id }}</td>
          <td class="mono" :style="{ color: item.risk_score >= 60 ? 'var(--red)' : item.risk_score >= 30 ? 'var(--amber)' : 'var(--green)' }">
            {{ item.risk_score }}
          </td>
          <td class="mono">{{ item.bpm }} bpm</td>
          <td class="dim" style="font-size: 12px">{{ item.verdict }}</td>
          <td><button class="btn ghost" style="padding: 4px 10px" @click="restore(item)">回看</button></td>
        </tr>
      </tbody>
    </table>
  </div>

  </div>

  <ImageForensics v-if="mode === 'image'" />

  <ReportModal
    :open="reportOpen"
    title="活体鉴伪完整取证报告"
    :sections="reportSections"
    :hash="reportHash"
    hash-label="证据链当前链头（非本次检测结果）"
    :meta="{
      reportId: result?.request_id,
      time: result?.detected_at || '—',
      type: kindLabel,
      evidence: evidenceState
    }"
    :risk-action="plain ? riskActionOf(plain.level) : ''"
    :risk-tone="plain?.level || ''"
    :summary="copySummary"
    :pdf-url="pdfUrl"
    @close="reportOpen = false"
  />
</template>

<style scoped>
.mode-tabs {
  display: inline-flex;
  gap: 6px;
  padding: 4px;
  margin-bottom: 16px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--inset);
}

.mode-tabs button {
  padding: 8px 16px;
  border-radius: 9px;
  border: none;
  background: transparent;
  color: var(--muted);
  font-size: 13px;
  cursor: pointer;
  transition: 0.16s ease;
}

.mode-tabs button:hover {
  color: var(--text);
}

.mode-tabs button.active {
  background: rgba(34, 211, 238, 0.12);
  color: var(--cyan);
  border-color: rgba(34, 211, 238, 0.35);
}

.flow-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.seal-wide {
  width: 100%;
}

.chart {
  width: 100%;
  height: 140px;
  background: #060d18;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
}

.legend {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--muted);
  margin-top: 6px;
}

.line {
  width: 18px;
  height: 2px;
  display: inline-block;
}

.line.cyan {
  background: #22d3ee;
}

.line.violet {
  background: #8b5cf6;
}

.breakdown {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
}

.breakdown .row {
  display: grid;
  grid-template-columns: 1fr auto 72px;
  gap: 10px;
  padding: 8px 10px;
  background: var(--inset);
  border: 1px solid var(--border);
  border-radius: 8px;
}

.breakdown .row.total {
  border-color: rgba(34, 211, 238, 0.35);
}

.breakdown strong {
  text-align: right;
  font-family: var(--mono);
}

.pipeline {
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-sm);
  background: #060d18;
  padding: 14px;
  margin-bottom: 16px;
}

.pipe-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}

.pipe-title {
  font-size: 13px;
  letter-spacing: 1px;
  color: var(--cyan);
  font-family: var(--mono);
}

.pipe-bar {
  height: 6px;
  border-radius: 999px;
  background: #0f172a;
  overflow: hidden;
}

.pipe-bar > div {
  height: 100%;
  background: var(--cyan);
  transition: width 0.4s ease;
}

.pipe-steps {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 10px 0;
}

.pipe-step {
  display: grid;
  grid-template-columns: 14px 26px 1fr auto;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--dim);
  padding: 3px 0;
}

.pipe-step .lamp {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #1e2a44;
  display: inline-block;
}

.pipe-step.running {
  color: var(--text);
}

.pipe-step.running .lamp {
  background: var(--amber);
}

.pipe-step.done {
  color: var(--muted);
}

.pipe-step.done .lamp {
  background: var(--green);
}

.pipe-step .ms {
  font-family: var(--mono);
  color: var(--cyan);
  font-size: 11.5px;
}

.pipe-log {
  max-height: 120px;
  margin-top: 6px;
}

.challenge-card {
  position: relative;
  cursor: pointer;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 16px;
  background: var(--panel);
  transition: 0.16s ease;
}

.challenge-card:hover {
  border-color: var(--border-strong);
}

.challenge-card.on {
  border-color: rgba(34, 211, 238, 0.55);
  background: rgba(34, 211, 238, 0.07);
}

.challenge-card .chk {
  position: absolute;
  top: 10px;
  right: 12px;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  border: 1px solid var(--border-strong);
  display: grid;
  place-items: center;
  font-size: 12px;
  color: var(--cyan);
}

.challenge-card.on .chk {
  border-color: var(--cyan);
  background: rgba(34, 211, 238, 0.15);
}

.challenge-card h3 {
  font-size: 14px;
  margin: 0 0 6px;
  padding-right: 24px;
}

.challenge-card p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--muted);
}

.phrase-row {
  display: flex;
  gap: 10px;
  margin-top: 14px;
  flex-wrap: wrap;
}

.phrase-row input {
  flex: 1;
  min-width: 240px;
}

.verdict-opts {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.opt {
  padding: 9px 14px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--inset);
  color: var(--muted);
  cursor: pointer;
  font-size: 13px;
  transition: 0.16s ease;
}

.opt:hover {
  border-color: var(--cyan);
  color: var(--text);
}

.opt.active.red {
  border-color: rgba(248, 113, 113, 0.6);
  background: rgba(248, 113, 113, 0.12);
  color: var(--red);
}

.opt.active.green {
  border-color: rgba(52, 211, 153, 0.6);
  background: rgba(52, 211, 153, 0.12);
  color: var(--green);
}


/* ---------------- 内置样本库 ---------------- */
.sample-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.sample-card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 11px 9px;
  text-align: left;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--inset);
  color: var(--text);
  cursor: pointer;
  transition: 0.16s ease;
}

.sample-card:hover:not(:disabled) {
  border-color: var(--cyan);
}

.sample-card.active {
  border-color: rgba(34, 211, 238, 0.6);
  background: rgba(34, 211, 238, 0.09);
}

.sample-card.busy {
  opacity: 0.7;
}

.sample-card:disabled {
  cursor: not-allowed;
}

.sample-card.anomaly {
  border-left: 2px solid rgba(248, 113, 113, 0.55);
}

.sample-card.normal {
  border-left: 2px solid rgba(52, 211, 153, 0.55);
}

.s-badge {
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 999px;
  align-self: flex-start;
  background: #101d30;
  color: var(--muted);
}

.sample-card.normal .s-badge {
  color: var(--green);
  background: rgba(52, 211, 153, 0.14);
}

.sample-card.anomaly .s-badge {
  color: var(--red);
  background: rgba(248, 113, 113, 0.14);
}

.s-name {
  font-size: 12.5px;
  line-height: 1.45;
}

.s-meta {
  font-size: 11px;
  color: var(--dim);
}

/* ---------------- 三步破防 ---------------- */
.step {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px dashed var(--border);
}

.step-head {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}

.step-no {
  flex: none;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 12px;
  font-family: var(--mono);
  color: var(--dim);
  border: 1px solid var(--border-strong);
  background: var(--inset);
}

.step.done .step-no {
  color: #06121f;
  border-color: var(--cyan);
  background: var(--cyan);
}

.step-head h3 {
  margin: 0 0 4px;
  font-size: 14px;
}

.step-head p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--muted);
}

.step .grid,
.step .phrase-row,
.step .verdict-cards {
  margin-left: 36px;
}

.verdict-cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-top: 12px;
}

.v-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 12px;
  text-align: left;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--inset);
  cursor: pointer;
  transition: 0.16s ease;
}

.v-card:hover {
  border-color: var(--border-strong);
}

.v-card.active {
  border-color: rgba(34, 211, 238, 0.55);
  background: rgba(34, 211, 238, 0.08);
}

.v-title {
  font-size: 13px;
  color: var(--text);
}

.v-desc {
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--dim);
}

.v-result {
  margin-top: 2px;
  font-size: 11.5px;
  line-height: 1.55;
}

.v-result.bad {
  color: var(--red);
}

.v-result.ok {
  color: var(--green);
}

.verdict-result {
  margin: 16px 0 0 36px;
  padding: 14px 16px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--inset);
}

.verdict-result.refuse,
.verdict-result.artifact {
  border-color: rgba(248, 113, 113, 0.5);
  background: rgba(248, 113, 113, 0.07);
}

.verdict-result.pass {
  border-color: rgba(52, 211, 153, 0.45);
  background: rgba(52, 211, 153, 0.06);
}

.vr-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 10px;
}

.vr-level {
  font-size: 15px;
  font-weight: 600;
}

.verdict-result.refuse .vr-level,
.verdict-result.artifact .vr-level {
  color: var(--red);
}

.verdict-result.pass .vr-level {
  color: var(--green);
}

.vr-risk {
  font-size: 12px;
  color: var(--muted);
}

.vr-main {
  margin: 6px 0 0;
  font-size: 13px;
}

.vr-advice {
  margin: 6px 0 12px;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--muted);
}

@media (max-width: 900px) {
  .sample-grid,
  .verdict-cards {
    grid-template-columns: 1fr;
  }
}

</style>
