<script setup>
import { computed, onActivated, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import ReportModal from "../components/ReportModal.vue";
import { loadState, saveState, clearState } from "../composables/usePersist";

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
    saveState("liveness.result", data);
    stage.value = "";
    loadHistory();
  } catch (err) {
    error.value = err.message || String(err);
    stage.value = "";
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
        `物理破防：${r.physical ? r.physical.verdict : "未取得结果"}`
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
  const r = result.value.risk_score;
  if (r >= 60)
    return {
      tone: "bad",
      icon: "⛔",
      title: "这大概率不是真人",
      text: "画面高度疑似 AI 换脸或翻拍。不要转账、不要在视频里确认身份；把视频和聊天记录保存好，直接报警或联系银行冻结。"
    };
  if (r >= 30)
    return {
      tone: "warn",
      icon: "⚠️",
      title: "有点可疑，先别转钱",
      text: "检测到部分异常特征。让对方在镜头前转头、遮住半张脸再说句话，再验一次；仍不放心就走线下核实。"
    };
  return {
    tone: "ok",
    icon: "✅",
    title: "看起来是真人出镜",
    text: "心跳信号和面部运动自然，没发现伪造痕迹。可以正常沟通；只要涉及转账，仍建议当面或另拨电话确认。"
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
  const physicalLines = r.physical
    ? [
        `物理风险 ${r.physical.risk_score}：${r.physical.verdict}`,
        ...r.physical.events.slice(0, 5).map((e) => `${e.t}s ${e.kind}：${e.detail}`)
      ]
    : ["本次未取得物理检测结果"];
  return [
    {
      title: "案件摘要",
      lines: [
        `检材：${fileName.value || r.request_id}`,
        `检测时间：${new Date().toLocaleString()}，请求号 ${r.request_id}`,
        `结论：${r.verdict}（综合风险 ${r.risk_score}）`
      ]
    },
    { title: "一句话结论", lines: [`${plain.value.title}。${plain.value.text}`] },
    {
      title: "活体鉴伪摘要",
      lines: [
        `综合风险 ${r.risk_score}（${r.verdict}）`,
        `心率 ${r.liveness.bpm} BPM，信噪比 ${r.liveness.snr_db} dB，信号质量 ${(r.liveness.quality * 100).toFixed(0)}%`,
        `分析帧数 ${r.liveness.frames}，耗时 ${r.elapsed_ms} ms，请求号 ${r.request_id}`
      ]
    },
    { title: "物理破防事件", lines: physicalLines },
    { title: "下一步建议", lines: [plain.value.text] }
  ];
});

onMounted(() => {
  loadHistory();
});

onActivated(() => {
  loadHistory();
});
</script>

<template>
  <section class="page-head">
    <div class="eyebrow">LIVENESS · PHYSICAL BREAK</div>
    <h1>活体与物理破防鉴伪</h1>
    <p class="lead">
      上传一段正脸视频（≤ 500MB，≤ 15 秒），系统先做 rPPG 心跳提取，再用 MediaPipe 逐帧检查侧脸、
      遮挡与关键点跳变，最后加权给出综合风险分。结论会用大白话写在最上面。
    </p>
  </section>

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
        <button class="btn" :disabled="loading" @click="runDemo">一键加载演示样本</button>
        <button class="btn ghost" :disabled="!result" @click="resetAll">清空结果</button>
      </div>

      <p v-if="fileName" class="mono" style="margin-top: 12px">已选：{{ fileName }}</p>
      <p v-if="stage" class="notice" style="margin-top: 12px">{{ stage }}</p>
      <p v-if="error" class="notice error" style="margin-top: 12px">{{ error }}</p>
      <p v-if="toast" class="notice" style="margin-top: 12px">{{ toast }}</p>

      <div class="divider"></div>
      <h3>判定口径</h3>
      <table class="mini">
        <tr><th>综合风险</th><td>&lt; 30 低风险 · 30–60 中风险 · ≥ 60 高风险</td></tr>
        <tr><th>权重</th><td>物理破防 70% + 信号质量缺口 30%</td></tr>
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

      <template v-if="result">
        <div v-if="plain" class="verdict" :class="plain.tone">
          <div class="v-icon">{{ plain.icon }}</div>
          <div>
            <div class="v-title">{{ plain.title }}</div>
            <p class="v-text">{{ plain.text }}</p>
          </div>
        </div>

        <div class="flow-actions">
          <button class="btn" :disabled="sealing" @click="sealToEvidence">
            {{ sealing ? "固化中…" : "➡️ 一键固化到司法举证" }}
          </button>
          <button class="btn ghost" @click="toHoneypot">🍯 转入 AI 蜜罐反制</button>
          <button class="btn ghost" @click="openFullReport">📄 一键生成完整取证报告</button>
        </div>

        <div class="divider"></div>

        <div style="display: flex; align-items: baseline; gap: 12px">
          <div class="kpi-value" style="font-size: 40px; color: riskColor">
            {{ result.risk_score }}
          </div>
          <div>
            <div class="tag" :class="riskTag">{{ result.verdict }}</div>
            <div class="dim" style="font-size: 12px; margin-top: 6px">
              耗时 {{ result.elapsed_ms }} ms · request {{ result.request_id }}
            </div>
          </div>
        </div>

        <div style="height: 8px; border-radius: 999px; background: #0a1322; margin: 14px 0 18px; overflow: hidden">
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
      </template>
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

  <ReportModal
    :open="reportOpen"
    title="活体鉴伪完整取证报告"
    :sections="reportSections"
    :hash="reportHash"
    :meta="{ reportId: result?.request_id }"
    @close="reportOpen = false"
  />
</template>

<style scoped>
.verdict {
  display: flex;
  gap: 14px;
  align-items: flex-start;
  padding: 16px 18px;
  border-radius: 12px;
  border: 1px solid var(--border);
  background: #0a1322;
  margin-bottom: 14px;
}

.verdict.ok {
  border-color: rgba(52, 211, 153, 0.5);
  background: rgba(52, 211, 153, 0.08);
}

.verdict.warn {
  border-color: rgba(251, 191, 36, 0.5);
  background: rgba(251, 191, 36, 0.08);
}

.verdict.bad {
  border-color: rgba(248, 113, 113, 0.55);
  background: rgba(248, 113, 113, 0.09);
}

.v-icon {
  font-size: 26px;
  line-height: 1;
}

.v-title {
  font-size: 17px;
  font-weight: 700;
  margin-bottom: 4px;
}

.v-text {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--text);
  opacity: 0.9;
}

.flow-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.chart {
  width: 100%;
  height: 140px;
  background: #060d18;
  border: 1px solid var(--border);
  border-radius: 10px;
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
  background: #0a1322;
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
</style>
