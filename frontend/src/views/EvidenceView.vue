<script setup>
import { computed, onActivated, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import ReportModal from "../components/ReportModal.vue";
import { loadState } from "../composables/usePersist";

const route = useRoute();

const blocks = ref([]);
const total = ref(0);
const headHash = ref("GENESIS");
const kind = ref("鉴伪结论");
const content = ref("");
const operator = ref("analyst-01");
const busy = ref(false);
const error = ref("");
const toast = ref("");
const verifyState = ref("");
const reportOpen = ref(false);
const showAll = ref(false);

const kinds = ["鉴伪结论", "蜜罐对话摘要", "涉诈情报", "人工复核意见"];

async function load() {
  try {
    const res = await fetch("/api/v1/evidence/list?limit=100", { cache: "no-store" });
    const data = await res.json();
    blocks.value = data.items || [];
    total.value = data.total || 0;
    headHash.value = data.head_hash || "GENESIS";
  } catch (err) {
    error.value = `读取失败：${err.message}`;
  }
}

function livenessDraft() {
  const r = loadState("liveness.result", null);
  if (!r) return "";
  const live = r.liveness || {};
  const physical = r.physical || {};
  const parts = [
    `鉴伪检材：${r.request_id || "未记录"}`,
    `综合风险 ${r.risk_score}（${r.verdict}）`,
    `心率 ${live.bpm ?? "—"} BPM / SNR ${live.snr_db ?? "—"} dB / 信号质量 ${live.quality ?? "—"}`,
    `物理破防：${physical.verdict || "未取得结果"}`
  ];
  if (r.verdict && physical.events) parts.push(`破防事件 ${physical.events.length} 条`);
  return parts.join("；");
}

function honeypotDraft() {
  const h = loadState("honeypot", null);
  if (!h || !(h.messages || []).length) return "";
  const res = h.result || {};
  const ent = res.entities || {};
  const cards = (ent.cards || []).join("、") || "无";
  const links = (ent.links || []).join("、") || "无";
  const phones = [...(ent.phones || []), ...(ent.service_phones || [])].join("、") || "无";
  // 与蜜罐页一致：取全会话置信度最高的一轮，而不是只看最后一轮
  const turns = h.turns || [];
  const best = turns.length
    ? turns.reduce((a, b) => ((b.confidence || 0) > (a.confidence || 0) ? b : a))
    : null;
  return [
    `蜜罐会话 ${h.sessionId || "未记录"}，${(h.messages || []).length} 条消息`,
    `识别意图：${best?.intent || res.intent || "—"}`,
    `涉诈卡号：${cards}；链接：${links}；电话：${phones}`,
    `MCP 调用 ${(res.mcp_calls || []).length} 次`
  ].join("；");
}

function autoDraft() {
  return [livenessDraft(), honeypotDraft()].filter(Boolean).join("\n");
}

function fillFromLiveness() {
  const text = livenessDraft();
  if (!text) {
    toast.value = "还没有鉴伪记录，先去「活体鉴伪」跑一次";
    return;
  }
  kind.value = "鉴伪结论";
  content.value = text;
  toast.value = "已带入最近一次鉴伪结论，可直接点「固化上链」";
}

function fillFromHoneypot() {
  const text = honeypotDraft();
  if (!text) {
    toast.value = "还没有蜜罐会话，先去「AI 蜜罐」演练一轮";
    return;
  }
  kind.value = "蜜罐对话摘要";
  content.value = text;
  toast.value = "已带入最近一次蜜罐取证，可直接点「固化上链」";
}

async function seal() {
  const text = content.value.trim();
  if (!text) return;
  busy.value = true;
  error.value = "";
  try {
    const res = await fetch("/api/v1/evidence/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: kind.value, content: text, operator: operator.value })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    toast.value = `已固化第 ${data.item.index} 块，哈希 ${data.head_hash.slice(0, 16)}…`;
    content.value = "";
    verifyState.value = "";
    await load();
  } catch (err) {
    error.value = `固化失败：${err.message}`;
  } finally {
    busy.value = false;
  }
}

function verify() {
  verifyState.value = "";
  if (!blocks.value.length) return;
  // 接口按 id 倒序返回：新块在前，因此 blocks[i].prev 应等于 blocks[i+1].hash
  const ordered = [...blocks.value].sort((a, b) => b.index - a.index);
  for (let i = 0; i < ordered.length; i += 1) {
    const cur = ordered[i];
    const older = ordered[i + 1];
    const expect = older ? older.hash : "GENESIS";
    if (cur.prev !== expect) {
      verifyState.value = { ok: false, text: `第 ${cur.index} 块异常：prev 与前一块哈希不一致，链条可能被改动` };
      return;
    }
  }
  verifyState.value = { ok: true, text: `链式校验通过：${ordered.length} 个区块首尾相接，链头 ${headHash.value.slice(0, 12)}…` };
}

function exportReport() {
  const report = {
    system: "破相 PoXiang v5.1",
    generated_at: new Date().toISOString(),
    algorithm: "SHA-256",
    chain_length: total.value,
    head_hash: headHash.value,
    blocks: blocks.value
  };
  const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `poxiang-evidence-${Date.now()}.json`;
  a.click();
  URL.revokeObjectURL(url);
}

const visible = computed(() => (showAll.value ? blocks.value : blocks.value.slice(0, 8)));

const reportSections = computed(() => {
  const lines = blocks.value
    .slice(0, 6)
    .map((b) => `#${String(b.index).padStart(3, "0")} ${b.kind} · ${b.ts.slice(0, 19)} · ${b.content}`);
  return [
    { title: "证据链概览", lines: [`共 ${total.value} 块证据，算法 SHA-256，链头 ${headHash.value}`] },
    { title: "最近固化的证据", lines: lines.length ? lines : ["暂无证据"] },
    {
      title: "校验方式",
      lines: ["每块哈希 = SHA-256(前一块哈希 + 类型 + 内容 + 操作人 + 时间戳)", "任意一块被改动，后续链条的 prev 将无法对应"]
    }
  ];
});

onMounted(async () => {
  await load();
  if (route.query.sealed) {
    toast.value = `从鉴伪页转入：第 ${route.query.sealed} 块已固化`;
  } else if (!content.value.trim()) {
    const draft = autoDraft();
    if (draft) {
      content.value = draft;
      kind.value = livenessDraft() ? "鉴伪结论" : "蜜罐对话摘要";
      toast.value = "已自动带入最近一次的鉴伪与蜜罐摘要，可直接固化";
    }
  }
});

onActivated(load);
</script>

<template>
  <section class="page-head">
    <div class="eyebrow">EVIDENCE · SHA-256 CHAIN</div>
    <h1>司法级哈希举证</h1>
    <p class="lead">
      鉴伪结论、对话摘要与涉诈情报统一写入后端证据链。每一块的哈希由「前一块哈希 + 内容 + 时间戳」在服务端计算，
      任意一条被改动，后续链条立刻断裂。
    </p>
  </section>

  <div class="grid two">
    <div class="panel">
      <h2>固化新证据</h2>

      <div class="quick-fill">
        <span class="qf-label">一键带入：</span>
        <button class="btn ghost qf-btn" @click="fillFromLiveness">📥 最近一次活体鉴伪结论</button>
        <button class="btn ghost qf-btn" @click="fillFromHoneypot">📥 最近一次 AI 蜜罐取证</button>
      </div>

      <label class="field">证据类型</label>
      <select v-model="kind">
        <option v-for="k in kinds" :key="k">{{ k }}</option>
      </select>

      <div style="margin-top: 12px">
        <label class="field">证据内容</label>
        <textarea
          v-model="content"
          placeholder="例如：face_sample_12s.mp4 综合风险 14.3（低风险），心率 72.8 BPM，SNR 7.65 dB"
        ></textarea>
      </div>

      <div style="margin-top: 12px">
        <label class="field">操作人</label>
        <input v-model="operator" type="text" />
      </div>

      <div style="display: flex; gap: 10px; margin-top: 16px; flex-wrap: wrap">
        <button class="btn primary" :disabled="busy || !content.trim()" @click="seal">
          {{ busy ? "固化中…" : "固化上链" }}
        </button>
        <button class="btn" :disabled="!total" @click="verify">校验整条链</button>
        <button class="btn ghost" :disabled="!total" @click="reportOpen = true">📄 一键生成完整取证报告</button>
        <button class="btn ghost" :disabled="!total" @click="exportReport">导出 JSON</button>
      </div>

      <p v-if="error" class="notice error" style="margin-top: 12px">{{ error }}</p>
      <p v-if="toast" class="notice" style="margin-top: 12px">{{ toast }}</p>
      <p v-if="verifyState" class="notice" :class="{ error: !verifyState.ok }" style="margin-top: 12px">
        {{ verifyState.text }}
      </p>

      <div class="divider"></div>
      <table class="mini">
        <tr><th>区块总数</th><td class="mono">{{ total }}</td></tr>
        <tr><th>链头哈希</th><td class="mono">{{ headHash }}</td></tr>
        <tr><th>存储位置</th><td class="dim">后端数据库 judicial_evidences（SQLite / PostgreSQL）</td></tr>
      </table>
    </div>

    <div class="panel">
      <div style="display: flex; justify-content: space-between; align-items: center">
        <h2 style="margin: 0">哈希链</h2>
        <button v-if="blocks.length > 8" class="btn ghost" style="padding: 4px 10px" @click="showAll = !showAll">
          {{ showAll ? "收起" : "查看全部" }}
        </button>
      </div>

      <p v-if="!total" class="dim" style="padding: 30px 0; text-align: center">
        还没有证据，先在左侧固化一条
      </p>

      <div v-else class="log" style="max-height: 520px">
        <div v-for="b in visible" :key="b.index" style="padding: 8px 0; border-bottom: 1px dashed var(--border)">
          <div>
            <span class="t">#{{ String(b.index).padStart(3, "0") }}</span>
            <span class="tag ok" style="margin-left: 8px">{{ b.kind }}</span>
            <span class="dim" style="margin-left: 8px">{{ b.ts.slice(0, 19).replace("T", " ") }}</span>
          </div>
          <div style="color: #c7d2e4; margin: 4px 0">{{ b.content }}</div>
          <div class="mono">prev {{ b.prev }}</div>
          <div class="mono">hash {{ b.hash }}</div>
        </div>
      </div>
    </div>
  </div>

  <ReportModal
    :open="reportOpen"
    title="司法举证完整取证报告"
    :sections="reportSections"
    :hash="headHash"
    :meta="{ reportId: `EVID-${total}` }"
    @close="reportOpen = false"
  />
</template>
