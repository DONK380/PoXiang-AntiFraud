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

**[🚀 在线体验（国内直连）](https://www.modelscope.cn/studios/Ljr93311/PoXiang-AntiFraud)** · [背景](#-背景为什么眼见为实不再成立) · [界面预览](#-界面预览) · [一条命令启动](#-一条命令启动) · [系统架构](#-系统架构) · [API 接口表](#-api-接口表) · [Docker 部署](#-docker-部署从零到一)

</div>

> **视频里那张脸，可能是假的。** 破相不猜像素，而是隔着镜头测心跳（rPPG）、查穿模（MediaPipe），再用 AI 蜜罐反制取证、SHA-256 固化上链，最后给出一份能打印的举证报告。
>
> **v5.1 · Vue 3 + FastAPI 单容器融合架构** — 一个镜像同时托管 Vue 3 前端与 FastAPI 服务（同源、无跨域），11MB MediaPipe 模型预置进镜像，首次鉴伪 **约 4 秒**（v4 需等 85 秒下载）；K8s 三份清单通过 `kubeconform -strict` 静态校验；鉴伪、蜜罐、举证全链路写入数据库（SQLite 本地 / PostgreSQL + Supabase 均可）。

---

## 🧩 背景：为什么眼见为实不再成立

> 这一节解释所有技术选择的出发点。只想跑起来的话，可以直接跳到 [一条命令启动](#-一条命令启动)。

### 1. 一条已经被工业化的诈骗链路

过去冒充一个人，需要会修图、会配音、还得赌对方不认识本人。现在只要三样东西：一段公开视频、三秒干净录音、一个几百块的套餐。

| 环节 | 今天的最低成本 | 结果 |
| :--- | :--- | :--- |
| **素材** | 社交平台公开视频、语音留言、直播回放、播客 | 一张清晰正脸照或 30 秒视频即可换脸；**3 秒音频**即可克隆声音 [1] |
| **生成** | 暗网与 Telegram 上的「换脸套餐」几百元至数万元；实时换脸、实时变声已商品化，约 2 万美元可买多语种实时变声电话系统 [2] | 不需要任何技术背景 |
| **投递** | 伪造来电显示 + 微信/QQ 视频通话 | 受害者看到的是熟人号码、熟人的脸 |
| **变现** | 转账、虚拟货币、跑分平台 | 资金几分钟内出境 |

三个已被公开确认的样本，分别代表「企业」「个人」「老人」三类受害者：

- **2024 年 1 月，香港 Arup**：一名财务员工参加「多人视频会议」，画面里的 CFO 与同事全部是深伪，只有他自己是真人。他分 15 笔转出 2 亿港元（约 2,560 万美元），直到事后向英国同事核实才发现异常，资金未追回 [3]。
- **福州郭先生**：微信视频里看到「好友」的脸、听到本人的声音，对方称投标需要保证金，他 10 分钟内转出 430 万元 [4]。
- **湖北黄石丁婆婆**：座机里「孙子」哭着说打架要赔 4 万元，声音一模一样，她取出 2 万元现金交给上门取钱的人；当晚真孙子回家，才发现被骗 [5]。

### 2. 规模：不是个案，是一条持续上升的曲线

| 口径 | 数字 | 来源 |
| :--- | ---: | :--- |
| 全球诈骗总损失（2024） | 约 **4,420 亿美元** | GASA 全球诈骗报告，经媒体引述 [1] |
| 美国网络犯罪报告损失（2024） | **166 亿美元**，同比 **+33%**，IC3 史上最大涨幅 | FBI IC3 年报 [6] |
| 美国欺诈总损失（2024） | **125 亿美元**，同比 +25%；冒名类 29.5 亿 | FTC Consumer Sentinel [7] |
| 美国 AI 相关诈骗损失（2025） | **8.93 亿美元**，2.2 万宗投诉，FBI 首次单列该类 | FBI IC3 年报 [8] |
| 美国企业深伪欺诈损失（2025） | 约 **11 亿美元**，为 2024 年（3.6 亿）的三倍 | 行业统计，经媒体引述 [9] |
| 全球深伪欺诈已确认损失 | 超 **21.9 亿美元** | 同上 [9] |
| 语音深伪事件（2025） | 同比 **+680%**，仅美国超 10 万起 | 同上 [9] |
| 中国电诈（2025） | 侦破 **25.8 万起**；拦截电话 36 亿次、短信 33 亿条；紧急止付 **2,170.7 亿元**；见面劝阻 674.7 万人次 | 公安部新闻发布会 [10] |
| 中国 AI 换脸 / 拟声案件（2025 Q1） | 环比 **+45%**，老年受害者占 **38%** | 公安部数据，经媒体引述 [5] |

还有两个更刺人的数字：

- 普通成年人每天平均遇到约 **14 次**诈骗尝试；深伪与 AI 克隆语音内容在 2024 年前三季度增长 **4 倍以上**；**70%** 的受访者承认自己没把握分辨真实声音与克隆声音，识别信心比 2023 年下滑一半 [11]。
- 六国跨境调查中，**每 3 人就有 1 人**因 AI 仿声诈骗遭受财产损失，平均损失超过 **1.8 万美元** [1]。

换句话说：**这不是「技术会不会被滥用」的假设题，而是已经发生、且正在加速的存量损失。**

### 3. 四道防线，为什么都会漏

**第一道：人的感官。** 声音承载信任，视频承载证据。诈骗剧本专门攻击这一点——制造紧急（车祸、被抓、住院）、制造权威（公安、领导、客服）、制造时间压力，把受害者从「慢速核实」切换到「快速反应」[5][11]。这不是受害者不谨慎，是设计好的认知劫持；培训能降低概率，但不能作为唯一防线。

**第二道：像素级鉴伪模型。** 它在论文数据集上几乎满分，一到真实场景就崩：

| 现象 | 实测数字 | 来源 |
| :--- | :--- | :--- |
| 同分布表现 | 2020 年以来 in-domain AUC 长期停在 **98–99%**，已经饱和 | 综述统计 [20] |
| 跨库泛化 | Xception 从 FF++ c23 的 **0.9637** 掉到 Celeb-DF v2 的 **0.7365**、DFDC 的 **0.7077** | DeepfakeBench [20] |
| 压缩敏感 | 同一模型、同一批假视频，未压缩 **99.26%** → 强压缩 **81.00%** | FaceForensics++ 原文 [20] |
| 真实在野 | 现成开源视频检测器仅 **0.50–0.63** AUC（0.50 即随机）；最好的商用模型 **0.79**，没有一家达到 90% 准确率 | Deepfake-Eval-2024 [20] |
| 换代即失效 | GenConViT 在自测集 **0.96** → 真实在野 **0.63**；FTCN 从 **0.87** 掉到 **0.50** | 同上 [20] |

原因有三条，而且会叠加：**生成器换代**（GAN → diffusion，旧检测器没见过新伪影）、**平台重编码**（微信/QQ 一次压缩就抹平纹理）、**真实素材分布不同**（实验室是干净访谈，野外是手机翻拍、录屏、二次上传）。

所以像素模型学到的往往不是「假」，而是「**某个生成器的指纹**」。指纹会过期，检测器就要永远追着跑——这解释了为什么 CNN 类检测器跨库平均要掉 15–25 个百分点，而 Transformer / 频域 / 多模态融合也只能把差距压到 7–11 个百分点，压不到 0 [20]。

**第三道：标准化的活体检测。** ISO/IEC 30107-3 定义的 PAD（Presentation Attack Detection）认证（iBeta L1/L2/L3）解决的是「把照片、屏幕、面具怼在摄像头前」，但它不解决两件事：

- **注入攻击**：视频流被直接塞进识别程序，算法收到的是真人视频，活体再强也没用；
- **实时换脸**：摄像头前确实是活人，但输出画面已被替换成另一张脸。

而且认证门槛不低：L1 需 8 小时 / 每种攻击、APCER 0%、BPCER ≤15%；L2 需 2–4 天、要挡硅胶 / 乳胶 / 树脂面具、APCER ≤1%；L3 约 30 天、定制高仿真面具、单一攻击手段成功率不得超过 5% [12]。**这是给大厂和银行准备的跑道，中小团队既做不起、也自证不了。**

**第四道：法规标识。** 中国已经搭起三层治理：深度合成管理规定（2023-01-10 施行）→ 生成式 AI 服务管理暂行办法（2023-08-15 施行）→ 生成合成内容标识办法及配套强制性国标（2025-09-01 同步施行）[13][14]。标识要求「显式 + 隐式」双轨，方向完全正确。

但要看清它解决的是什么：**标识解决「可溯源」，不解决「已到手的一段视频是真是假」。** 恶意删除、篡改、隐匿标识是明确禁止却客观存在的行为；境外生成、私下传输、二次翻拍的内容也不带标识。对一线核验的人来说，他面对的永远是一段没有元数据的视频。

### 4. 一条被文献验证过的替代路线：不猜像素，测生理

原理并不复杂：血液随心跳周期性充盈，皮肤反射光随之发生极微小的变化。Verkruysse 等 2008 年证明，**普通摄像头在环境光下就能提取这种变化**（remote PPG）[15]。健康静息心率 42–210 BPM 正好对应 **0.7–3.5 Hz**，这就是 rPPG 的标准带通区间。

> 换脸可以搬来一张脸，但搬不来一套血液循环。

这条路在文献里既有支持、也有警告，值得逐条看清：

| 研究 | 结论 | 对本项目意味着什么 |
| :--- | :--- | :--- |
| Boccignone 等，2022《DeepFakes Have No Heart》 | 把脸分成 100 个 patch，用 POS 提取 BVP，再用零穿越率、Hjorth 参数、谱熵与 patch 间一致性判别，简单特征即可区分真假 [16] | **不能只看一条波**，要看多区域是否同步 |
| D'Amelio 等，ICIAP 2023（谨慎提示） | 未压缩视频里，心率信息的判别力有限；但在**压缩视频**里，心率相关频段贡献显著 [17] | 真实场景恰恰是压缩过的，这条路在「野外」反而更有价值 |
| Lin 等，EUSIPCO 2023 | rPPG 本身可被篡改：视觉完全不变，心率可以被改成任意值（rPPG deepfake）[18] | **单靠 rPPG 会被反制**，必须叠加行为与交互 |
| Yang 等，2026（rPPG + 面部行为双向共注意力） | 换脸 92.80% AUC、motion transfer 96.78%；迁移到 Celeb-DF-v2 仍保持 91.20% 准确率 / 86.08% AUC [19] | 「生理 + 行为」融合是目前较优解，单一模态都有天花板 |

结论很清楚：**没有单一信号能一劳永逸。** 所以本项目做的是三层叠加，而不是押注一个模型：

1. **生理层**：rPPG 绿通道 + 0.7–3.5 Hz 带通 + FFT，输出心率、SNR、信号质量；
2. **几何层**：MediaPipe FaceMesh 逐帧关键点，查侧脸、遮挡、关键点跳变；
3. **交互层**：主动挑战（捏鼻梁、遮脸、侧头 ≥45°、张嘴眨眼 + 强光扫脸），用「要求对方现场做动作」逼出穿模与掉帧。

前两层是**被动检测**，第三层是**主动破防**。第三层的价值在于：它不需要训练数据、不需要 GPU，今天就能被普通用户使用——这也正是银行柜台「眨眨眼、转转头」的原始逻辑。

### 5. 还有两个被忽略的环节：反制与举证

检测出「这是假的」之后呢？挂断、拉黑，骗子换个号继续。传统产品止步于此，于是我们补了两段：

**反制：把对话变成取证现场。** 这条路在学术上叫 scam baiting，已有成熟工作：HoneyGPT 用 LLM 解决蜜罐「灵活性 / 交互深度 / 欺骗性」三难，并做了三个月实地评估 [21]；AI-in-the-Loop 用指令微调模型实时扮演受害者，并用联邦学习 + 差分隐私保证不泄露真实用户数据 [22]；ScamChatBot 用 LLM 在社交平台上钓出收款账户与支付方式 [23]；Game of Phones 用博弈论给「拖延战术」建立纳什均衡基准，证明自适应策略比静态话术更接近最优 [24]。共同结论是：**LLM 能显著延长骗子停留时间，而停留时间就是情报量。**

**举证：让情报在事后站得住。** 套出的卡号、链接、对话，要能被采信。《关于办理刑事案件收集提取和审查判断电子数据若干问题的规定》（法发〔2016〕22 号）第五条把「计算电子数据完整性校验值」列为保护完整性的法定方法之一，第二十三条把「比对电子数据完整性校验值」列为审查完整性的验证方法 [25]。这就是本项目用 SHA-256 逐块链式固化的依据：`prev` 指向上一条的 `hash`，任何一条被改动，其后全部校验失败——**篡改不再是「说不清」，而是「算得出」。**

### 6. 所以，破相是什么 / 不是什么

| | 内容 |
| :--- | :--- |
| **是什么** | 一套可本地部署的「视频鉴伪 → 主动破防 → 蜜罐反制 → 哈希举证」闭环；一个把 rPPG、MediaPipe、LangGraph、FastMCP 串起来的工程参考实现 |
| **不是什么** | 不是司法鉴定机构，不出具鉴定意见；不是内容溯源系统，不检测 C2PA / SynthID 水印；不是「100% 识别 AI」的银弹 |
| **适用** | 视频通话核验、远程开户 / 面审辅助、企业付款前复核、反诈宣传与演练 |
| **不适用** | 强光 / 逆光、低分辨率、重度遮挡、短于 3 秒的片段——这些情况下结论只作人工复核参考 |

> 一句话：**检测会被绕过，标识会被删除。但「让人当场做一个动作」和「把证据算成哈希」这两件事，今天就能落地。**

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

## 🧠 四类工程取舍

上一节讲「为什么必须换一条路」，这里只讲**具体怎么选、代价是什么**：

| 工程痛点 | 为什么会发生 | 本项目的选择 | 代价 |
| :--- | :--- | :--- | :--- |
| **像素鉴伪在压缩下失效** | 平台重编码抹平生成伪影；换一个生成器就换一套指纹 | 不看纹理，改测**生理信号**：rPPG 取绿通道心跳 | 需要 ≥3 秒、正脸、光照稳定的画面 |
| **单一生理信号可被反制** | rPPG 本身能被篡改成任意心率（rPPG deepfake） | 生理 + 几何 + 交互**三层叠加**，并保留主动挑战作为兜底 | 链路更长，任一环节失败都要能降级 |
| **只检测不反制，拿不到证据** | 传统产品止于弹窗，骗子挂断就消失 | LangGraph 蜜罐**主动周旋**，MCP 同步固定证据 | 多轮对话耗时，依赖话术库覆盖度 |
| **模型与话术都会过期** | 新套路每周都在出现，静态知识库三个月就落后 | 联网采集 + 人工沉淀 + GitHub Actions **每周自动进化** | 需要审核机制，避免脏数据进库 |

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

## 📚 参考文献与数据来源

> 正文中的数据与结论均可追溯。标注为「经媒体引述」的条目，原始报告未公开全文或需付费，引用时请以原始机构口径为准。

**行业数据与案例**

1. 趋势科技（Trend Micro）AI 仿声诈骗研究报道：3 秒音频即可克隆声音；六国调查中每 3 人 1 人遭受财产损失，平均损失超 1.8 万美元；引述 GASA 全球诈骗报告 2024 年全球损失约 4,420 亿美元。<https://trend-tw.com/l8ztU>
2. Check Point《AI 安全报告 2025》：深伪已从离线渲染演进到实时换脸 + 实时语音克隆 + 全自动多轮对话；相关工具经暗网与 Telegram 低价出售；约 2 万美元可购多语种实时变声电话系统；2024 年全球 67.4% 钓鱼事件涉及 AI。<https://www.ccidnet.com/p1/cpfwyjs/20250812/1017689.html>
3. 香港 Arup 深伪视频会议案（2024 年 1 月，2024 年 5 月公开）：15 笔转账共 2 亿港元 / 约 2,560 万美元，未追回；攻击链为钓鱼邮件 + 深伪会议确认。<https://techsentinel.news/posts/deepfake-cybersecurity>
4. 福州郭先生 AI 换脸诈骗案（央视新闻报道，公安部通报）：10 分钟内被骗转账 430 万元，后经紧急止付追回 336 万元。<https://www.dzjb.cn/index/notice/info/id/1136>
5. 四川长安网《「霸总建国」表白，「亲生孙子」求救……AI 技术黑手伸向老年人》：湖北黄石丁婆婆 2 万元、宁波两起「孙子」求救警情；引述公安部数据「2025 年第一季度全国 AI 换脸、拟声诈骗案件环比激增 45%，老年群体受骗占比 38%」。<https://www.sichuanpeace.gov.cn/llqy/20260424/2996277.html>
6. FBI 互联网犯罪投诉中心（IC3）2024 年度报告（2025 年 4 月发布）：859,532 起投诉，损失 166 亿美元，同比 +33%；60 岁以上受害者损失 48 亿美元。经媒体引述：<https://safebrowz.com/zh/blog/voice-cloning-fake-arrest-scam-social-media-2026>
7. FTC Consumer Sentinel 2024 年度数据（2025 年 2 月发布）：美国人因欺诈损失 125 亿美元，同比 +25%；冒名顶替类 29.5 亿美元，「家人或朋友出事」为涨幅最大子类。同上引述来源。
8. 大公报《美国民众频上当 去年因 AI 诈骗损失近 70 亿》：FBI 2025 年度报告首次单列 AI 相关犯罪，2.2 万宗投诉、损失 8.93 亿美元；20 岁以下受害者投诉同比 +74%。<https://epaper.tkww.hk/a/202606/02/AP6a1de80ce4b04773b06f4bf4.html>
9. Tech Sentinel / Keepnet Labs 统计（2025）：美国企业深伪欺诈损失约 11 亿美元（2024 年 3.6 亿）；全球已确认损失超 21.9 亿美元；2025 Q1 记录 179 起深伪事件，已超 2024 全年 19%；语音深伪事件同比 +680%，美国超 10 万起；FBI 2025 年将 AI 辅助 BEC 单列约 3,000 万美元。 <https://techsentinel.news/posts/deepfake-cybersecurity>
10. 公安部新闻发布会（2026 年 1 月 8 日）：2025 年全国侦破电信网络诈骗案件 25.8 万起；拦截诈骗电话 36 亿次、短信 33 亿条；紧急止付涉诈资金 2,170.7 亿元；见面劝阻 674.7 万人次；抓获诈骗集团「金主」及骨干 542 名。<https://www.mps.gov.cn/n2254536/n2254544/n2254552/n10355727/n10355937/c10359124/content.html>
11. McAfee《State of the Scamiverse 2025》：普通成年人每天约遇 14 次诈骗尝试；2024 年 Q1–Q3 深伪与 AI 克隆语音内容增长 4 倍以上；70% 受访者无把握分辨真实与克隆声音，识别信心较 2023 年下滑一半以上。经媒体引述：<https://safebrowz.com/zh/blog/voice-cloning-fake-arrest-scam-social-media-2026>

**标准与法规**

12. ISO/IEC 30107-3 生物特征呈现攻击检测（PAD）与 iBeta 认证分级：L1（8 小时 / 每种攻击、单件成本 ≤30 美元、APCER 0%、BPCER ≤15%）、L2（2–4 天、≤300 美元、APCER ≤1%）、L3（约 30 天、定制高仿真面具、单一攻击手段成功率 ≤5%）。<https://axonlab.ai/ibeta-certification-requirements-overview/> 、<https://cdn.aws.yoti.com/wp-content/uploads/2026/01/Yoti-MyFace-Liveness-Paper-Jan-2026-public.pdf>
13. 《互联网信息服务深度合成管理规定》，2022 年 11 月发布，**2023 年 1 月 10 日施行**；第十六条（元数据隐式标识）、第十七条（人脸生成 / 替换 / 操控等需显著标识）。<https://www.cac.gov.cn/>
14. 《人工智能生成合成内容标识办法》（国信办通字〔2025〕2 号）及强制性国标《网络安全技术 人工智能生成合成内容标识方法》，**2025 年 9 月 1 日同步施行**；确立显式标识 + 隐式标识双轨，禁止恶意删除、篡改、伪造、隐匿标识。<https://www.gov.cn/zhengce/zhengceku/202503/content_7014286.htm>
15. Verkruysse W., Svaasand L.O., Nelson J.S. *Remote plethysmographic imaging using ambient light.* Optics Express, 2008, 16(26): 21434–21445.（rPPG 的奠基工作：环境光下用普通摄像头提取脉搏）

**学术文献（鉴伪技术路线）**

16. Boccignone G. et al. *DeepFakes Have No Heart: A Simple rPPG-Based Method to Reveal Fake Videos.* 2022.（100 patch POS + 零穿越率 / Hjorth / 谱熵 + patch 间一致性）<https://air.unimi.it/retrieve/14c60bf4-d725-476c-af3f-8cc4940303c4/Boccignone2022_Chapter_DeepFakesHaveNoHeartASimpleRPP.pdf>
17. D'Amelio A. et al. *On Using rPPG Signals for DeepFake Detection: A Cautionary Note.* ICIAP 2023, LNCS 14234: 235–246.（未压缩视频判别力有限，压缩视频中心率频段贡献显著）<https://iris.unimore.it/retrieve/handle/11380/1314966/589046/ICIAP2023_DeepFake_rPPG.pdf>
18. Lin Y., Li B., Maiorana E., Campisi P. *Detection of Photoplethysmography Manipulation in Video Forgery.* EUSIPCO 2023.（rPPG deepfake：视觉不变、心率可被篡改）<https://eurasip.org/Proceedings/Eusipco/Eusipco2023/pdfs/0000615.pdf>
19. Yang C., Ouzar Y., Boubchir L. *Beyond Ambiguous Visual Cues: Studying Physiological Disruptions and Cross-Modal Inconsistencies in Deepfake Videos.* arXiv 2026.（rPPG + 面部行为双向共注意力；换脸 92.80% AUC、motion transfer 96.78%、Celeb-DF-v2 迁移 91.20% / 86.08%）<https://arxiv.org/pdf/2609.12668>
20. 基准与综述：Rössler et al. *FaceForensics++*, ICCV 2019（压缩导致 99.26% → 81.00%）；Li et al. *Celeb-DF*, CVPR 2020；Yan et al. *DeepfakeBench*, NeurIPS 2023（Xception 0.9637 → 0.7365 → 0.7077）；Chandra et al. *Deepfake-Eval-2024*, 2025（开源视频检测器 0.50–0.63 AUC，商用最高 0.79）。汇总页：<https://face-benchmark.org/deepfake-detection/in-the-wild>

**学术文献（蜜罐反制）**

21. *HoneyGPT: Breaking the trilemma in honeypots with large language models.* Computer Networks, 2026.（LLM 解决蜜罐灵活性 / 交互深度 / 欺骗性三难，含三个月实地评估）<https://www.sciencedirect.com/science/article/abs/pii/S1389128626002355>
22. Hossain I. et al. *AI-in-the-Loop: Privacy Preserving Real-Time Scam Detection and Conversational Scam-baiting by Leveraging LLMs and Federated Learning.* PoPETs 2026(1).（实时扮演受害者 + 联邦学习 + 差分隐私；PII 泄露 ≤0.0085）<https://petsymposium.org/popets/2026/popets-2026-0006.pdf>
23. *ScamChatBot: An End-to-End Analysis of Fake Account Recovery on Social Media via Chatbots.* arXiv:2412.15072.（用 LLM 钓出收款账户与支付方式）<https://arxiv.org/pdf/2412.15072>
24. Basta N. et al. *Game of Phones: Harnessing Game Theory and LLMs in 'Bot Wars' to Counteract Phone Scams.* ECML PKDD 2026, LNCS 16949: 395–411.（博弈论框架，自适应策略比非自适应基线更接近纳什均衡）<https://arxiv.org/abs/2610.26781>

**司法取证依据**

25. 最高人民法院、最高人民检察院、公安部《关于办理刑事案件收集提取和审查判断电子数据若干问题的规定》（法发〔2016〕22 号，2016 年 10 月 1 日施行）：第五条将「计算电子数据完整性校验值」列为保护电子数据完整性的法定方法之一；第二十三条将「比对电子数据完整性校验值」列为审查电子数据完整性的验证方法；第二十二条要求审查电子数据是否具有数字签名、数字证书等特殊标识。<https://www.court.gov.cn/fabu/xiangqing/26431.html>

---

## 📄 开源协议与免责声明

本项目基于 [MIT License](LICENSE) 开源，由 **DONK380** 独立开发维护。项目仅用于反诈技术研究、学习交流与安全防御演示，请勿用于任何非法用途。
