<div align="center">

# 👁️ PoXiang（破相）—— 多模态 AIGC 反诈鉴伪与智能体反制系统

**基于 rPPG 生物活体信号提取、MediaPipe 物理破防、LangGraph + ChromaDB 蜜罐工作流与 FastMCP 外部工具链的端到端反诈工程方案**

[![在线体验（国内直连）](https://img.shields.io/badge/%E5%9C%A8%E7%BA%BF%E4%BD%93%E9%AA%8C-%E5%9B%BD%E5%86%85%E7%9B%B4%E8%BF%9E-22d3ee?style=for-the-badge)](https://www.modelscope.cn/studios/Ljr93311/PoXiang-AntiFraud)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue?logo=python)](https://www.python.org/)
[![Vue 3](https://img.shields.io/badge/Vue-3.5-42b883?logo=vuedotjs)](https://vuejs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi)](https://fastapi.tiangolo.com/)
[![Docker](https://img.shields.io/badge/Docker-%E5%8D%95%E5%AE%B9%E5%99%A8-2496ED?logo=docker)](https://www.docker.com/)
[![K8s](https://img.shields.io/badge/K8s-HPA%20Ready-326CE5?logo=kubernetes)](k8s/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**[🚀 在线体验（国内直连）](https://www.modelscope.cn/studios/Ljr93311/PoXiang-AntiFraud)** · [这是什么](#-这是什么为什么需要它) · [界面预览](#-界面预览) · [一条命令启动](#-一条命令启动) · [系统架构](#-系统架构) · [API 接口表](#-api-接口表) · [Docker 部署](#-docker-部署从零到一)

</div>

> **v5.1 · Vue 3 + FastAPI 单容器融合架构** — 一个镜像同时托管 Vue 3 前端与 FastAPI 服务（同源、无跨域），11MB MediaPipe 模型预置进镜像，首次鉴伪 **约 4 秒**（v4 需等 85 秒下载）；K8s 三份清单通过 `kubeconform -strict` 静态校验；鉴伪、蜜罐、举证全链路写入数据库（SQLite 本地 / PostgreSQL + Supabase 均可）。

---

## 🧩 这是什么？为什么需要它

实时换脸与拟声克隆的成本，已经降到「一段 30 秒的公开视频」就能伪造一个熟人。于是出现了一类新的诈骗场景：**视频里看得见脸、听得到声音，但对面不是本人**——冒充老板开会要求转账、冒充子女说出车祸、冒充公检法视频办案。

要回答的其实只有一个问题：**镜头前这个人，真的是在呼吸的活人吗？**

传统方案靠像素级模型判图，一旦视频被微信/QQ 压缩，伪影被抹平，准确率断崖下跌；而且多数产品只停在「弹窗提示风险」，既不能反制，也留不下证据。

**PoXiang（破相）换了一条路：不猜像素，测生理。**

| 它做什么 | 具体怎么做 |
| :--- | :--- |
| **判真假** | rPPG 从面部皮肤绿通道还原心跳（0.7–3.5 Hz 带通 + FFT）——AI 换脸没有真实血流；再用 MediaPipe 逐帧查侧脸、遮挡、关键点跳变 |
| **主动破防** | 生成捏鼻梁、手掌遮脸、侧头 45°、张嘴眨眼等挑战口令，让对方现场做动作，穿模与掉帧骗不了人 |
| **反制取证** | LangGraph 扮演容易上当的老人拖延骗子，套出卡号 / 链接 / 手机号；FastMCP 工具同步固定证据 |
| **可举证** | 结论与对话逐条 SHA-256 固化上链，一键生成可打印的取证报告 |
| **可生长** | 单容器部署（Vue + FastAPI 同源），GitHub Actions 每周自动采集最新案例并回写知识库 |

**适用**：视频通话核验、远程开户/面审辅助、企业付款前复核、反诈宣传演示。
**不适用**：不能替代司法鉴定；强光、低分辨率、遮挡严重时结论只作人工复核参考（见 [已知局限](#-已知局限与演进方向)）。

下面这张图就是完整链路：一次视频鉴伪 → 一键转蜜罐 → 套出卡号 → 固化上链 → 出报告。

---

## 📸 界面预览

> 截图取自本地实跑实例（1440×900），使用仓库内置演示样本，不含真实受害者素材。

**① 总览** — 一句话定位、8 个技术栈徽章、实时知识库 KPI、四张能力卡片

![总览首页](docs/images/01-overview.png)

**② 活体与物理破防鉴伪** — rPPG 实测波形 vs 参考波、频谱峰值、风险拆解、物理事件表

![活体鉴伪](docs/images/02-liveness.png)

**③ AI 蜜罐 + MCP 追踪** — 多轮周旋、意图识别、涉诈情报与 MCP 调用链

![AI 蜜罐](docs/images/03-honeypot.png)

**④ 司法级哈希举证** — SHA-256 哈希链，prev / hash 逐块固化，可一键导出

![司法举证](docs/images/04-evidence.png)

**⑤ 云原生观测台 + 知识飞轮** — 真实 CPU / 内存 / 探针延迟、HPA 扩缩容沙盘、RAG 检索与沉淀

![云原生观测台](docs/images/05-cloud.png)

---

## 🚀 一条命令启动

```bash
git clone https://github.com/DONK380/PoXiang-AntiFraud.git
cd PoXiang-AntiFraud
docker compose up -d --build
```

| 入口 | 地址 | 说明 |
| :--- | :--- | :--- |
| **在线体验（国内直连）** | <https://www.modelscope.cn/studios/Ljr93311/PoXiang-AntiFraud> | 魔搭托管，免安装 |
| **Vue 全栈界面（本地）** | <http://localhost:8080> | 5 个路由页，与 API 同源，无跨域 |
| **API 文档** | <http://localhost:8080/docs> | Swagger，全部接口可 Try it out |

- **模型已预置**：11MB MediaPipe 模型随镜像分发，首次鉴伪约 **4 秒**（v5.0 之前需要等 85 秒下载）。
- **数据自动落库**：启动时执行 ETL（去重 / 修分类 / 标准化风险）写入 `antifraud_kb`；鉴伪、蜜罐、举证记录同步入库。
- **知识会自动生长**：飞轮页一键联网采集最新视频诈骗案例；GitHub Actions 每周一无人值守采集并回写仓库。
- 首次构建 3–8 分钟（npm + pip 依赖全量下载），之后命中缓存约 20 秒。
- 端口被占用、Docker 未启动等排错见 [Docker 部署](#-docker-部署从零到一) 第 9 节。

## 🏗️ 系统架构

```mermaid
graph TD
    A[浏览器 / 第三方系统] --> B[Vue 3 前端<br/>5 个路由页 · 深色科技风]
    B -->|同源 /api/v1| API[FastAPI 网关<br/>CORS · X-Process-Time · 异常兜底 · SPA 托管]

    subgraph 视觉与信号处理层
        API --> C1[OpenCV + NumPy/SciPy<br/>rPPG 绿通道 FFT 心率提取]
        API --> C2[MediaPipe FaceMesh<br/>侧脸/遮挡物理穿帮检测]
    end

    subgraph 智能体编排层
        API --> D1[LangGraph 状态机工作流]
        D1 <--> D2[(ChromaDB<br/>370 条反诈话术 RAG)]
        D1 --> D3[正则提取涉诈账号/链接]
    end
    
    subgraph 数据层
        API --> DB[(SQLAlchemy<br/>SQLite / PostgreSQL)]
    end

    subgraph 外部工具层 - FastMCP 协议解耦
        D3 -- MCP Client 动态调用 --> E[FastMCP Server]
        E --> F1[Webhook 外部手机告警<br/>飞书/钉钉/企微]
        E --> F2[外部威胁情报核验]
        E --> F3[司法级 PDF 取证归档<br/>SHA-256 哈希防篡改]
    end
```

### 🔁 全链路数据流转

```mermaid
flowchart LR
    A([视频输入<br/>上传 / 实时流]) --> B1[rPPG 心率鉴伪<br/>G 通道 + FFT]
    A --> B2[MediaPipe 物理破防<br/>偏航 / 遮挡 / 跳变]
    B1 --> C{综合风险评分}
    B2 --> C
    C -->|中高风险| D[LangGraph 蜜罐状态机]
    C -->|低风险| Z[放行并写入审计]
    D <--> E[(ChromaDB<br/>370 条自进化库)]
    D --> F[FastMCP 工具链]
    F --> G[Webhook 紧急告警<br/>飞书 / 钉钉 / 企微]
    F --> H[司法级 PDF 归档<br/>SHA-256 防篡改]
    G --> I([反诈中心 / 开户行])
    H --> I
```

> 每一步都可在网页的 **MCP 协议实时追踪面板** 中看到 `tools/list → tools/call → response` 的完整往返。

---

## 🔌 API 接口表

全部接口同源（`8080`），无跨域配置；Swagger 见 `/docs`。

| 方法 | 路径 | 用途 |
| :--- | :--- | :--- |
| `GET` | `/health` | 引擎版本、知识库条数、模块可用性、CPU/内存、数据库状态 |
| `POST` | `/api/v1/detect/video` | 上传视频 → rPPG + MediaPipe 结构化报告（自动入库） |
| `POST` | `/api/v1/liveness/analyze` | 同上（别名），额外返回 `pipeline_steps` 五步真实耗时 |
| `GET` | `/api/v1/history/videos` | 鉴伪历史（含完整报告 payload，可回看） |
| `POST` | `/api/v1/honeypot/chat` | 诈骗话术 → 反制回复 + 涉诈情报（自动入库） |
| `GET` | `/api/v1/history/honeypot` | 蜜罐对话历史（意图 / 卡号 / MCP 调用） |
| `POST` | `/api/v1/kb/evolve` | 新套路实时沉淀进内存知识库 |
| `GET` | `/api/v1/kb/search` | 语义检索反诈话术（top_k 可调） |
| `GET` | `/api/v1/kb/recent` | 最近沉淀条目 |
| `GET` | `/api/v1/kb/cleaning-report` | 数据清洗统计 + 数据库连接状态 |
| `POST` | `/api/v1/kb/clean` | 重新执行清洗（`?force=true` 清空重建） |
| `POST` | `/api/v1/kb/web-harvest` | 联网采集最新视频诈骗案例（关键词 + 条数），去重入库并热更新 |
| `GET` | `/api/v1/evidence/list` | 司法哈希链（按块倒序，含链头哈希） |
| `POST` | `/api/v1/evidence/add` | 服务端计算 SHA-256 并固化一条证据 |

```bash
# 蜜罐对话
curl -X POST http://localhost:8080/api/v1/honeypot/chat \
  -H "Content-Type: application/json" \
  -d '{"utterance":"我是经侦支队的，把钱转到安全账户 6222 0202 0011 8899 356"}'

# 视频鉴伪
curl -X POST http://localhost:8080/api/v1/detect/video \
  -F "file=@assets/demo/face_sample_12s.mp4"
```

---

## ✨ 核心功能

- **💓 隔空测心率（rPPG）生物活体鉴伪**
  利用 OpenCV + MediaPipe 锁定人脸额头/脸颊 ROI 区域，提取皮肤绿色通道（G 通道）的微弱周期性光电容积脉搏波，通过带通滤波与 FFT 频谱分析计算真实心率（BPM）与信噪比（SNR），有效对抗视频压缩，输出“真人平滑脉搏波 vs AI 杂乱噪点”可视化对比。
- **🛡️ 主动式物理破防核验**
  针对实时换脸在大角度侧脸、手部遮挡面部时极易穿帮的物理特性，推送自然交互指令（如摸鼻子、侧头），后台通过 MediaPipe FaceMesh 实时捕捉关键点丢失与边缘跳变，记录穿帮时间戳。
- **🍯 LangGraph + ChromaDB 反诈蜜罐工作流**
  内置 ChromaDB 反诈话术向量库（RAG），由 LangGraph 编排状态机：自动识别诈骗意图 → 检索反制话术 → 启用“AI 替身”扮演糊涂人设与骗子周旋 → 正则自动提取对方银行卡号、收款码或涉诈链接。
- **🔌 真·FastMCP 外部工具链与协议追踪**
  独立封装标准 `FastMCP` 服务端，对外暴露外部 Webhook 实时告警（支持飞书/钉钉/企业微信机器人）、威胁情报校验、带 SHA-256 哈希指纹的司法级 PDF 取证报告生成三大工具，并在前端提供**黑客终端风格的 MCP 协议实时追踪面板**。

---

## 🧠 三类工程痛点与技术取舍

首屏讲了「为什么需要它」，这里展开三个具体工程难点，以及项目为此做的取舍：

| 工程痛点 | 为什么会发生 | 本项目的选择 | 代价 |
| :--- | :--- | :--- | :--- |
| **像素鉴伪在压缩下失效** | 微信/QQ 强压缩会抹平 GAN 伪影，单一 CNN 直接掉点 | 不看像素纹理，改测**生理信号**：rPPG 取绿通道心跳，换脸没有血流 | 需要 ≥3 秒、正脸、光照稳定的画面 |
| **只检测不反制，拿不到证据** | 传统产品止于弹窗提示，骗子挂了电话就消失 | LangGraph 蜜罐**主动周旋**，扮演糊涂老人套卡号，MCP 同步固定证据 | 多轮对话耗时，需要话术库支撑 |
| **工具调用与业务强耦合** | 告警、PDF、情报校验硬编码在业务里，换一家就重写 | FastMCP 把外部能力做成**标准工具**，Agent 按需调用并留可观测轨迹 | 多一层协议，调试链路更长 |

一句话：这不是又一个「鉴伪模型」，而是把 **检测 → 反制 → 取证 → 举证** 串成可运行闭环的工程方案。

---

## 🎬 三分钟演示路径

不想读文档？按这个顺序点，三分钟看完所有能力：

| # | 操作 | 你会看到 |
| :--- | :--- | :--- |
| 1 | 打开 <https://www.modelscope.cn/studios/Ljr93311/PoXiang-AntiFraud>（本地部署则用 `http://localhost:8080`） | 深色总览页：定位一句话、8 个技术栈徽章、实时知识库条数 |
| 2 | 点「活体物理鉴伪」→ 一键加载演示样本 | 风险分 / BPM / SNR / 帧数 + 物理破防事件表（模型已预置，约 4 秒） |
| 3 | 进「AI 蜜罐」→ 点预设「冒充公检法」 | 多轮周旋、意图识别、右侧 MCP 调用链与提取到的卡号 |
| 4 | 进「司法举证」→ 固化一条 → 校验整条链 | SHA-256 哈希链、篡改检测、一键导出 JSON |
| 5 | 进「云原生观测台」→ 拖 QPS 滑块 | 真实 CPU / 内存 / 探针延迟 + 2→6 副本扩缩容动画 |
| 6 | 打开 `http://localhost:8080/docs` | Swagger，全部接口可直接 Try it out |



---

## 🔄 RAG 自进化闭环

| 环节 | 实现 |
| :--- | :--- |
| **离线语料** | `data/antifraud_kb.json`：**370 条 / 10 类**（含 40 条 AIGC 视频诈骗专项存量），字段 `id` / `title` / `content` / `category` / `scam_script` / `risk_level` / `counter_strategy` / `keywords` |
| **在线检索** | ChromaDB 内存实例 + 字符 n-gram 哈希向量（不下载 embedding 模型、不产生 `chroma_db/`）；同一份语料经 ETL 落入 `antifraud_kb` 供统计与清洗 |
| **新套路沉淀** | 蜜罐页「沉淀上链」与观测台「知识飞轮」：一键从会话提炼 → 写入内存集合与 `antifraud_kb`（热更新，下一次检索即命中）→ 可导出 |
| **联网采集** | 飞轮页「🌐 一键联网采集」或 `POST /api/v1/kb/web-harvest`：检索最新视频诈骗新闻 → 规则/LLM 结构化 → 去重入库 → RAG 热更新；网络受限自动降级内置扩展池 |
| **定时进化** | `.github/workflows/kb_auto_harvest.yml`：每周一自动采集 → ETL 清洗 → `validate_kb.py` 校验 → 有新增则回写 `main` 并触发魔搭同步 |
| **持续演进** | `.github/workflows/ci_and_evolve.yml`：push 与每周一定时触发，自动校验 JSON 结构与去重并执行 `pytest` |

> 数据飞轮：`线上会话 → 人工确认 → 沉淀入库 → 导出合并 → CI 校验 → 下次部署生效`。

---

## 🛠️ 技术栈与选型说明

| 模块分层 | 核心技术 / 依赖库 | 选型理由 |
| :--- | :--- | :--- |
| **前端交互与可视化** | `Vue 3`、`Vite`、`Vue Router` | 5 个路由页的深色科技风 SPA；直接以 SVG 绘制 rPPG 波形与频谱，零图表库依赖；构建产物由 FastAPI 同源托管 |
| **生物信号与视觉** | `OpenCV (headless)`、`NumPy`、`SciPy`、`MediaPipe` | 轻量化 CPU 即可实时运行，无需昂贵 GPU；`headless` 版本完美适配 Linux 云端部署 |
| **RAG 与 Agent 编排** | `LangGraph`、`ChromaDB`、`OpenAI SDK` | 状态机精准控制蜜罐周旋流转，避免大模型失控；兼容 DeepSeek/硅基流动等主流接口 |
| **外部工具协议** | `FastMCP`、`Requests`、`ReportLab / FPDF2` | 基于标准 MCP 协议实现 AI 能力与外部通知/文件系统的彻底解耦，易于扩展 |
| **微服务接口层** | `FastAPI`、`Uvicorn`、`Pydantic` | 自动生成 OpenAPI/Swagger；Pydantic 做入参校验；CPU 密集任务走线程池不阻塞事件循环 |
| **云原生基础设施** | `Docker`（两阶段构建）、`docker compose`、`Kubernetes (HPA)` | node 阶段编译前端 → python 阶段运行并预置 11MB 模型；探针 + 配额 + 2–6 副本弹性伸缩 |

---

## 📂 项目目录结构

```text
PoXiang-AntiFraud/
├── api/                          # FastAPI 后端网关
│   ├── server.py                 # 路由 / 中间件 / SPA 托管 / 业务编排
│   ├── database.py               # 数据访问层（SQLite / PostgreSQL 自适应）
│   └── models.py                 # 4 张表：鉴伪 / 蜜罐 / 举证 / 知识库
├── frontend/                     # Vue 3 + Vite 前端（5 个路由页）
│   ├── src/views/                # 总览 / 活体鉴伪 / 蜜罐 / 举证 / 观测台
│   ├── src/components/           # 模型配置弹窗、取证报告弹窗
│   ├── src/composables/          # 全局配置与 localStorage 持久化
│   ├── package.json              # 依赖与构建脚本
│   └── dist/                     # 构建产物（gitignore，镜像内由 node 阶段生成）
├── Dockerfile                    # 两阶段：node 构建前端 → python 运行 + 模型预置
├── docker-compose.yml            # 单机编排：poxiang-api(8080→7860)
├── .dockerignore                 # 构建上下文瘦身（排除密钥 / 缓存）
├── k8s/                          # 生产清单（已通过 kubeconform -strict）
│   ├── deployment.yaml           # 2 副本、资源配额、/health 探针、Secret 注入
│   ├── service.yaml              # ClusterIP + 可选 NodePort
│   └── hpa.yaml                  # HPA：2–6 副本，CPU 70% 触发扩容
├── assets/
│   └── demo/                     # 内置演示视频（370KB，随镜像分发）
├── data/
│   ├── antifraud_kb.json         # 370 条反诈语料源文件（含 40 条 AIGC 视频专项）
│   └── poxiang.db                # 运行时 SQLite（gitignore）
├── scripts/
│   ├── clean_and_seed_db.py      # 清洗 + 入库（去重 / 修分类 / 标准化风险）
│   ├── web_harvest_kb.py         # 联网采集 + 结构化 + 去重入库（API / CI 共用）
│   ├── run_benchmark.py          # 本地基准评测（内存 / 抽取 P-R / 视频基线）
│   ├── build_antifraud_kb.py     # 语料批量生成（80 场景 × 4 渠道）
│   ├── prefetch_models.py        # 构建期预下载 11MB MediaPipe 模型
│   └── validate_kb.py            # CI 校验：字段 / 规模 / 去重
├── .github/workflows/
│   ├── ci_and_evolve.yml         # 校验 + 回归 + K8s 静态校验 + 镜像构建
│   ├── sync-modelscope.yml       # 推 main 后自动同步魔搭
│   └── kb_auto_harvest.yml       # 每周定时联网采集并回写知识库
├── tests/
│   └── test_api.py               # FastAPI 接口用例（TestClient）
├── docs/images/                  # 界面预览截图（README 直接引用）
├── requirements.txt              # Python 依赖（含 SQLAlchemy / psycopg）
├── LICENSE                       # MIT 开源协议
└── modules/                      # 核心业务分层模块
    ├── vision/
    │   ├── rppg.py               # rPPG 绿色通道提取与 FFT 频谱分析
    │   └── mediapipe_check.py    # MediaPipe FaceMesh 物理破防检测
    ├── agent/
    │   ├── rag_store.py          # ChromaDB 反诈话术库（内存实例 + 降级检索）
    │   └── honeypot_graph.py     # LangGraph 反诈蜜罐状态机编排
    └── mcp/
        ├── mcp_server.py         # 独立 FastMCP 服务端（告警、情报校验、PDF 取证）
        └── bridge.py             # FastMCP 客户端桥接（真协议调用 + 直连降级）
```

---

## 🧪 本地 Python 调试（可选）

> 只是想跑起来看效果，请直接用上面的 [一条命令启动](#-一条命令启动)。本节面向需要改代码 / 断点调试的开发者。

### 1. 环境准备
- Python **3.10 及以上**
- Git

### 2. 克隆仓库
```bash
git clone https://github.com/DONK380/PoXiang-AntiFraud.git
cd PoXiang-AntiFraud
```

### 3. 创建虚拟环境并安装依赖（推荐）
```bash
# Windows
python -m venv venv
venv\Scripts\activate

# macOS / Linux
python3 -m venv venv
source venv/bin/activate

# 安装依赖
pip install -r requirements.txt
```

### 4. 配置密钥（可选）
项目支持**零配置演示模式**（未填 Key 时自动降级为内置模拟数据，保证开箱即用）。如需体验真实大模型蜜罐与外部手机告警，可采用以下任一方式配置：
- **方式 A（推荐）**：启动网页后，直接在左侧边栏的密码框中输入 `API Key`、`Base URL`（兼容 OpenAI / DeepSeek / 硅基流动格式）及可选的 `Webhook URL`。
- **方式 B**：在根目录新建 `.env` 文件（该文件已被 `.gitignore` 严格忽略，绝不会上传）：
  ```env
  OPENAI_API_KEY=your_api_key_here
  OPENAI_BASE_URL=https://api.deepseek.com/v1
  ALERT_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/your_token
  ```

### 5. 启动应用
```bash
# 先构建前端（只需一次，改动前端后重跑）
cd frontend && npm install && npm run build && cd ..

# 启动后端网关（同时托管 frontend/dist）
uvicorn api.server:app --reload --port 7860
```
启动后浏览器打开 `http://localhost:7860`。

---

## 🐳 Docker 部署（从零到一）

> 这一节面向**第一次接触 Docker** 的读者。命令可以直接复制，每一步都写了「在做什么」和「怎么算成功」。
> 全程不需要预先安装 Python、数据库或 API Key。

### 0. 先看全貌

整个部署就是三条命令：

```bash
git clone https://github.com/DONK380/PoXiang-AntiFraud.git
cd PoXiang-AntiFraud
docker compose up -d --build
```

跑起来之后你会得到两个服务：

| 访问地址 | 内容 | 说明 |
| :--- | :--- | :--- |
| <http://localhost:8080> | Vue 全栈界面 | 总览 / 活体鉴伪 / 蜜罐 / 举证 / 观测台 |
| <http://localhost:8080/docs> | FastAPI Swagger | 四个接口可直接 Try it out |
| <http://localhost:8080/health> | 健康检查 | 版本、CPU / 内存、知识库条数、模块状态 |

**耗时预期**：首次构建 3–8 分钟（要下载约 1.5GB 的 Python 依赖），之后每次启动 20 秒左右。

---

### 1. 安装 Docker Desktop

#### 1.1 下载

打开 <https://www.docker.com/products/docker-desktop/>，按系统下载：

- **Windows**（64 位，Win10 22H2 / build 19045 及以上，或 Win11）
- **macOS**（Intel 芯片选 x86，M 系列选 Apple Silicon）
- **Linux**（Ubuntu / Debian 用 `curl -fsSL https://get.docker.com | sh` 更轻量，不需要 Desktop）

#### 1.2 Windows 用户注意 WSL2

Docker Desktop 在 Windows 上依赖 WSL2（Windows Subsystem for Linux）。如果这台机器从没装过：

```powershell
# 管理员 PowerShell
wsl --install
# 执行完需要重启电脑
```

安装 Docker Desktop 时保持勾选 **Use WSL 2 instead of Hyper-V**，其余默认即可。

> 安装目录可以用 `Docker Desktop Installer.exe install --installation-dir="D:\Docker" --wsl-default-data-root="D:\Docker\wsl-data"` 改到非系统盘（数据盘会占几个 GB）。

#### 1.3 验证安装（三条都要过）

```bash
docker --version              # 有版本号输出即可（本文实测 29.x）
docker compose version        # 期望 Docker Compose version v2.x
docker run --rm hello-world   # 期望打印 Hello from Docker!
```

三条命令分别验证：**CLI 有没有装好**、**Compose 插件在不在**、**引擎能不能真的跑容器**。

常见情况：

| 现象 | 原因 | 解决 |
| :--- | :--- | :--- |
| `docker: command not found` | 终端是在安装前打开的，PATH 没刷新 | 关掉终端重开 |
| `Cannot connect to the Docker daemon` | Docker Desktop 没启动 | 打开它，等托盘鲸鱼图标变绿 |
| `hello-world` 卡住不动 | 拉不到 Docker Hub | 见第 9 节 Q5（配置代理或直连） |

---

### 2. 获取代码

```bash
git clone https://github.com/DONK380/PoXiang-AntiFraud.git
cd PoXiang-AntiFraud
```

没装 git 的话，点 GitHub 页面右上角 **Code → Download ZIP**，解压后进入目录，效果一样。

---

### 3. 启动

```bash
docker compose up -d --build
```

这条命令做了三件事：

1. **`--build`**：按 `Dockerfile` 构建镜像——装 Linux 图形库 → 装 Python 依赖 → 拷入代码
2. **建网络**：创建一个内部网络，让 api 和 web 两个容器能互相访问
3. **按依赖启动**：先起 `poxiang-api`，等它的健康检查通过，再起 `poxiang-web`

`-d` 表示后台运行。**不加 `-d` 会把日志一直刷在终端里**，看起来像卡住，其实是在正常运行——面试演示时建议加 `-d`。

成功时终端会打印：

```
✔ Container poxiang-api  Healthy
✔ Container poxiang-web  Started
```

---

### 4. 确认部署成功（三步）

**第一步：看容器状态**

```bash
docker compose ps
```

```
NAME            STATUS                    PORTS
poxiang-api-1   Up 25 seconds (healthy)   0.0.0.0:8080->7860/tcp
```

两行都要是 `Up ... (healthy)`：

- `starting` → 还在初始化，等 10 秒再看
- `restarting` 或 `unhealthy` → 起不来，进第二步看日志

**第二步：看接口**

```bash
curl http://localhost:8080/health
```

期望的关键字段：

```json
{"status":"ok","version":"5.0.0","kb":{"documents":370,"categories":10}}
```

**第三步：看界面**

浏览器打开 <http://localhost:8080>，能看到深色总览页与四张能力卡片，就是完整成功。

失败时第一时间看日志，而不是猜：

```bash
docker compose logs --tail 50 api
docker compose logs --tail 50 web
```

---

### 5. 演示路径

部署成功后就该看效果了，按顶部 [🎬 三分钟演示路径](#-三分钟演示路径) 走一遍即可——
六步覆盖视频鉴伪、蜜罐反制、知识沉淀、PDF 举证和 Swagger。

---

### 6. 常用命令

| 目的 | 命令 |
| :--- | :--- |
| 启动 | `docker compose up -d` |
| 停止（保留容器和数据） | `docker compose stop` |
| 删除容器与网络（保留镜像、模型卷） | `docker compose down` |
| 连模型卷一起清空 | `docker compose down -v` |
| 重新构建镜像 | `docker compose build` |
| 强制全量重建（不用缓存） | `docker compose build --no-cache` |
| 实时看日志 | `docker compose logs -f api` |
| 进容器里排查 | `docker exec -it poxiang-api sh` |

---

### 7. 部署到云服务器（进阶）

#### 8.1 单机部署（最简单）

以 Ubuntu 22.04 云主机为例：

```bash
# 1) 装 Docker
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER      # 重新登录后就不用 sudo 了

# 2) 拉代码并启动
git clone https://github.com/DONK380/PoXiang-AntiFraud.git
cd PoXiang-AntiFraud
docker compose up -d --build
```

在云厂商控制台的**安全组**里放行 `8080`（Vue + API 同源），然后用 `http://公网IP:8080` 访问。

> **安全提醒**：8000 的 API 没有任何鉴权，直接暴露公网等于把算力借给别人。生产环境建议只开 80/443，用 Nginx 反代 + HTTPS，API 仅内网可达；或加一层 API Key 校验。

#### 8.2 Kubernetes

前置条件：一个可用集群、`kubectl`、`metrics-server`（HPA 依赖它采集 CPU）、镜像已推送到你的 registry。

```bash
# 1) 注入密钥（不写进 YAML、不入库；不创建也能用演示模式）
kubectl create secret generic poxiang-secrets \
  --from-literal=OPENAI_API_KEY='sk-...' \
  --from-literal=ALERT_WEBHOOK_URL='https://open.feishu.cn/...'

# 2) 应用全部清单（Deployment + Service + HPA）
kubectl apply -f k8s/

# 3) 观察发布与弹性伸缩
kubectl rollout status deploy/poxiang-api
kubectl get hpa poxiang-api -w
```

| 项 | 配置 |
| :--- | :--- |
| 副本 | 常态 **2**，CPU 利用率 > **70%** 扩容，上限 **6** |
| 探针 | `startupProbe` / `readinessProbe` / `livenessProbe` 均打 `/health` |
| 资源 | requests `250m / 512Mi`，limits `2000m / 2Gi`（视频鉴伪是纯 CPU 密集型：1 核约 40s，2 核约 5s） |
| 镜像 | `ghcr.io/donk380/poxiang-antifraud:5.0.0`（CI 目前只做构建验证，推送步骤已在工作流中预留注释） |

> 即使没创建 Secret，Pod 也能正常启动（`optional: true`），自动降级为演示模式，不会 CrashLoopBackOff。
> 构建上下文由 `.dockerignore` 瘦身，`.env` / 测试视频 / 模型文件不会进入镜像层。
>
> **验证边界（如实说明）**：`k8s/` 三份清单的字段与 API 版本已通过 YAML 解析与人工核对，**尚未在真实 K8s 集群 apply 过**（HPA 需要 metrics-server，本项目未做集群联调）。本地实际运行的是 `docker compose`，即单机容器编排；K8s 部分定位为「可直接部署的生产清单」。

---

### 8. API 接口

接口清单与 curl 示例已上提为独立章节，见 [API 接口表](#-api-接口表)。

### 9. 常见问题（部署排错）

#### Q1：`Cannot connect to the Docker daemon`
Docker Desktop 没启动。它是手动启动的，**开机不会自动运行**——先打开它，等托盘鲸鱼图标变绿、界面显示 Engine running。

#### Q2：`Bind for 0.0.0.0:8080 failed: port is already allocated`
端口被占用。先查是谁：

```bash
netstat -ano | findstr :8080     # Windows
lsof -i :8080                    # macOS / Linux
```

要么停掉占用进程，要么改 `docker-compose.yml` 里的端口映射（例如 `"18080:7860"`），访问地址相应变成 `localhost:18080`。

#### Q3：第一次上传视频等了很久
MediaPipe 需要两个 `.task` 模型（约 11MB），首次请求下载到命名卷 `poxiang-models`，网络好时几秒，慢时可能超过 1 分钟。**之后不会重复下载**，`docker compose down` 再重建容器也保留。

#### Q4：页面空白或样式丢失
通常是浏览器缓存了旧版 `index.html`，而它引用的 assets 已被新构建替换。按 `Ctrl + F5` 强刷，或用无痕窗口打开；确认容器已加载最新镜像。

#### Q5：`docker compose build` 卡在 `load metadata for docker.io/library/python:3.11-slim`
Docker 拉不到 Docker Hub。国内网络可给 Docker Desktop 配代理，或在代理软件里把 `docker.io` / `docker.com` 设为直连；确认网络可用后先单独执行：

```bash
docker pull python:3.11-slim
```

拉取成功再 `build`，基础镜像就会走本地缓存。

#### Q6：没有 API Key 能跑吗
能。不填 Key 时自动进入演示模式：RAG 检索 + 模板化反制话术 + 模拟告警，全链路可走通，只是不会真调用大模型。

#### Q7：容器起来了，但 `docker compose ps` 一直 `starting`
首次启动时 api 要初始化 ChromaDB（约 0.4 秒灌 360 条向量）并加载 MediaPipe，通常 30 秒内转 healthy。超过 2 分钟仍是 `starting`，看 `docker compose logs api` 是否有 Python 异常。

---

## 📊 实测性能与准确率评测

### 1. 性能基线（本机 CPU：Windows 11 / Python 3.13 / 无 GPU）

| 环节 | 测试条件 | 实测 | 备注 |
| :--- | :--- | ---: | :--- |
| rPPG 频谱分析 | 12 s / 144 帧 / 768×432 | **1.26 s** | Haar 检测 + 三块 ROI 独立 FFT |
| 物理破防检测 | 12 s / 144 帧 @ 12 FPS | **86.2 s**（Windows）/ **≈2.7 s**（Linux 容器） | MediaPipe 1.3 CPU delegate 平台差异显著 |
| FastAPI 视频鉴伪 | 12 s 视频，HTTP 全链路 | **86.7 s**（Windows）/ **4.0 s**（Linux 容器） | 线上容器口径约 4 s |
| 知识库加载 | 370 条灌入 Chroma 内存 | **0.36 s** | 仅 `get_store()`；全模块导入另计 7.2 s |
| 冷启动常驻内存 | 核心模块 + 360 条知识库 | **312.7 MB**（解释器基线 25.3 MB，增量 287.4 MB） | `psutil` 读 RSS |
| 威胁情报校验 | 单次 MCP `tools/call` | **23 ms** | 真 MCP 内存传输 |
| 司法级 PDF 生成 | 六章节 / 2 页 | **31–46 ms** | reportlab + SHA-256，约 6.6 KB |
| FastAPI 蜜罐对话 | 单轮，RAG 模板兜底 | **0.2 s** | 意图识别 + 检索 + 情报提取 |
| 全量测试 | **10** 个用例（Streamlit 已移除） | **8.6 s** | `pytest tests -q` |

> 长视频策略：超过 15 秒自动截取前 15 秒；rPPG 保持原帧率，MediaPipe 按 12 FPS 抽帧。
> Windows 与 Linux 相差约 30 倍，原因是 MediaPipe Python wheel 在 Windows 上未走 XNNPACK 加速路径；线上容器（Ubuntu + python:3.11-slim）实测 4.0 s。

### 2. 准确率评测（本地自建验证集，可复现）

复现命令：

```bash
python scripts/run_benchmark.py            # 完整：内存 + 抽取 + 视频
python scripts/run_benchmark.py --skip-video  # 只跑内存与抽取（约 20 秒）
```

| 指标 | 数据集 | 样本量 | 实测结果 | 目标 |
| :--- | :--- | ---: | :--- | :--- |
| rPPG 心率 MAE | 无公开标注集，未宣称 MAE | — | 同视频 3 次重复：**72.75 / 72.75 / 72.75 BPM，极差 0.00** | ≤ 5 BPM |
| 物理破防拦截率 | 自建攻击样本（静态帧 / 高噪声 / 遮挡） | **3** | **66.7%**（2/3：静态帧、遮挡均报错拦截；高噪声风险 27.8 未达拦截线） | ≥ 85% |
| 真人误报率 | 两段真人样本（12 s / 36 s） | **2** | **0.0%**（0/2，风险 14.3 / 14.6） | ≤ 10% |
| 涉诈账号提取准确率 | 自建标注对话（46 正 / 20 负） | **66** | **100%**（70 TP / 0 FP） | ≥ 95% |
| 涉诈账号提取召回率 | 同上 | **66** | **97.2%**（70 TP / 2 FN：重复数字卡号、长数字串电话未提取） | ≥ 90% |
| 涉诈账号提取 F1 | 同上 | **66** | **0.986** | — |

> 说明：以上均为**本地自建验证集**实测，样本量小（视频 2 真 3 攻、对话 66 条），不代表公开基准；攻击样本由真实样本合成（重复首帧 / 加性噪声 σ=45 / 面部黑框遮挡），脚本见 `scripts/run_benchmark.py`。

---

## 🔒 安全与工程化设计

- **密钥零硬编码**：大模型 API Key 与告警 Webhook 通过前端配置弹窗（仅存本机 localStorage）、环境变量 / 魔搭机密配置或本地 `.env` 注入，源码与镜像中零敏感信息。
- **数据隐私隔离**：`.gitignore` 严格拦截本地测试视频（`*.mp4`）、生成的举证报告（`*.pdf`）及本地向量库缓存（`chroma_db/`）。
- **跨平台云端适配**：针对 Linux 云端容器环境，通过 `opencv-python-headless` 以及 `pysqlite3-binary` 运行时动态替换，解决无头环境与 ChromaDB SQLite 版本冲突问题。

---

## 🗺️ 迭代路线图 (Roadmap)

- [x] **v1.0**：完成初版暗黑风前端骨架、基础波形展示与 PDF 报告导出
- [x] **v2.0**：接入真实 OpenCV + SciPy rPPG 频谱分析与 MediaPipe 物理破防检测
- [x] **v3.0**：接入 ChromaDB RAG 知识库、LangGraph 蜜罐状态机与 FastMCP 外部工具链
- [x] **v4.0**：结构化反诈库（后扩充至 360 条）、RAG 自进化飞轮、CI 自动校验、开源文档与效果截图
- [x] **v5.0**：FastAPI 微服务层（Swagger）、Docker 多服务编排、K8s Deployment/Service/HPA（2–6 副本）、CI 镜像构建验证

---

## 🧭 已知局限与演进方向

**已知局限（如实说明，不粉饰）**

| 项 | 现状 | 影响 |
| :--- | :--- | :--- |
| 检索后端 | 进程内嵌入式 ChromaDB，重启回到 370 条 JSON 基线 | 多副本之间不共享新增条目，属于单机边界 |
| K8s | 清单通过 `kubeconform -strict` 静态校验，**未在真实集群 apply** | HPA 未经真实压测，属「生产清单就绪」而非「已验证」 |
| 并发 | uvicorn 单 worker + CPU 密集推理 | 2 核下单容器约 3–5 路并发鉴伪即打满 |
| 鉴权 | API 无鉴权 | 公网部署需自行加网关 / Basic Auth |
| 镜像体积 | 11MB 模型打进镜像 | 用 +11MB 换掉 80 秒冷启动，本地开发可接受 |

**演进方向**

| 方向 | 具体动作 |
| :--- | :--- |
| 检索层外置 | Chroma Server / pgvector，多副本共享向量库，支持条目持久化 |
| 真集群验证 | 托管 K8s 跑通 HPA + PDB + Ingress，补一轮压测数据 |
| 推理加速 | ONNX / LiteRT 导出，CPU 单帧耗时目标降 40% |
| 前端增强 | 批量检测队列、报告在线预览、多语言 |

## 📄 开源协议与免责声明

本项目基于 [MIT License](LICENSE) 开源，由 **DONK380** 独立开发维护。项目仅用于反诈技术研究、学习交流与安全防御演示，请勿用于任何非法用途。
