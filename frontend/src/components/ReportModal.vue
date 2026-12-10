<script setup>
import { computed, ref } from "vue";
import { copyToClipboard } from "../composables/useClipboard";

const props = defineProps({
  open: { type: Boolean, default: false },
  title: { type: String, default: "取证报告" },
  sections: { type: Array, default: () => [] },
  hash: { type: String, default: "" },
  // 哈希盒标题：默认按「链头」说清楚它是什么；调用方可传入更明确的说法
  // （例如「证据链当前链头（非本次检测结果）」），避免和「未生成存证指纹」并排时被误读成
  // "本次结果已存证"。不传时行为与改动前一致，向后兼容。
  hashLabel: { type: String, default: "SHA-256 链头指纹" },
  // meta 约定（全部可选）：
  //   reportId 报告编号 / time 检测时间 / type 检测类型 / evidence 存证状态
  // time + type + evidence 三者给全时，弹窗顶部留痕行与页面级留痕行（composables/verdict.js
  // 的 complianceLineOf）**逐字一致**：同样的顺序、同样的标签、同样的「  ·  」分隔符。
  // 只传 reportId 的老调用方（EvidenceView）仍渲染「生成时间 · 编号」两要素，显示不被破坏。
  meta: { type: Object, default: () => ({}) },
  // 风控处置标签：渲染在「下一步建议」段落上方，与四区页面口径一致
  riskAction: { type: String, default: "" },
  riskTone: { type: String, default: "" },
  // 简明结论（后端数据口径），为空时回落到完整纯文本
  summary: { type: String, default: "" },
  // 服务端生成的真 PDF（Vue 里的「导出」原本只是 window.print）
  pdfUrl: { type: String, default: "" }
});
const emit = defineEmits(["close"]);

const copied = ref(false);

// 平铺四段：结论区（一句话 / 通俗要点 / 建议）在前，技术区（哈希链等）在后，用分隔线隔开。
// 不折叠：@media print 下 <details> 收起的内容不会被打印。
const headline = computed(() => props.sections.filter((sec) => !sec.tech));
const technical = computed(() => props.sections.filter((sec) => sec.tech));

// 报告顶部留痕行。有检测时间（说明这是某次检测的报告）时按「报告编号 / 检测时间 / 类型 / 存证状态」
// 四要素排，**顺序与分隔符和页面级 complianceLineOf 完全一致**，保证页面上看到的那一行和弹窗里
// 那一行逐字相同；没有检测时间（EvidenceView 这类"现场生成"的报告）才回到「生成时间 · 编号」。
const metaLine = computed(() => {
  const meta = props.meta || {};
  if (meta.time) {
    const parts = [`报告编号 ${meta.reportId || "—"}`, `检测时间 ${meta.time}`];
    if (meta.type) parts.push(meta.type);
    if (meta.evidence) parts.push(meta.evidence);
    return parts.join("  ·  ");
  }
  const parts = [`生成时间 ${new Date().toLocaleString()}`, `编号 ${meta.reportId || "—"}`];
  if (meta.type) parts.push(`类型 ${meta.type}`);
  if (meta.evidence) parts.push(`存证状态 ${meta.evidence}`);
  return parts.join(" · ");
});

const plainText = computed(() => {
  const head = [
    `破相 PoXiang · ${props.title}`,
    // 复制/打印兜底文本与弹窗顶部同源，避免两处口径漂移
    ...metaLine.value.split(/\s+·\s+/),
    ""
  ];
  const body = props.sections.flatMap((sec) => [sec.title, ...sec.lines, ""]);
  const tail = props.hash ? [`${props.hashLabel}：${props.hash}`, ""] : [];
  return [...head, ...body, ...tail].join("\n");
});

async function copyText() {
  const ok = await copyToClipboard(props.summary || plainText.value);
  copied.value = ok;
  setTimeout(() => (copied.value = false), 1600);
}

function printReport() {
  window.print();
}
</script>

<template>
  <div v-if="open" class="mask" @click.self="emit('close')">
    <div class="dialog">
      <div class="head no-print">
        <h3 style="margin: 0">📄 {{ title }}</h3>
        <button class="btn ghost" style="padding: 4px 10px" @click="emit('close')">✕</button>
      </div>

      <div class="report-print body">
        <div class="doc-head">
          <div class="stamp">PoXiang · 反诈取证</div>
          <h2>{{ title }}</h2>
          <div class="doc-meta">{{ metaLine }}</div>
        </div>

        <section v-for="(sec, i) in headline" :key="'h' + i">
          <p v-if="riskAction && sec.title && sec.title.includes('建议')" class="risk-action" :class="riskTone">
            📌 {{ riskAction }}
          </p>
          <h4>{{ sec.title }}</h4>
          <p v-for="(line, j) in sec.lines" :key="j">{{ line }}</p>
        </section>

        <div v-if="technical.length || hash" class="rep-sep"></div>

        <section v-for="(sec, i) in technical" :key="'t' + i">
          <h4>{{ sec.title }}</h4>
          <p v-for="(line, j) in sec.lines" :key="j">{{ line }}</p>
        </section>

        <div v-if="hash" class="hash-box">
          <div class="dim">{{ hashLabel }}</div>
          <div class="mono hash">{{ hash }}</div>
        </div>

        <p class="foot">本报告由破相 PoXiang v5.1 自动生成，数据来自本地检测与会话记录，仅供内部取证参考。</p>
      </div>

      <div class="actions no-print">
        <button class="btn ghost" @click="copyText">{{ copied ? "已复制" : "📋 一键复制简明结论" }}</button>
        <a v-if="pdfUrl" :href="pdfUrl" target="_blank" rel="noopener" class="btn ghost link-btn">
          📄 下载司法级 PDF
        </a>
        <button class="btn primary" @click="printReport">打印 / 导出 PDF</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mask {
  position: fixed;
  inset: 0;
  background: rgba(3, 7, 14, 0.75);
  backdrop-filter: blur(4px);
  z-index: 70;
  display: grid;
  place-items: center;
  padding: 24px;
}

.dialog {
  width: min(760px, 100%);
  max-height: 88vh;
  display: flex;
  flex-direction: column;
  background: #f7f9fc;
  color: #16233a;
  border-radius: 14px;
  overflow: hidden;
  box-shadow: 0 40px 90px rgba(0, 0, 0, 0.5);
}

.head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 14px 18px;
  background: #0e1728;
  color: #e6edf7;
}

.body {
  padding: 26px 30px;
  overflow-y: auto;
}

.doc-head {
  border-bottom: 2px solid #16335c;
  padding-bottom: 12px;
  margin-bottom: 16px;
}

.stamp {
  font-size: 11px;
  letter-spacing: 2px;
  color: #3b6ea5;
  font-family: var(--mono);
}

.doc-head h2 {
  margin: 6px 0;
  color: #0d1b2f;
}

.doc-meta {
  font-size: 12px;
  color: #5a6b85;
}

.rep-sep {
  height: 1px;
  background: #d5dfec;
  margin: 18px 0 8px;
}

section h4 {
  margin: 16px 0 6px;
  font-size: 14px;
  color: #0d1b2f;
  border-left: 3px solid #22d3ee;
  padding-left: 8px;
}

section p {
  margin: 4px 0;
  font-size: 13px;
  line-height: 1.7;
  color: #253048;
}

.hash-box {
  margin-top: 18px;
  padding: 10px 12px;
  background: #eef4fb;
  border: 1px dashed #9db6d4;
  border-radius: 8px;
}

.hash {
  color: #0d1b2f;
  word-break: break-all;
  margin-top: 4px;
}

.foot {
  margin-top: 18px;
  font-size: 11.5px;
  color: #6b7d97;
}

/* 报告是浅底文档，处置标签要覆盖全站的深色变量，避免浅字浅底看不清 */
.risk-action {
  margin: 16px 0 6px;
  padding: 9px 12px;
  border-left: 3px solid #3b6ea5;
  border-radius: 6px;
  background: #eef4fb;
  color: #16233a;
  font-size: 13px;
  line-height: 1.65;
}

.risk-action.high {
  border-left-color: #c0392b;
  background: #fdecea;
}

.risk-action.mid {
  border-left-color: #b8860b;
  background: #fdf6e3;
}

.risk-action.low {
  border-left-color: #1e8449;
  background: #eaf6ee;
}

.risk-action.insufficient {
  border-left-color: #64748b;
  background: #f1f5f9;
}

.link-btn {
  text-decoration: none;
  display: inline-flex;
  align-items: center;
}

.actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 12px 18px;
  background: #0e1728;
}

@media print {
  .no-print {
    display: none !important;
  }
  .mask {
    position: static;
    background: none;
    padding: 0;
    display: block;
  }
  .dialog {
    max-height: none;
    box-shadow: none;
    width: 100%;
  }
  .body {
    overflow: visible;
  }
}
</style>
