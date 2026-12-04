<script setup>
import { nextTick, ref } from "vue";

const messages = ref([]);
const input = ref("");
const loading = ref(false);
const error = ref("");
const result = ref(null);
const turnIndex = ref(0);

const showConfig = ref(false);
const apiKey = ref("");
const baseUrl = ref("https://api.deepseek.com/v1");
const model = ref("deepseek-chat");

const presets = [
  { label: "冒充公检法", text: "我是市公安局经侦支队的，你的账户涉嫌洗钱，请把钱转到安全账户 6222 0202 0011 8899 356" },
  { label: "刷单返利", text: "加我微信领任务，先垫付 299 元下单，完成后连本带利返你 380，链接 http://t.cn/A6xk9abc" },
  { label: "冒充客服退款", text: "您的快递丢失了，我们双倍赔付，请提供银行卡号和短信验证码，客服电话 400-8123-456" }
];

const scrollBox = ref(null);

async function scrollToEnd() {
  await nextTick();
  if (scrollBox.value) scrollBox.value.scrollTop = scrollBox.value.scrollHeight;
}

function usePreset(p) {
  input.value = p.text;
}

async function send() {
  const text = input.value.trim();
  if (!text || loading.value) return;

  messages.value.push({ role: "scam", content: text });
  input.value = "";
  loading.value = true;
  error.value = "";
  scrollToEnd();

  const history = messages.value.slice(0, -1).map((m) => ({ role: m.role, content: m.content }));

  const payload = {
    utterance: text,
    history,
    turn_index: turnIndex.value
  };
  if (apiKey.value.trim()) {
    payload.api_key = apiKey.value.trim();
    payload.base_url = baseUrl.value.trim() || undefined;
    payload.model = model.value.trim() || undefined;
  }

  try {
    const res = await fetch("/api/v1/honeypot/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    result.value = data;
    messages.value.push({ role: "ai", content: data.reply });
    turnIndex.value += 1;
    scrollToEnd();
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    loading.value = false;
  }
}

function reset() {
  messages.value = [];
  result.value = null;
  input.value = "";
  error.value = "";
  turnIndex.value = 0;
}
</script>

<template>
  <section class="page-head">
    <div class="eyebrow">HONEYPOT · LANGGRAPH STATE MACHINE</div>
    <h1>AI 蜜罐反制周旋</h1>
    <p class="lead">
      粘贴骗子的话术，AI 会扮演容易上当的老人与其周旋，同时抽取银行卡、链接、手机号，
      并通过 MCP 工具推送告警。不填 API Key 时走 RAG 模板兜底，同样能跑通全流程。
    </p>
  </section>

  <div class="grid two">
    <div class="panel">
      <div style="display: flex; justify-content: space-between; align-items: center">
        <h2 style="margin: 0">对话</h2>
        <div style="display: flex; gap: 8px">
          <button class="btn ghost" style="padding: 6px 10px" @click="showConfig = !showConfig">
            {{ showConfig ? "收起配置" : "模型配置" }}
          </button>
          <button class="btn ghost" style="padding: 6px 10px" @click="reset">清空</button>
        </div>
      </div>

      <div v-if="showConfig" style="margin-top: 12px">
        <label class="field">API Key（留空 = 演示模式）</label>
        <input v-model="apiKey" type="password" placeholder="sk-..." />
        <div class="grid two" style="margin-top: 10px; gap: 10px">
          <div>
            <label class="field">Base URL</label>
            <input v-model="baseUrl" type="url" />
          </div>
          <div>
            <label class="field">Model</label>
            <input v-model="model" type="text" />
          </div>
        </div>
        <p class="dim" style="font-size: 12px; margin-top: 8px">
          Key 只随本次请求发送，不落库、不写日志。
        </p>
      </div>

      <div class="divider"></div>

      <div ref="scrollBox" class="chat-scroll">
        <p v-if="!messages.length" class="dim" style="margin: auto">
          先用下面的预设，或粘贴一段真实话术
        </p>
        <div v-for="(m, i) in messages" :key="i" class="bubble" :class="m.role">
          <span class="who">{{ m.role === "scam" ? "骗子" : "AI 替身" }}</span>
          {{ m.content }}
        </div>
        <div v-if="loading" class="bubble ai">
          <span class="who">AI 替身</span>
          正在思考……
        </div>
      </div>

      <div style="display: flex; gap: 8px; flex-wrap: wrap; margin: 12px 0">
        <button v-for="p in presets" :key="p.label" class="btn ghost" style="padding: 6px 10px; font-size: 12px" @click="usePreset(p)">
          {{ p.label }}
        </button>
      </div>

      <textarea v-model="input" placeholder="粘贴骗子的话术…" @keydown.ctrl.enter="send"></textarea>
      <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 10px">
        <span class="dim" style="font-size: 12px">Ctrl + Enter 发送</span>
        <button class="btn primary" :disabled="loading || !input.trim()" @click="send">发送</button>
      </div>

      <p v-if="error" class="notice error" style="margin-top: 12px">{{ error }}</p>
    </div>

    <div class="panel">
      <h2>状态与取证</h2>

      <div v-if="!result" class="dim" style="padding: 30px 0; text-align: center">
        对话开始后，这里显示意图、人设与 MCP 调用链
      </div>

      <template v-else>
        <div class="kpi-row" style="grid-template-columns: repeat(2, minmax(0, 1fr))">
          <div class="kpi">
            <div class="kpi-label">识别意图</div>
            <div class="kpi-value" style="font-size: 16px">{{ result.intent || "—" }}</div>
          </div>
          <div class="kpi">
            <div class="kpi-label">置信度</div>
            <div class="kpi-value">{{ (result.confidence * 100).toFixed(0) }}<small>%</small></div>
          </div>
          <div class="kpi">
            <div class="kpi-label">当前人设</div>
            <div class="kpi-value" style="font-size: 15px">{{ result.persona || "—" }}</div>
          </div>
          <div class="kpi">
            <div class="kpi-label">生成方式</div>
            <div class="kpi-value" style="font-size: 15px">
              {{ result.llm_used ? "真实大模型" : "RAG 模板" }}
            </div>
          </div>
        </div>

        <div class="divider"></div>
        <h3>涉诈情报</h3>
        <p v-if="!result.entities.cards.length && !result.entities.links.length && !result.entities.phones.length" class="dim">
          本轮未提取到实体
        </p>
        <div v-else style="display: flex; gap: 8px; flex-wrap: wrap">
          <span v-for="c in result.entities.cards" :key="c" class="tag bad">卡号 {{ c }}</span>
          <span v-for="l in result.entities.links" :key="l" class="tag warn">链接 {{ l }}</span>
          <span v-for="p in result.entities.phones" :key="p" class="tag warn">电话 {{ p }}</span>
        </div>

        <div class="divider"></div>
        <h3>MCP 调用链</h3>
        <div v-if="result.mcp_calls.length" class="log">
          <div v-for="(call, i) in result.mcp_calls" :key="i">
            <span class="t">[{{ i + 1 }}]</span>
            {{ call.tool || call.name || "tool" }}
            <span class="dim">→ {{ call.status || call.result || "ok" }}</span>
          </div>
        </div>
        <p v-else class="dim">本轮无 MCP 调用</p>

        <template v-if="result.trace.length">
          <div class="divider"></div>
          <h3>状态流转</h3>
          <div class="log">
            <div v-for="(step, i) in result.trace" :key="i">
              <span class="t">{{ String(i + 1).padStart(2, "0") }}</span>
              {{ step.node || step.step || step }}
              <span v-if="step.detail" class="dim">· {{ step.detail }}</span>
            </div>
          </div>
        </template>
      </template>
    </div>
  </div>
</template>
