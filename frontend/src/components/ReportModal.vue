<script setup>
import { computed, ref } from "vue";

const props = defineProps({
  open: { type: Boolean, default: false },
  title: { type: String, default: "取证报告" },
  sections: { type: Array, default: () => [] },
  hash: { type: String, default: "" },
  meta: { type: Object, default: () => ({}) }
});
const emit = defineEmits(["close"]);

const copied = ref(false);

// 平铺四段：结论区（一句话 / 通俗要点 / 建议）在前，技术区（哈希链等）在后，用分隔线隔开。
// 不折叠：@media print 下 <details> 收起的内容不会被打印。
const headline = computed(() => props.sections.filter((sec) => !sec.tech));
const technical = computed(() => props.sections.filter((sec) => sec.tech));

const plainText = computed(() => {
  const head = [
    `破相 PoXiang · ${props.title}`,
    `生成时间：${new Date().toLocaleString()}`,
    `报告编号：${props.meta.reportId || "—"}`,
    ""
  ];
  const body = props.sections.flatMap((sec) => [sec.title, ...sec.lines, ""]);
  const tail = props.hash ? [`SHA-256 链头：${props.hash}`, ""] : [];
  return [...head, ...body, ...tail].join("\n");
});

async function copyText() {
  try {
    await navigator.clipboard.writeText(plainText.value);
    copied.value = true;
    setTimeout(() => (copied.value = false), 1600);
  } catch (err) {
    copied.value = false;
  }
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
          <div class="doc-meta">
            生成时间 {{ new Date().toLocaleString() }} · 编号 {{ meta.reportId || "—" }}
          </div>
        </div>

        <section v-for="(sec, i) in headline" :key="'h' + i">
          <h4>{{ sec.title }}</h4>
          <p v-for="(line, j) in sec.lines" :key="j">{{ line }}</p>
        </section>

        <div v-if="technical.length || hash" class="rep-sep"></div>

        <section v-for="(sec, i) in technical" :key="'t' + i">
          <h4>{{ sec.title }}</h4>
          <p v-for="(line, j) in sec.lines" :key="j">{{ line }}</p>
        </section>

        <div v-if="hash" class="hash-box">
          <div class="dim">SHA-256 链头指纹（可用于比对完整性）</div>
          <div class="mono hash">{{ hash }}</div>
        </div>

        <p class="foot">本报告由破相 PoXiang v5.1 自动生成，数据来自本地检测与会话记录，仅供内部取证参考。</p>
      </div>

      <div class="actions no-print">
        <button class="btn ghost" @click="copyText">{{ copied ? "已复制" : "复制纯文本简报" }}</button>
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
