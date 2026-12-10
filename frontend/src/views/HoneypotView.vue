<script setup>
import { computed, nextTick, onActivated, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { modelConfig, openConfig } from "../composables/useConfig";
import ReportModal from "../components/ReportModal.vue";
import { loadState, saveState, clearState } from "../composables/usePersist";
import { buildKeywords, buildScene, inferCategory as inferCategoryByText, isDirty } from "../composables/useClassify";
import {
  actionsOf,
  bannerOf,
  complianceLineOf,
  copySummaryOf,
  explainHoneypot,
  honeypotLevel,
  riskActionOf
} from "../composables/verdict";
import { copyToClipboard } from "../composables/useClipboard";

const route = useRoute();
const router = useRouter();

const DRILL = [
  "喂？是王女士本人吗？这里是市公安局经侦支队。我们查到你的身份证被人冒用，在异地开立了一个涉案账户，需要你配合做资金核查。",
  "不要紧张，配合核查就行。你现在把卡里的钱转到一个安全账户，核查完 24 小时内原路退回。你卡里大概有多少钱？",
  "记一下：卡号 6222 0202 0011 8899 356，户名陈某某，开户行 XX 银行 XX 支行。转完把回单截图发我，这事不要跟任何人说。"
];

const SCENARIOS = [
  {
    key: "police",
    label: "冒充公检法",
    pool: [
      "我是市公安局经侦支队的，你名下银行卡涉嫌洗钱，请把钱转到安全账户 6222 0202 0011 8899 356，核查完原路退回。",
      "这里是检察院，你已被列入通缉名单，需要缴纳 5 万元保证金到 6217 0012 3456 7890 自证清白。",
      "我是反诈中心民警，你的身份证在异地开了涉案账户，先加我微信 13800138000 发材料过来。",
      "你涉嫌一起跨国洗钱案，资产已被冻结，必须马上把存款转入安全账户 6228 4801 2345 6789 012，否则今晚拘捕。",
      "我是法院执行局的，你有笔罚款没缴，登录 http://case-pay.top/refund 输入卡号就能处理。",
      "公安部专案组，你的手机号被用于诈骗，需要电话笔录，全程保密，先把 3 万元转到 6222 0202 0099 8877 665。",
      "我是经侦支队王警官，工号 05812，你的账户涉嫌洗钱，请拨 400-8123-456 转 3 分机核实。"
    ]
  },
  {
    key: "brush",
    label: "刷单返利",
    pool: [
      "加我微信领任务，先垫付 299 元下单，完成后连本带利返你 380，链接 http://t.cn/A6xk9abc",
      "我们平台招点赞员，日结 200，先做一单试试，垫付 158 到 6217 0012 3456 7890，马上返 190。",
      "新任务来了，这是连单，要做完三单才结算，你先垫 888，做完一起返 1200，客服 400-8123-456。",
      "下载这个 APP 接单 https://task-88.vip/invite，注册后充值 500 激活账户，佣金 15%。",
      "你上一单操作失误导致账户冻结，需要充值 3000 解冻，转到 6228 4801 2345 6789 012，解冻后全额退回。",
      "帮商家刷个销量，一单 30，做完立返，加 QQ 群 95123456 领任务。",
      "系统检测到你漏单，保证金 2000 必须补齐，否则之前垫付的钱不退，卡号 6217 0012 3456 7890。"
    ]
  },
  {
    key: "service",
    label: "冒充客服退款",
    pool: [
      "您的快递丢失了，我们双倍赔付，请提供银行卡号和短信验证码，客服电话 400-8123-456。",
      "我是平台客服，您买的商品有质量问题，现在给您三倍赔付，请加微信 13800138000 办理。",
      "您的百万保障即将扣费，需要手动关闭，点这个链接 http://vip-close.top/xz 操作。",
      "退款需要验证银行卡，请把卡号 6217 0012 3456 7890 和收到的验证码报给我。",
      "我是银行客服，您的账户异常已被冻结，请拨打 95-888 转人工核验身份。",
      "您的订单被误设成代理商，每月扣 500，需要配合取消，先转 1 元测试账户 6228 4801 2345 6789 012。",
      "理赔款已审批，需要您开启屏幕共享我远程指导，客服 400-8123-456。"
    ]
  }
];

const lastPick = ref({});
const scenarioBusy = ref("");

const saved = loadState("honeypot", { messages: [], result: null, turns: [], turnIndex: 0, sessionId: "" });

const messages = ref(saved.messages || []);
const result = ref(saved.result || null);
const turns = ref(saved.turns || []);
const turnIndex = ref(saved.turnIndex || 0);
const sessionId = ref(saved.sessionId || `HS-${Date.now().toString(36)}`);
const input = ref("");
const loading = ref(false);
const drilling = ref(false);
const sealing = ref(false);
const error = ref("");
const reportOpen = ref(false);
const reportHash = ref("");
const toast = ref("");
const incoming = ref(loadState("hp.context", null));

const scrollBox = ref(null);

async function scrollToEnd() {
  await nextTick();
  if (scrollBox.value) scrollBox.value.scrollTop = scrollBox.value.scrollHeight;
}

function persist() {
  saveState("honeypot", {
    messages: messages.value,
    result: result.value,
    turns: turns.value,
    turnIndex: turnIndex.value,
    sessionId: sessionId.value
  });
}

function pickLine(scenario) {
  const pool = scenario.pool;
  const avoid = lastPick.value[scenario.key];
  const candidates = pool.length > 1 ? pool.filter((line) => line !== avoid) : pool;
  const line = candidates[Math.floor(Math.random() * candidates.length)];
  lastPick.value = { ...lastPick.value, [scenario.key]: line };
  return line;
}

async function runScenario(scenario) {
  if (loading.value || drilling.value) return;
  scenarioBusy.value = scenario.key;
  try {
    await sendText(pickLine(scenario));
    toast.value = `已随机抽取「${scenario.label}」话术，右侧可看到实体、MCP 调用与状态流转`;
  } finally {
    scenarioBusy.value = "";
  }
}

async function chatOnce(text) {
  const history = messages.value.slice(0, -1).map((m) => ({ role: m.role, content: m.content }));
  const payload = {
    session_id: sessionId.value,
    utterance: text,
    history,
    turn_index: turnIndex.value
  };
  if (modelConfig.apiKey.trim()) {
    payload.api_key = modelConfig.apiKey.trim();
    payload.base_url = modelConfig.baseUrl.trim() || undefined;
    payload.model = modelConfig.model.trim() || undefined;
  }
  const res = await fetch("/api/v1/honeypot/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

async function sendText(text) {
  const clean = (text || "").trim();
  if (!clean || loading.value) return;

  messages.value.push({ role: "scam", content: clean });
  loading.value = true;
  error.value = "";
  scrollToEnd();

  try {
    const data = await chatOnce(clean);
    result.value = data;
    turns.value.push({ intent: data.intent, confidence: data.confidence });
    messages.value.push({ role: "ai", content: data.reply });
    turnIndex.value += 1;
    persist();
    scrollToEnd();
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    loading.value = false;
  }
}

async function send() {
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  await sendText(text);
}

async function runDrill() {
  if (drilling.value || loading.value) return;
  drilling.value = true;
  error.value = "";
  toast.value = "";
  messages.value = [];
  result.value = null;
  turns.value = [];
  turnIndex.value = 0;
  sessionId.value = `HS-${Date.now().toString(36)}`;
  persist();

  try {
    for (const line of DRILL) {
      messages.value.push({ role: "scam", content: line });
      scrollToEnd();
      const data = await chatOnce(line);
      result.value = data;
      turns.value.push({ intent: data.intent, confidence: data.confidence });
      messages.value.push({ role: "ai", content: data.reply });
      turnIndex.value += 1;
      persist();
      scrollToEnd();
      await new Promise((r) => setTimeout(r, 650));
    }
    toast.value = "一键演练完成：3 轮周旋，右侧已联动意图、卡号与 MCP 调用链";
  } catch (err) {
    error.value = `演练中断：${err.message}`;
  } finally {
    drilling.value = false;
  }
}

async function sealConversation() {
  if (!messages.value.length) return;
  sealing.value = true;
  try {
    const cards = allCards.value;
    const body = {
      kind: "蜜罐对话摘要",
      content: [
        `会话 ${sessionId.value}，共 ${messages.value.length} 轮`,
        `识别意图：${bestTurn.value?.intent || result.value?.intent || "—"}（置信度 ${(((bestTurn.value?.confidence ?? result.value?.confidence) || 0) * 100).toFixed(0)}%）`,
        cards.length ? `涉诈卡号：${cards.join("、")}` : "本轮未提取到卡号",
        `MCP 调用：${(result.value?.mcp_calls || []).length} 次`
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
    toast.value = `已固化到司法举证：第 ${data.item.index} 块`;
    router.push({ path: "/evidence", query: { sealed: data.item.index } });
  } catch (err) {
    error.value = `固化失败：${err.message}`;
  } finally {
    sealing.value = false;
  }
}

const CATEGORY_BY_INTENT_FALLBACK = [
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

const bestTurn = computed(() => {
  if (!turns.value.length) return null;
  return turns.value.reduce((acc, cur) => (cur.confidence > acc.confidence ? cur : acc), turns.value[0]);
});

// 四段式：把最佳轮意图合并回本轮结果，横幅/解释/动作共用一份口径
const mergedVerdict = computed(() => {
  const r = result.value;
  if (!r) return null;
  return {
    ...r,
    intent: bestTurn.value?.intent || r.intent || "",
    confidence: bestTurn.value?.confidence ?? r.confidence ?? 0
  };
});

const level = computed(() => honeypotLevel(mergedVerdict.value));
const banner = computed(() => bannerOf(level.value));
const why = computed(() => explainHoneypot(mergedVerdict.value));
const actions = computed(() => actionsOf(level.value));

// 合规留痕 / 复制 / PDF：report_id、检测时间都取后端返回值（会话级编号，首轮固定）
const reportId = computed(() => result.value?.report_id || "");
const kindLabel = "蜜罐会话反制";
// 存证状态按事实写：会话记录只落 honeypot_logs 表（无 hash 字段），不写 judicial_evidences
// 证据链；证据链要用户点固化才新增一块，且那一块是独立的文本摘要，不对应"本次会话已存证"。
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
  sessionId.value
    ? `/api/v1/report/pdf?kind=honeypot&session_id=${encodeURIComponent(sessionId.value)}`
    : ""
);
const copied = ref(false);

async function copyConclusion() {
  const ok = await copyToClipboard(copySummary.value);
  copied.value = ok;
  toast.value = ok ? "简明结论已复制，可直接粘贴到工单或转发" : "复制失败，请手动选中文字";
  setTimeout(() => {
    copied.value = false;
    toast.value = "";
  }, 2400);
}

function inferCategory() {
  const intent = bestTurn.value?.intent || result.value?.intent || "";
  const hit = CATEGORY_BY_INTENT_FALLBACK.find(([word]) => intent.includes(word));
  if (hit) return hit[1];
  return inferCategoryByText(`${intent} ${messages.value.map((m) => m.content).join(" ")}`);
}

function sinkToKnowledge() {
  if (!messages.value.length) return;
  const scamLines = messages.value.filter((m) => m.role === "scam").map((m) => m.content);
  const aiLines = messages.value.filter((m) => m.role === "ai").map((m) => m.content);
  const cards = allCards.value;
  const links = result.value?.entities?.links || [];

  const intent = bestTurn.value?.intent || result.value?.intent || "";
  const text = scamLines.join(" ") + " " + aiLines.join(" ");
  const dirty = isDirty(intent);
  const category = inferCategory();
  const keywords = dirty
    ? buildKeywords(text, category, 5)
    : [...new Set([intent, ...cards, ...links])].slice(0, 5);

  const payload = {
    scene: dirty ? buildScene(text, category) : `${intent}（蜜罐会话 ${sessionId.value.slice(-6)}）`,
    scamScript: scamLines.join("\n\n"),
    counterStrategy: aiLines.length ? aiLines[aiLines.length - 1] : "保持周旋、拖延转账，记录对方账户信息",
    category,
    riskLevel: cards.length || links.length ? "high" : "medium",
    keywords: keywords.join(",")
  };

  saveState("kb.prefill", payload);
  router.push({ path: "/cloud", query: { prefill: "1" } });
}

async function openReport() {
  try {
    const res = await fetch("/api/v1/evidence/list?limit=1", { cache: "no-store" });
    const data = await res.json();
    reportHash.value = data.head_hash || "";
  } catch (err) {
    reportHash.value = "";
  }
  reportOpen.value = true;
}

function reset() {
  messages.value = [];
  result.value = null;
  input.value = "";
  error.value = "";
  toast.value = "";
  turnIndex.value = 0;
  turns.value = [];
  clearState("honeypot");
}

const allCards = computed(() => {
  const cards = result.value?.entities?.cards || [];
  return [...new Set(cards)];
});

const reportSections = computed(() => {
  const lines = messages.value.map((m) => `${m.role === "scam" ? "骗子" : "AI 替身"}：${m.content}`);
  const v = mergedVerdict.value;
  return [
    { title: "一句话结论", lines: [v ? banner.value.title : "本轮会话尚无结论"] },
    { title: "通俗分析要点", lines: v ? why.value : ["暂无对话"] },
    { title: "下一步建议", lines: actions.value },
    {
      title: "对话记录",
      tech: true,
      lines: lines.length ? lines : ["暂无对话"]
    },
    {
      title: "意图与情报",
      tech: true,
      lines: [
        `识别意图：${bestTurn.value?.intent || result.value?.intent || "—"}，置信度 ${(((bestTurn.value?.confidence ?? result.value?.confidence) || 0) * 100).toFixed(0)}%`,
        `人设：${result.value?.persona || "—"}，生成方式：${result.value?.llm_used ? "真实大模型" : "RAG 模板"}`,
        allCards.value.length ? `涉诈卡号：${allCards.value.join("、")}` : "未提取到卡号"
      ]
    },
    {
      title: "MCP 调用链",
      tech: true,
      lines: (result.value?.mcp_calls || []).map((c, i) => `[${i + 1}] ${c.tool || c.name || "tool"} → ${c.status || c.result || "ok"}`)
    }
  ];
});

watch([messages, result, turnIndex], persist, { deep: true });

function consumeIncoming() {
  if (route.query.from === "liveness" && !messages.value.length) {
    toast.value = "已从活体鉴伪转入：可点「⚡ 一键 AI 对话」让蜜罐与骗子周旋";
  }
  if (route.query.test) {
    const payload = loadState("hp.test", null);
    if (payload && payload.text) {
      clearState("hp.test");
      toast.value = `已从知识飞轮带入「${payload.scene || "检索话术"}」，正在发送…`;
      sendText(payload.text);
    }
  }
}

onMounted(consumeIncoming);
onActivated(consumeIncoming);

onMounted(scrollToEnd);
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
        <div style="display: flex; gap: 8px; flex-wrap: wrap">
          <button class="btn primary" style="padding: 6px 12px" :disabled="drilling || loading" @click="runDrill">
            {{ drilling ? "演练中…" : "⚡ 一键 AI 对话" }}
          </button>
          <button class="btn ghost" style="padding: 6px 10px" @click="openConfig">模型配置</button>
          <button class="btn ghost" style="padding: 6px 10px" @click="reset">清空</button>
        </div>
      </div>

      <p v-if="incoming" class="notice" style="margin-top: 10px; font-size: 12.5px">
        来自鉴伪：<strong>{{ incoming.filename }}</strong> · 风险 {{ incoming.risk }}（{{ incoming.verdict }}）·
        {{ incoming.bpm }} BPM —— 建议先冻结转账，再让 AI 替身继续套取对方账户。
      </p>

      <p class="dim" style="font-size: 12px; margin-top: 10px">
        当前模式：<span class="tag" :class="modelConfig.apiKey ? 'ok' : 'warn'">{{
          modelConfig.apiKey ? "真实大模型" : "RAG 模板兜底"
        }}</span>
        <span v-if="modelConfig.apiKey" style="margin-left: 6px">{{ modelConfig.model }}</span>
      </p>

      <div class="divider"></div>

      <div ref="scrollBox" class="chat-scroll">
        <p v-if="!messages.length" class="dim" style="margin: auto">
          点下面的场景按钮，或粘贴一段真实话术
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

      <div class="scenario-hint">
        点击下方任意诈骗场景，一键模拟骗子发话并观察 AI 蜜罐反制全流程（实体提取 → MCP 调用 → 状态流转）
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap; margin: 10px 0">
        <button
          v-for="sc in SCENARIOS"
          :key="sc.key"
          class="btn ghost scenario-btn"
          :disabled="loading || drilling"
          @click="runScenario(sc)"
        >
          <span class="sc-label">{{ sc.label }}</span>
          <span class="sc-meta">{{ sc.pool.length }} 条话术 · 随机</span>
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
        <p class="compliance-line">{{ complianceLine }}</p>

        <div class="vbanner" :class="banner.tone">
          <span class="vb-icon">{{ banner.icon }}</span>
          <strong class="vb-title">{{ banner.title }}</strong>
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

        <details class="vtech">
          <summary>展开专业技术与司法存证详情</summary>
          <div class="divider"></div>

          <p v-if="result.warnings?.length" class="notice" style="margin-bottom: 12px">
            {{ result.warnings.join("；") }}
          </p>

          <div class="kpi-row" style="grid-template-columns: repeat(2, minmax(0, 1fr))">
            <div class="kpi">
              <div class="kpi-label">识别意图 · 最佳轮</div>
              <div class="kpi-value" style="font-size: 16px">{{ bestTurn?.intent || result.intent || "—" }}</div>
            </div>
            <div class="kpi">
              <div class="kpi-label">置信度 · 最佳轮</div>
              <div class="kpi-value">{{ ((bestTurn?.confidence ?? result.confidence) * 100).toFixed(0) }}<small>%</small></div>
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

          <template v-if="result.trace?.length">
            <div class="divider"></div>
            <h3>状态流转 · 最近一轮</h3>
            <div class="log">
              <div v-for="(step, i) in result.trace" :key="i">
                <span class="t">{{ String(i + 1).padStart(2, "0") }}</span>
                {{ step.node || step.step || step }}
                <span v-if="step.detail" class="dim">· {{ step.detail }}</span>
              </div>
            </div>
          </template>
        </details>
      </template>

      <div class="divider"></div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap">
        <button class="btn" :disabled="!messages.length || sealing" @click="sealConversation">
          {{ sealing ? "固化中…" : "➡️ 一键固化到司法举证" }}
        </button>
        <button class="btn ghost" :disabled="!result" @click="copyConclusion">
          {{ copied ? "✅ 已复制" : "📋 一键复制简明结论" }}
        </button>
        <button class="btn ghost" :disabled="!messages.length" @click="sinkToKnowledge">📥 一键沉淀到知识库</button>
        <button class="btn ghost" :disabled="!messages.length" @click="openReport">📄 一键生成完整取证报告</button>
      </div>
      <p v-if="toast" class="notice" style="margin-top: 10px">{{ toast }}</p>
    </div>
  </div>

  <ReportModal
    :open="reportOpen"
    title="蜜罐反制完整取证报告"
    :sections="reportSections"
    :hash="reportHash"
    hash-label="证据链当前链头（非本次检测结果）"
    :meta="{
      reportId,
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
