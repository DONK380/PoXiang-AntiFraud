<script setup>
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { loadState, saveState } from "../composables/usePersist";
import {
  actionsOf,
  bannerOf,
  complianceLineOf,
  copySummaryOf,
  explainImage,
  levelOfScore,
  riskActionOf,
  sufficiencyOf
} from "../composables/verdict";
import { copyToClipboard } from "../composables/useClipboard";
import ReportModal from "../components/ReportModal.vue";

const router = useRouter();

const samples = ref([]);
const file = ref(null);
const preview = ref("");
const result = ref(loadState("liveness.image.result", null) || null);
const loading = ref(false);
const error = ref("");
const toast = ref("");
const activeSample = ref("");
const sealing = ref(false);
const dragging = ref(false);
const showHeatmap = ref(false);

const saved = loadState("liveness.image.meta", null);
if (saved?.name) {
  activeSample.value = saved.id || "";
}

function acceptFile(f) {
  if (!f) return;
  file.value = f;
  activeSample.value = "";
  error.value = "";
  preview.value = URL.createObjectURL(f);
  analyze();
}

function onDrop(event) {
  dragging.value = false;
  const f = event.dataTransfer?.files?.[0];
  if (f) acceptFile(f);
}

function pick(event) {
  const f = event.target.files?.[0];
  if (f) acceptFile(f);
}

async function loadSamples() {
  try {
    const res = await fetch("/api/v1/samples/images", { cache: "no-store" });
    const data = await res.json();
    samples.value = data.items || [];
  } catch (err) {
    samples.value = [];
  }
}

async function runSample(item) {
  if (loading.value) return;
  activeSample.value = item.id;
  error.value = "";
  try {
    const res = await fetch(item.url || `/samples/images/${item.file}`, { cache: "no-store" });
    if (!res.ok) throw new Error("样本读取失败");
    const blob = await res.blob();
    file.value = new File([blob], item.file, { type: blob.type || "image/png" });
    preview.value = URL.createObjectURL(blob);
    saveState("liveness.image.meta", { id: item.id, name: item.name });
    await analyze();
  } catch (err) {
    error.value = err.message || String(err);
  }
}

async function analyze() {
  if (!file.value || loading.value) return;
  loading.value = true;
  error.value = "";
  try {
    const body = new FormData();
    body.append("file", file.value);
    const res = await fetch("/api/v1/detect/image", { method: "POST", body });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    result.value = data;
    saveState("liveness.image.result", data);
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    loading.value = false;
  }
}

const level = computed(() => {
  const score = Number(result.value?.risk_score) || 0;
  // 样本不足但风险已判到高位时仍按高风险告警，只把低/中分降级为「暂无法判断」
  if (sufficiencyOf(result.value).level === "insufficient" && score < 60) return "insufficient";
  return levelOfScore(score);
});

const banner = computed(() => bannerOf(level.value));

const why = computed(() => {
  const reasons = sufficiencyOf(result.value).reasons.map((reason) => `这次没能下结论：${reason}`);
  return [...reasons, ...explainImage(result.value)].slice(0, 3);
});

const actions = computed(() => actionsOf(level.value));

const scoreText = computed(() => (level.value === "insufficient" ? "暂无法判断" : result.value?.risk_score));

const reportId = computed(() => result.value?.request_id || "");
const kindLabel = "图片截图鉴伪";
// 页面留痕行与弹窗留痕行共用同一份口径，保证两处逐字一致
const complianceLine = computed(() =>
  complianceLineOf({
    reportId: reportId.value,
    detectedAt: result.value?.detected_at,
    kindLabel,
    evidenceState
  })
);
const copySummary = computed(() => {
  if (!result.value) return "";
  return copySummaryOf({
    reportId: reportId.value,
    detectedAt: result.value.detected_at,
    kindLabel,
    level: level.value,
    reasons: why.value,
    action: riskActionOf(level.value)
  });
});
const pdfUrl = computed(() =>
  reportId.value ? `/api/v1/report/pdf?kind=image&request_id=${encodeURIComponent(reportId.value)}` : ""
);
const copied = ref(false);
const reportOpen = ref(false);

// 图片结果里没有哈希字段时如实传空串，不前端编造指纹
const reportHash = computed(() => result.value?.hash || "");
// 存证状态按事实写：/api/v1/detect/image 只把结果写进 image_detections 检测记录表
// （无 hash / prev_hash 字段），**不写** judicial_evidences 证据链；只有用户点「一键固化到
// 司法举证」才会新增一块证据。因此本次检测结果就是「未生成存证指纹」，不能拿证据链的
// 链头哈希冒充本次存证（链头是别人的块，对不上）。
const evidenceState = "未生成存证指纹";

// 与视频 / 蜜罐共用 ReportModal 的四段口径：结论区在前、技术区在后
const reportSections = computed(() => {
  if (!result.value) return [];
  const r = result.value;
  const points = Array.isArray(r.points) ? r.points.filter(Boolean) : [];
  const forensicLines = points.length
    ? points.slice(0, 6)
    : [
        `ELA 分块差异 ${r.ela?.block_ratio} 倍（≥5 需复核，≥8 高度可疑）`,
        `EXIF ${r.exif?.present ? "存在" : "缺失"}${r.exif?.traces?.length ? `，含 ${r.exif.traces.join("、")}` : ""}，相机 ${r.exif?.camera || "缺失"}`,
        `人脸 ${r.face?.count ?? 0} 张，高频能量 ${r.face?.hf_ratio ?? "—"}`,
        `图文要素：${(r.content?.elements || []).join("；") || "无"}`
      ];
  return [
    { title: "一句话结论", lines: [banner.value.title] },
    { title: "通俗分析要点", lines: why.value },
    { title: "下一步建议", lines: actions.value },
    {
      title: "检测摘要",
      tech: true,
      lines: [
        `检材：${r.filename || r.request_id}（${r.image?.width}×${r.image?.height} · ${r.image?.size_kb} KB）`,
        `检测时间：${r.detected_at || "—"}，请求号 ${r.request_id}`,
        `结论：${r.verdict}，风险分 ${r.risk_score}`
      ]
    },
    { title: "图片取证要点", tech: true, lines: forensicLines }
  ];
});

async function copyConclusion() {
  const ok = await copyToClipboard(copySummary.value);
  copied.value = ok;
  toast.value = ok ? "简明结论已复制，可直接粘贴到工单或转发" : "复制失败，请手动选中文字";
  setTimeout(() => {
    copied.value = false;
    toast.value = "";
  }, 2400);
}

function highlightStyle(box) {
  return {
    left: `${box.x * 100}%`,
    top: `${box.y * 100}%`,
    width: `${box.w * 100}%`,
    height: `${box.h * 100}%`
  };
}

async function seal() {
  const r = result.value;
  if (!r) return;
  sealing.value = true;
  try {
    const body = {
      kind: "图片鉴伪结论",
      content: [
        `图片 ${r.filename || r.request_id}（${r.image.width}×${r.image.height}）综合风险 ${r.risk_score}（${r.verdict}）`,
        `ELA 分块差异 ${r.ela.block_ratio} 倍；EXIF ${r.exif.present ? "存在" : "缺失"}${r.exif.traces.length ? "，含 " + r.exif.traces.join("、") : ""}`,
        `图文要素：${(r.content.elements || []).join("；") || "无"}`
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

function reset() {
  file.value = null;
  preview.value = "";
  result.value = null;
  error.value = "";
  activeSample.value = "";
  saveState("liveness.image.result", null);
}

onMounted(loadSamples);
</script>

<template>
  <div class="grid two">
    <div class="panel">
      <h2>① 上传图片或选样本</h2>

      <div
        class="dropzone"
        :class="{ dragging }"
        @dragover.prevent="dragging = true"
        @dragleave.prevent="dragging = false"
        @drop.prevent="onDrop"
      >
        <input type="file" accept="image/jpeg,image/png,image/webp,image/bmp" @change="pick" />
        <div class="dz-icon">⬆</div>
        <div class="dz-title">{{ file?.name || "点击选择图片，或直接拖进来" }}</div>
        <div class="dz-hint">jpg / png / webp · ≤ 20MB · 截图、回单、通缉令、人脸照都可以</div>
      </div>

      <div class="divider"></div>

      <div style="display: flex; justify-content: space-between; align-items: baseline">
        <h3 style="margin: 0">内置对照图</h3>
        <span class="dim" style="font-size: 11.5px">{{ samples.length }} 张 · 点击即分析</span>
      </div>
      <p class="dim" style="font-size: 12px; margin: 6px 0 10px">
        一张正常照片、三张伪造素材。同样跑一遍，能看出 ELA、EXIF 与规则各自负责什么。
      </p>

      <div class="sample-grid">
        <button
          v-for="s in samples"
          :key="s.id"
          class="sample-card"
          :class="{ active: activeSample === s.id, bad: s.expect !== '低风险' }"
          :disabled="loading"
          :title="s.desc"
          @click="runSample(s)"
        >
          <span class="s-badge">{{ s.expect }}</span>
          <span class="s-name">{{ s.name }}</span>
          <span class="s-meta">{{ s.size_kb }} KB</span>
        </button>
      </div>

      <p v-if="error" class="notice error" style="margin-top: 12px">{{ error }}</p>
      <p v-if="loading" class="notice" style="margin-top: 12px">本地取证中：ELA 重压缩 → EXIF 审查 → 人脸边缘与频域…</p>

      <div class="divider"></div>
      <h3>判定口径</h3>
      <table class="mini">
        <tr><th>低风险</th><td>&lt; 30 · 无软件痕迹、有相机元数据、ELA 均匀</td></tr>
        <tr><th>中风险</th><td>30–60 · 缺元数据或局部误差偏高</td></tr>
        <tr><th>高风险</th><td>≥ 60 · 生成/编辑软件痕迹、ELA 局部突变、公文版式</td></tr>
      </table>
    </div>

    <div class="panel">
      <div style="display: flex; justify-content: space-between; align-items: center">
        <h2 style="margin: 0">② 取证结果</h2>
        <button v-if="result" class="btn ghost" style="padding: 4px 10px" @click="reset">清空</button>
      </div>

      <template v-if="result">
        <p class="compliance-line" style="margin-top: 12px">{{ complianceLine }}</p>

        <div class="vbanner" :class="banner.tone" style="margin-top: 8px">
          <span class="vb-icon">{{ banner.icon }}</span>
          <strong class="vb-title">{{ banner.title }}</strong>
          <span class="vb-score">{{ scoreText }}</span>
        </div>

        <section class="vsec">
          <h3>为什么这么判</h3>
          <ul class="vpoints">
            <li v-for="(line, i) in why" :key="i">{{ line }}</li>
          </ul>
        </section>

        <section class="vsec">
          <h3>现在该怎么办</h3>
          <p class="risk-action" :class="level">📌 {{ riskActionOf(level) }}</p>
          <ol class="vactions">
            <li v-for="(line, i) in actions" :key="i">{{ line }}</li>
          </ol>
        </section>

        <div style="display: flex; gap: 10px; flex-wrap: wrap; margin: 14px 0">
          <button class="btn primary" :disabled="sealing" @click="seal">
            {{ sealing ? "固化中…" : "🧾 一键固化到司法举证" }}
          </button>
          <button class="btn ghost" @click="copyConclusion">
            {{ copied ? "✅ 已复制" : "📋 一键复制简明结论" }}
          </button>
          <button class="btn ghost" @click="reportOpen = true">📄 查看完整报告</button>
          <a
            v-if="pdfUrl"
            :href="pdfUrl"
            target="_blank"
            rel="noopener"
            class="btn ghost"
            style="text-decoration: none; display: inline-flex; align-items: center"
          >📄 下载司法级 PDF</a>
        </div>

        <details class="vtech">
          <summary>展开专业技术与司法存证详情</summary>
          <div class="divider"></div>

          <div class="tag-row">
            <span v-for="label in result.labels" :key="label" class="tag warn">{{ label }}</span>
            <span v-if="!result.labels.length" class="tag ok">无明显异常</span>
          </div>

        <h3>ELA 误差水平对比</h3>
        <p class="dim" style="font-size: 12px; margin: 4px 0 8px">
          原图与「重压缩后做差」的叠加。红/蓝亮块就是压缩行为与周围不一致的地方，通常对应局部粘贴或换脸融合。
          分块差异 {{ result.ela.block_ratio }} 倍（≥5 需复核，≥8 高度可疑）。
        </p>
        <div class="ela-row">
          <figure>
            <img :src="result.image.preview" alt="原图" />
            <figcaption>原图</figcaption>
            <span
              v-for="(box, i) in result.ela.hotspots"
              :key="i"
              class="hotspot"
              :style="highlightStyle(box)"
            ></span>
          </figure>
          <figure>
            <img :src="showHeatmap ? result.ela.heatmap : result.ela.overlay" alt="ELA" />
            <figcaption>{{ showHeatmap ? "ELA 热力图" : "ELA 叠加" }}</figcaption>
          </figure>
        </div>
        <button class="btn ghost" style="padding: 4px 10px; font-size: 12px" @click="showHeatmap = !showHeatmap">
          {{ showHeatmap ? "看叠加图" : "看纯热力图" }}
        </button>

        <div class="divider"></div>

        <h3>元数据与图像指标</h3>
        <table class="mini">
          <tr><th>相机信息</th><td>{{ result.exif.camera || "缺失" }}</td></tr>
          <tr><th>软件痕迹</th><td>{{ result.exif.traces.length ? result.exif.traces.join("、") : "无" }}</td></tr>
          <tr><th>拍摄时间</th><td>{{ result.exif.datetime || "缺失" }}</td></tr>
          <tr><th>人脸检测</th><td>{{ result.face.count }} 张{{ result.face.blur_gap ? `，面/背清晰度比 ${result.face.blur_gap}` : "" }}</td></tr>
          <tr><th>高频能量</th><td>{{ result.face.hf_ratio }}</td></tr>
          <tr><th>图片规格</th><td>{{ result.image.width }}×{{ result.image.height }} · {{ result.image.size_kb }} KB · {{ result.elapsed_ms }} ms</td></tr>
        </table>

        <div class="divider"></div>

        <h3>图文要素（{{ result.content.source === "llm" ? "视觉大模型" : "本地规则" }}）</h3>
        <ul class="points">
          <li v-for="(el, i) in result.content.elements" :key="i">{{ el }}</li>
          <li v-if="!result.content.elements.length" class="dim">未发现明显涉诈元素</li>
        </ul>

          <p v-if="result.warnings?.length" class="notice" style="margin-top: 10px">
            {{ result.warnings.join("；") }}
          </p>
        </details>
      </template>

      <p v-else class="dim" style="padding: 40px 0; text-align: center">
        还没有结果，先上传一张图或点左侧样本
      </p>
    </div>
  </div>

  <ReportModal
    :open="reportOpen"
    title="图片截图鉴伪完整取证报告"
    :sections="reportSections"
    :hash="reportHash"
    hash-label="证据链当前链头（非本次检测结果）"
    :meta="{
      reportId: result?.request_id,
      time: result?.detected_at || '—',
      type: kindLabel,
      evidence: evidenceState
    }"
    :risk-action="result ? riskActionOf(level) : ''"
    :risk-tone="level"
    :summary="copySummary"
    :pdf-url="pdfUrl"
    @close="reportOpen = false"
  />
</template>

<style scoped>
.sample-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.sample-card {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 11px;
  text-align: left;
  border: 1px solid var(--border);
  border-left: 2px solid rgba(52, 211, 153, 0.55);
  border-radius: var(--radius-sm);
  background: var(--inset);
  color: var(--text);
  cursor: pointer;
  transition: 0.16s ease;
}

.sample-card.bad {
  border-left-color: rgba(248, 113, 113, 0.55);
}

.sample-card:hover:not(:disabled) {
  border-color: var(--cyan);
}

.sample-card.active {
  border-color: rgba(34, 211, 238, 0.6);
  background: rgba(34, 211, 238, 0.09);
}

.s-badge {
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 999px;
  align-self: flex-start;
  color: var(--muted);
  background: #101d30;
}

.sample-card.bad .s-badge {
  color: var(--red);
  background: rgba(248, 113, 113, 0.14);
}

.s-name {
  font-size: 12.5px;
}

.s-meta {
  font-size: 11px;
  color: var(--dim);
}

.tag-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.ela-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.ela-row figure {
  position: relative;
  margin: 0;
}

.ela-row img {
  width: 100%;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  display: block;
}

.ela-row figcaption {
  font-size: 11.5px;
  color: var(--dim);
  margin-top: 4px;
  text-align: center;
}

.hotspot {
  position: absolute;
  border: 2px solid #f87171;
  border-radius: 4px;
  box-shadow: 0 0 0 1px rgba(248, 113, 113, 0.9);
  pointer-events: none;
}

.points {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12.5px;
  line-height: 1.8;
  color: var(--muted);
}

@media (max-width: 900px) {
  .sample-grid,
  .ela-row {
    grid-template-columns: 1fr;
  }
}
</style>
