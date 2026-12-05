<script setup>
import { onActivated, onMounted, ref } from "vue";

const stats = ref({ documents: "—", categories: "—", uptime: "—", modules: 0 });

const capabilities = [
  {
    to: "/liveness",
    icon: "◉",
    title: "活体物理鉴伪",
    desc: "rPPG 从面部像素还原心跳节律，MediaPipe 捕捉侧脸、遮挡与关键点跳变，双重判定是否为真人。",
    action: "立即开启"
  },
  {
    to: "/honeypot",
    icon: "◎",
    title: "AI 蜜罐反制",
    desc: "LangGraph 状态机扮演糊涂老人拖延周旋，实时提取银行卡、链接与手机号，MCP 工具同步固定证据。",
    action: "立即开启"
  },
  {
    to: "/evidence",
    icon: "▣",
    title: "司法级哈希举证",
    desc: "检测结论与对话记录逐条 SHA-256 固化，形成可校验的哈希链，一键导出结构化举证材料。",
    action: "立即开启"
  },
  {
    to: "/cloud",
    icon: "⌁",
    title: "云原生观测台",
    desc: "查看容器真实 CPU / 内存与探针延迟，并在 HPA 沙盘里推动 QPS 滑块，观察 2→6 副本的扩缩容过程。",
    action: "立即开启"
  }
];

async function loadStats() {
  try {
    const res = await fetch("/health", { cache: "no-store" });
    const data = await res.json();
    stats.value = {
      documents: data.kb?.documents ?? "—",
      categories: data.kb?.categories ?? "—",
      uptime: Math.round(data.uptime_seconds ?? 0),
      modules: Object.values(data.modules || {}).filter(Boolean).length
    };
  } catch (err) {
    stats.value.documents = "离线";
  }
}

onMounted(loadStats);
onActivated(loadStats);
</script>

<template>
  <section class="hero">
    <div class="eyebrow">MULTIMODAL ANTI-FRAUD ENGINE · v5.0</div>
    <h1>
      真人还是 AIGC？<br />
      用生理信号给出<strong class="accent">可举证</strong>的答案
    </h1>
    <p class="lead">
      面对实时换脸与拟声诈骗，像素级鉴伪在高压缩视频下会失效。破相改从<strong>生理信号</strong>切入：隔空测心跳确认活体，
      再用 MediaPipe 捕捉物理破防痕迹，最后交给 LangGraph 蜜罐反向套取骗子账户，全程哈希固化。
    </p>

    <div class="badges">
      <span class="badge hi">rPPG</span>
      <span class="badge hi">MediaPipe</span>
      <span class="badge hi">LangGraph</span>
      <span class="badge hi">FastMCP</span>
      <span class="badge">Vue 3</span>
      <span class="badge">FastAPI</span>
      <span class="badge">Docker</span>
      <span class="badge">K8s / HPA</span>
    </div>

    <div class="kpi-row" style="margin-top: 22px">
      <div class="kpi">
        <div class="kpi-label">知识库条目</div>
        <div class="kpi-value">{{ stats.documents }}<small>条</small></div>
      </div>
      <div class="kpi">
        <div class="kpi-label">诈骗分类</div>
        <div class="kpi-value">{{ stats.categories }}<small>类</small></div>
      </div>
      <div class="kpi">
        <div class="kpi-label">模块在线</div>
        <div class="kpi-value">{{ stats.modules }}<small>/ 4</small></div>
      </div>
      <div class="kpi">
        <div class="kpi-label">引擎运行</div>
        <div class="kpi-value">{{ stats.uptime }}<small>s</small></div>
      </div>
    </div>
  </section>

  <section style="margin-top: 28px">
    <h2>四张能力卡片</h2>
    <div class="grid four">
      <article v-for="item in capabilities" :key="item.to" class="card">
        <div class="card-icon">{{ item.icon }}</div>
        <h3>{{ item.title }}</h3>
        <p>{{ item.desc }}</p>
        <RouterLink :to="item.to" class="btn primary" style="margin-top: 4px">
          {{ item.action }} →
        </RouterLink>
      </article>
    </div>
  </section>

  <section class="panel" style="margin-top: 22px">
    <h2>为什么是「生理信号 + 物理破防」</h2>
    <div class="grid three">
      <div>
        <h3>像素会骗人，血流不会</h3>
        <p class="muted">
          换脸模型渲染的是像素，但真人面部血管随心跳产生的微弱颜色变化（约 0.5% 亮度）极难被伪造。
          rPPG 从额头/脸颊 ROI 提取绿通道时序，FFT 找 0.7–3.5Hz 峰值即为心率。
        </p>
      </div>
      <div>
        <h3>伪造必然留下物理破绽</h3>
        <p class="muted">
          GAN 生成的头像在侧脸、手部遮挡、快速转头时会出现关键点跳变与轮廓撕裂。
          MediaPipe FaceMesh 逐帧比对 468 个关键点的运动一致性，异常即记事件。
        </p>
      </div>
      <div>
        <h3>只检测不够，要能反制</h3>
        <p class="muted">
          识别后由 LangGraph 接管对话，扮演容易上当的老人拖延时间，把骗子的话术、卡号、链接全部沉淀，
          再通过 MCP 工具推送告警——形成取证闭环。
        </p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.hero h1 {
  font-size: 36px;
  line-height: 1.32;
}

.accent {
  color: var(--cyan);
  font-weight: 700;
}

@media (max-width: 920px) {
  .hero h1 {
    font-size: 27px;
  }
}
</style>
