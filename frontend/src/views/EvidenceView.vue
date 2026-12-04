<script setup>
import { computed, onMounted, ref } from "vue";

const blocks = ref([]);
const kind = ref("鉴伪结论");
const content = ref("");
const operator = ref("analyst-01");
const busy = ref(false);
const error = ref("");
const verifyState = ref("");

const kinds = ["鉴伪结论", "蜜罐对话摘要", "涉诈情报", "人工复核意见"];

const storageKey = "poxiang.evidence.v5";

function hex(buffer) {
  return Array.from(new Uint8Array(buffer))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

async function sha256(text) {
  if (!window.crypto?.subtle) {
    throw new Error("当前页面不是安全上下文（需 https 或 localhost），浏览器拒绝提供 SHA-256");
  }
  const data = new TextEncoder().encode(text);
  return hex(await window.crypto.subtle.digest("SHA-256", data));
}

function load() {
  try {
    const raw = localStorage.getItem(storageKey);
    if (raw) blocks.value = JSON.parse(raw);
  } catch (err) {
    blocks.value = [];
  }
}

function persist() {
  try {
    localStorage.setItem(storageKey, JSON.stringify(blocks.value));
  } catch (err) {
    /* 隐私模式下忽略 */
  }
}

async function seal() {
  const text = content.value.trim();
  if (!text) return;
  busy.value = true;
  error.value = "";
  try {
    const prev = blocks.value.length ? blocks.value[blocks.value.length - 1].hash : "GENESIS";
    const ts = new Date().toISOString();
    const payload = `${prev}|${kind.value}|${text}|${operator.value}|${ts}`;
    const hash = await sha256(payload);
    blocks.value.push({
      index: blocks.value.length + 1,
      kind: kind.value,
      content: text,
      operator: operator.value,
      ts,
      prev,
      hash
    });
    persist();
    content.value = "";
    verifyState.value = "";
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    busy.value = false;
  }
}

async function verify() {
  verifyState.value = "";
  for (let i = 0; i < blocks.value.length; i += 1) {
    const b = blocks.value[i];
    const expectPrev = i === 0 ? "GENESIS" : blocks.value[i - 1].hash;
    const payload = `${b.prev}|${b.kind}|${b.content}|${b.operator}|${b.ts}`;
    const hash = await sha256(payload);
    if (b.prev !== expectPrev) {
      verifyState.value = bad(i, "前一哈希不匹配，链条被篡改");
      return;
    }
    if (hash !== b.hash) {
      verifyState.value = bad(i, "内容与哈希不一致，条目被修改");
      return;
    }
  }
  verifyState.value = { ok: true, text: `校验通过：${blocks.value.length} 个区块完整且首尾相接` };
}

function bad(i, text) {
  return { ok: false, text: `第 ${i + 1} 块异常：${text}` };
}

function exportReport() {
  const report = {
    system: "破相 PoXiang v5.0",
    generated_at: new Date().toISOString(),
    algorithm: "SHA-256",
    chain_length: blocks.value.length,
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

function clearAll() {
  if (!window.confirm("确认清空本机固化的全部证据？此操作不可撤销。")) return;
  blocks.value = [];
  persist();
  verifyState.value = "";
}

onMounted(load);

const total = computed(() => blocks.value.length);
const headHash = computed(() => (total.value ? blocks.value[total.value - 1].hash : "—"));
</script>

<template>
  <section class="page-head">
    <div class="eyebrow">EVIDENCE · SHA-256 CHAIN</div>
    <h1>司法级哈希举证</h1>
    <p class="lead">
      把鉴伪结论、对话摘要与涉诈情报逐条固化：每条记录的哈希由「前一条哈希 + 本条内容 + 时间戳」计算得出，
      任意一条被改动，后续链条都会断裂。适合作为内部取证与举证材料的完整性证明。
    </p>
  </section>

  <div class="grid two">
    <div class="panel">
      <h2>固化新证据</h2>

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
          {{ busy ? "计算哈希…" : "固化上链" }}
        </button>
        <button class="btn" :disabled="!total" @click="verify">校验整条链</button>
        <button class="btn ghost" :disabled="!total" @click="exportReport">导出举证材料</button>
        <button class="btn ghost" :disabled="!total" @click="clearAll">清空</button>
      </div>

      <p v-if="error" class="notice error" style="margin-top: 12px">{{ error }}</p>
      <p v-if="verifyState" class="notice" :class="{ error: !verifyState.ok }" style="margin-top: 12px">
        {{ verifyState.text }}
      </p>

      <div class="divider"></div>
      <table class="mini">
        <tr><th>区块数</th><td class="mono">{{ total }}</td></tr>
        <tr><th>链头哈希</th><td class="mono">{{ headHash }}</td></tr>
        <tr><th>存储位置</th><td class="dim">浏览器 localStorage（演示用，不离开本机）</td></tr>
      </table>
    </div>

    <div class="panel">
      <h2>哈希链</h2>
      <p v-if="!total" class="dim" style="padding: 30px 0; text-align: center">
        还没有证据，先在左侧固化一条
      </p>

      <div v-else class="log" style="max-height: 520px">
        <div v-for="b in blocks" :key="b.index" style="padding: 8px 0; border-bottom: 1px dashed #1d2b45">
          <div>
            <span class="t">#{{ String(b.index).padStart(3, "0") }}</span>
            <span class="tag ok" style="margin-left: 8px">{{ b.kind }}</span>
            <span class="dim" style="margin-left: 8px">{{ b.ts }}</span>
          </div>
          <div style="color: #c7d2e4; margin: 4px 0">{{ b.content }}</div>
          <div>prev {{ b.prev }}</div>
          <div style="color: var(--cyan)">hash {{ b.hash }}</div>
        </div>
      </div>
    </div>
  </div>
</template>
