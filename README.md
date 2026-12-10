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

**[🚀 在线体验（国内直连）](https://www.modelscope.cn/studios/Ljr93311/PoXiang-AntiFraud)** · [背景](#-背景) · [界面预览](#-界面预览) · [一条命令启动](#-一条命令启动) · [系统架构](#-系统架构) · [API 接口表](#-api-接口表) · [Docker 部署](#-docker-部署从零到一)

</div>

> 视频通话里那张脸，可能不是本人。破相隔着镜头测心跳（rPPG）、用 MediaPipe 查穿模，判断对面是不是活人；再把骗子拖进多轮对话套出账户，结论和对话一起算成 SHA-256 哈希，出一份能打印的材料。
>
> **v5.1 · Vue 3 + FastAPI 单容器融合架构** — 一个镜像同时托管 Vue 3 前端与 FastAPI 服务（同源、无跨域），11MB MediaPipe 模型预置进镜像，首次鉴伪 **约 4 秒**（v4 需等 85 秒下载）；K8s 三份清单通过 `kubeconform -strict` 静态校验；鉴伪、蜜罐、举证全链路写入数据库（SQLite 本地 / PostgreSQL + Supabase 均可）。

---

## 🧩 背景

2024 年 1 月，香港 Arup 的一名财务员工参加了一场视频会议。屏幕上是公司的 CFO 和几位同事，议题是一笔转账。他分 15 次汇出 2 亿港元，约 2,560 万美元。会后他和英国的一位高管提起这事，对方说没有这回事。整场会议里，除了他自己，其他人的脸和声音都是合成的，钱没追回来 [3]。

这个案子被引用得多，是因为它不需要木马，也不用入侵内网。有目标人物的公开视频，再买一个换脸服务，就够了。

### 成本

以前冒充一个人，得会修图、会配音，还得赌对方认不出本人。现在这几件事都被拆成商品在卖：

| 环节 | 现在需要什么 |
| :--- | :--- |
| 素材 | 社交平台上的公开视频、语音留言、直播回放。换脸一张正脸照就够，克隆声音 3 秒音频就够 [1] |
| 工具 | 暗网和 Telegram 上的套餐，几百到几万元，实时换脸和实时变声都已成品化。Check Point 记录过一套约 2 万美元的系统，能在跨语种通话里实时模仿任意声音 [2] |
| 投递 | 伪造来电显示，加微信或 QQ 视频通话。受害者看到的是熟人的号码和脸 |
| 变现 | 转账、虚拟货币、跑分平台，几分钟就能出境 |

再看两个日常一点的例子。

福州一位郭先生收到“好友”的微信视频。画面里是本人的脸，声音也对，对方说在外地投标要交保证金。他 10 分钟内转出 430 万元，事后打好友电话才发现没有这回事，最后追回 336 万 [4]。

湖北黄石的丁婆婆接的是座机。“孙子”在电话里哭，说跟同学打架要赔 4 万，声音一模一样。她取出 2 万元现金，交给上门取钱的人。晚上真孙子回家，她才知道被骗 [5]。

一个是有画面、有声音、有熟人关系链，一个只有声音。两种都成了。

### 规模

单个案子看着像偶发，放进统计里能看出趋势。

| 口径 | 数字 | 来源 |
| :--- | ---: | :--- |
| 全球诈骗总损失（2024） | 约 4,420 亿美元 | GASA 全球诈骗报告，媒体引述 [1] |
| 美国网络犯罪报告损失（2024） | 166 亿美元，同比 +33%，IC3 史上最大涨幅 | FBI IC3 年报 [6] |
| 美国欺诈总损失（2024） | 125 亿美元，同比 +25%；冒名类 29.5 亿 | FTC Consumer Sentinel [7] |
| 美国 AI 相关诈骗损失（2025） | 8.93 亿美元，2.2 万宗投诉，FBI 首次单列 | FBI IC3 年报 [8] |
| 美国企业深伪欺诈损失（2025） | 约 11 亿美元，是 2024 年（3.6 亿）的三倍 | 行业统计，媒体引述 [9] |
| 全球深伪欺诈已确认损失 | 超 21.9 亿美元 | 同上 [9] |
| 语音深伪事件（2025） | 同比 +680%，美国超过 10 万起 | 同上 [9] |
| 中国电诈（2025） | 侦破 25.8 万起，拦截电话 36 亿次、短信 33 亿条，紧急止付 2,170.7 亿元，见面劝阻 674.7 万人次 | 公安部发布会 [10] |
| 中国 AI 换脸、拟声案件（2025 Q1） | 环比 +45%，老年受害者占 38% | 公安部数据，媒体引述 [5] |

几个数字放在一起看更清楚。普通成年人每天平均遇到约 14 次诈骗尝试；2024 年前三季度，深伪和 AI 克隆语音的内容增长了 4 倍以上；70% 的受访者说自己没把握分辨真人声和克隆声，这个信心比 2023 年掉了一半 [11]。六国的一项调查里，每 3 人就有 1 人因为 AI 仿声吃过财产损失，平均超过 1.8 万美元 [1]。

“没把握”本身就是这类诈骗成立的前提。

### 现有办法卡在哪

人眼这一关最先失守。声音承载信任，视频承载证据，剧本就专门打这两点：制造紧急（车祸、被抓、住院）、制造权威（公安、领导、客服）、制造时间压力，让人从慢慢核实切到先照做。这不是受害者不谨慎，是流程被设计过 [5][11]。培训能降低概率，但当不了唯一防线。

像素模型在论文里几乎满分，到真实场景就崩。

| 现象 | 数字 | 来源 |
| :--- | :--- | :--- |
| 同分布表现 | 2020 年以来 in-domain AUC 一直停在 98–99%，已经饱和 | 综述统计 [20] |
| 跨库泛化 | Xception 从 FF++ c23 的 0.9637 掉到 Celeb-DF v2 的 0.7365、DFDC 的 0.7077 | DeepfakeBench [20] |
| 压缩敏感 | 同一模型、同一批假视频，未压缩 99.26%，强压缩 81.00% | FaceForensics++ 原文 [20] |
| 真实在野 | 现成开源视频检测器只有 0.50–0.63 AUC（0.50 等于随机），最好的商用模型 0.79，没有一家到 90% | Deepfake-Eval-2024 [20] |
| 换代即失效 | GenConViT 自测集 0.96，真实在野 0.63；FTCN 从 0.87 掉到 0.50 | 同上 [20] |

原因不复杂。生成器一代代换，旧检测器没见过 diffusion 的伪影；平台重编码一次，纹理就被抹平；实验室里的真实素材是干净访谈，野外是手机翻拍、录屏、二次上传。三件事叠在一起，像素模型学到的其实不是“假”，更像某个生成器留下的指纹。指纹会过期，检测器就得一直追。CNN 类检测器跨库平均要掉 15 到 25 个百分点，换成 Transformer、频域或多模态融合，也只能把差距压到 7 到 11 个百分点，压不到 0 [20]。

活体检测的标准也挡不住。ISO/IEC 30107-3 的 PAD 认证（iBeta L1/L2/L3）测的是把照片、屏幕、面具怼在摄像头前，它不覆盖两种情况：视频流被直接注入识别程序，算法收到的是真人视频；摄像头前确实是活人，但输出画面已经被换掉。认证门槛也不低，L1 是 8 小时、每种攻击 150 次、APCER 0%、BPCER 不超过 15%；L2 要 2 到 4 天、得挡硅胶和乳胶面具；L3 要 30 天左右、用定制的高仿真面具，单一攻击手段成功率不能超过 5% [12]。这是给银行和大厂准备的跑道，中小团队既做不起，也自证不了。

法规这层，中国铺得其实比较快。深度合成管理规定 2023 年 1 月 10 日施行，生成式 AI 暂行办法同年 8 月 15 日施行，生成合成内容标识办法和配套的强制性国标在 2025 年 9 月 1 日同步落地，要求显式标识加隐式标识 [13][14]。方向没问题，但它管的是生成和传播时要标出来，管不了你手上这段视频是不是真的。恶意删标识、境外生成、私下传输、二次翻拍，这几种都不会带标识。做核验的人拿到的，通常就是一段没有元数据的视频。

### 为什么改测心跳

心脏每跳一次，血管里的血量变一次，皮肤反射的光也跟着变一点点。Verkruysse 在 2008 年证明，普通摄像头在环境光下就能把这个变化提出来，也就是 remote PPG [15]。成年人静息心率大约 42 到 210 BPM，换算成频率是 0.7 到 3.5 Hz，正好是这个方法常用的带通区间。合成出来的脸没有真实血流，这一点不会因为生成器变好而改变。

不过这条路在文献里既有支持也有警告，得分开看。

| 文献 | 做了什么 | 结论 |
| :--- | :--- | :--- |
| Boccignone 等，2022 | 把脸分成 100 个 patch，用 POS 提 BVP，再用零穿越率、Hjorth 参数、谱熵和 patch 间一致性判别 | 假脸确实缺少稳定的脉搏，简单谱特征就能分 [16] |
| D'Amelio 等，ICIAP 2023 | 控制压缩程度和换脸质量，比较真假视频的 rPPG | 未压缩时心率信息判别力有限，压缩后心率频段反而贡献明显 [17] |
| Lin 等，EUSIPCO 2023 | 构造 rPPG deepfake，视觉不变、心率被改 | 单看 rPPG 会被反制，必须叠加别的信号 [18] |
| Yang 等，2026 | rPPG 与面部行为双向共注意力融合 | 换脸 92.80 AUC、motion transfer 96.78%，迁移到 Celeb-DF-v2 仍 91.20% 准确率 [19] |

这一组看下来，rPPG 有用，但不够用。ICIAP 那篇的提醒很关键：未压缩视频里心率判别力有限，压缩视频里反而有用，而真实场景几乎都是压缩过的，这条路在野外比在实验室更站得住。但 EUSIPCO 那篇又说明心率本身可以被伪造，所以不能只靠一条波。

落到实现上是三层叠着用。生理层用 rPPG 取绿通道，0.7–3.5 Hz 带通后做 FFT，给出心率、SNR 和信号质量；几何层用 MediaPipe FaceMesh 逐帧跟关键点，看侧脸、遮挡和跳变；交互层是主动挑战，让对方捏鼻梁、遮脸、侧头 45 度、张嘴眨眼再用强光扫一遍，穿模和掉帧在这种动作下很难藏住。

前两层靠模型，第三层不靠。这也是它今天就能被普通人用上的原因，银行柜台让人眨眨眼、转转头，逻辑是一样的。

### 判完之后

判出是假的，然后呢。挂断、拉黑，换个号继续。多数产品到这一步就结束了，所以这里补了两件事。

一件是把对话变成取证现场。学术上叫 scam baiting，已有不少工作：HoneyGPT 用 LLM 解决蜜罐在灵活性、交互深度和欺骗性之间的取舍，做了三个月的实地评估 [21]；AI-in-the-Loop 用指令微调的模型实时扮演受害者，配合联邦学习和差分隐私，不把真实用户的数据传出去 [22]；ScamChatBot 在社交平台上钓鱼，专门套收款账户和支付方式 [23]；Game of Phones 用博弈论给拖延这件事建了纳什均衡基准，会调整策略的 agent 比固定话术更接近最优 [24]。共同点是：对话拖得越久，套出来的信息越多。

另一件是让这些信息在事后站得住。套到的卡号、链接、聊天记录要能被采信。《关于办理刑事案件收集提取和审查判断电子数据若干问题的规定》（法发〔2016〕22 号）第五条把计算电子数据完整性校验值列为保护完整性的法定方法，第二十三条把比对校验值列为审查方法 [25]。项目里的 SHA-256 链照这个做：每条记录带一个指向上一条 hash 的 prev，中间改任何一条，后面全部对不上。

### 边界

| | 内容 |
| :--- | :--- |
| 是什么 | 一套可以本地部署的链路，从视频鉴伪到主动破防、蜜罐反制、哈希举证；也是把 rPPG、MediaPipe、LangGraph、FastMCP 接起来的工程参考 |
| 不是什么 | 不是司法鉴定机构，不出鉴定意见；不做内容溯源，不检测 C2PA 或 SynthID 水印；也不是能 100% 认出 AI 的东西 |
| 适用 | 视频通话核验、远程开户和面审辅助、企业付款前复核、反诈宣传与演练 |
| 不适用 | 强光或逆光、低分辨率、重度遮挡、短于 3 秒的片段。这些情况下结论只能当人工复核的参考 |

这张表之外的情况，判断该交给有资质的机构，不该由一个演示系统来下。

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

**⑥ 照片与截图鉴伪** — 左原图、右 ELA 叠加，红框标出误差异常区域；下方是 EXIF、频域指标与取证要点

![图片鉴伪](docs/images/06-image-forensics.png)

### 结论先说人话

每个检测结果页都是同一套四段结构，不用懂算法也能看懂：

| 段落 | 内容 |
| :--- | :--- |
| **① 定性横幅** | 红：`先别慌，对方高度疑似伪造身份，请立即按下面三步操作`；黄：`存在可疑特征，请通过原手机号二次核实`；绿：`暂未发现明显伪造痕迹，涉及大额资金仍建议电话确认`。第四档「画面条件不足」用沉稳灰蓝，显示「暂无法判断」而不是 0 分 |
| **② 为什么这么判** | 把底层指标翻成人话，例如「未检测到真实活体心跳：人脸画面缺乏正常的微弱血流变化」「画面出现换脸穿模：转头或遮挡时脸部轮廓异常闪烁」 |
| **③ 现在该怎么办** | 按风险给 2–3 条动作：立即挂断、用原号码回拨核实、保留聊天与收款账号、拨 96110 |
| **④ 技术与存证详情** | SHA-256 哈希链、rPPG 波形频谱、MediaPipe 事件、MCP 调用链，收在默认折叠的「展开专业技术与司法存证详情」里 |

**企业风控处置标签。** 第③段开头给一句可直接执行的处置建议，四区与 PDF 同口径：

| 风险档 | 处置建议 |
| :--- | :--- |
| 高 | `建议立即阻断交易 / 挂断通话，并冻结可疑收款方` |
| 中 | `建议挂起当前业务，转人工电话二次核验` |
| 低 | `低风险，可正常推进业务（涉及大额资金仍建议复核）` |

**合规留痕。** 每份报告顶部带四要素：报告编号 `PX-YYYYMMDD-XXXXXX`、检测时间、检测类型、存证状态。编号由后端 `api/report_id.py` 统一生成——检测报告用 uuid 取 6 位，**PDF 用 `stable_report_id()` 对 canonical payload 取 SHA-256 前 6 位，同一份内容在任何进程里都得到同一个编号**（早期版本用 `hash()`，带随机盐，换进程就换号）。证据链编号 `PX-YYYYMMDD-{自增id}` 同理由后端给出，前端不自造。

**存证状态显示的是真实状态，不是固定话术。** 检测动作本身只写各自的业务表（`video_detections` / `image_detections` / `honeypot_logs`），**不会自动进司法哈希链**；要让一次结果进入证据链，需要点结果页的「固化到司法举证」，由 `POST /api/v1/evidence/add` 计算 SHA-256 并上链。所以四要素里那一栏通常显示「未生成存证指纹」，固化后才变为已生成。

> 两件容易混淆的事：报告弹窗底部的哈希盒展示的是**证据链当前链头**（全站最新一块，标签写作「证据链当前链头（非本次检测结果）」），用来证明系统具备防篡改能力；而导出的 PDF 文件自身带 SHA-256 指纹，那是**这份 PDF 的要素指纹**。两者都不是"本次检测已存入证据链"的意思。

**统一格式的取证报告弹窗。** 视频、图片、蜜罐三类结果都能点「📄 查看完整报告」打开同一个 `ReportModal` 组件（不重复实现），里面是同一套四段结构 + 留痕行 + 复制 / 打印 / PDF 下载。图片鉴伪此前没有报告弹窗，现在通过兼容数据结构接入，没有新增重复组件。

**一键复制简明结论。** 四个结论区与报告弹窗都有「📋 一键复制简明结论」，复制内容含编号、时间、结论、人话原因与处置建议，可直接转发家人、拨 96110 咨询，或粘贴进飞书/钉钉/企微工单。剪贴板 API 不可用时（非 https 环境）自动回落 `textarea + execCommand`，不报错。

**画面条件不足时的兜底。** 商用风控不在样本质量差时强行下结论。当画面几乎无变化（疑似静态图/冻结帧）、活体信号太弱、人脸检出率低、时长过短或图片尺寸过小时，统一标 `data_sufficiency=insufficient` 并显示「当前画面条件不足 · 建议转人工二次核验」，说明白话原因，**不报红、不抛后端异常栈**。但样本不足不等于结论安全——若综合风险仍 ≥60，照常按高风险告警。

导出的司法 PDF 同样分两页：第 1 页只有结论、人话要点、风控处置、行动建议与涉诈账号摘要；哈希链与底层参数移到第 2 页「附页：技术参数与司法存证」。可通过 `GET /api/v1/report/pdf` 按报告编号直接下载。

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
- **知识会自动生长**：飞轮页一键联网采集最新视频诈骗案例；GitHub Actions 每 6 小时无人值守采集并回写仓库。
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
        D1 <--> D2[(ChromaDB<br/>158 条反诈话术 RAG)]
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
    D <--> E[(ChromaDB<br/>158 条自进化库)]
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
| `POST` | `/api/v1/detect/image` | 图片 / 截图鉴伪：ELA 热力图 + EXIF 审查 + 边缘频域伪影 |
| `GET` | `/api/v1/samples` | 视频对照样本库（2 正常 + 6 异常，含预期风险） |
| `GET` | `/api/v1/samples/images` | 图片对照样本库（正常照片 / PS 回单 / AI 人脸 / 假通缉令） |
| `GET` | `/api/v1/history/videos` | 鉴伪历史（含完整报告 payload，可回看） |
| `POST` | `/api/v1/honeypot/chat` | 诈骗话术 → 反制回复 + 涉诈情报（自动入库） |
| `GET` | `/api/v1/history/honeypot` | 蜜罐对话历史（意图 / 卡号 / MCP 调用） |
| `POST` | `/api/v1/kb/evolve` | 新套路实时沉淀进内存知识库 |
| `GET` | `/api/v1/kb/search` | 混合检索反诈话术（top_k 可调），低于阈值返回 `miss=true` + `reason` 而不是硬凑结果 |
| `GET` | `/api/v1/kb/recent` | 最近沉淀条目 |
| `GET` | `/api/v1/kb/cleaning-report` | 数据清洗统计 + 数据库连接状态 |
| `POST` | `/api/v1/kb/clean` | 重新执行清洗（`?force=true` 清空重建） |
| `POST` | `/api/v1/kb/web-harvest` | 联网采集最新视频诈骗案例（关键词 + 条数），去重入库并热更新 |
| `GET` | `/api/v1/evidence/list` | 司法哈希链（按块倒序，含链头哈希与后端编号） |
| `POST` | `/api/v1/evidence/add` | 服务端计算 SHA-256 并固化一条证据 |
| `GET` | `/api/v1/report/pdf` | 按 `kind`（video/image/honeypot）+ `request_id` 导出两页式司法 PDF，内容即页面预览所见的报告，文件名取报告编号 |

```bash
# 蜜罐对话
curl -X POST http://localhost:8080/api/v1/honeypot/chat \
  -H "Content-Type: application/json" \
  -d '{"utterance":"我是经侦支队的，把钱转到安全账户 6222 0202 0011 8899 356"}'

# 视频鉴伪
curl -X POST http://localhost:8080/api/v1/detect/video \
  -F "file=@data/samples/01_normal_natural.mp4"
```

---

## ✨ 核心功能

**隔空测心率。** OpenCV 锁人脸，取额头和双颊三块 ROI 的绿通道，带通滤波后做 FFT，算出心率与信噪比。页面上会把实测波形和参考波形画在一起，压缩过的视频噪点明显更多。

**主动破防。** 实时换脸在大角度侧脸、手挡脸的时候最容易露。系统给一句动作指令（摸鼻子、侧头 45 度），再用 FaceMesh 看关键点有没有丢、边缘有没有跳，把穿帮的时间点记下来。

**蜜罐反制。** ChromaDB 存反诈话术，LangGraph 编排状态机：识别意图、检索话术、让 AI 替身扮成好骗的人继续聊，最后用正则把卡号、收款码、链接抠出来。

**图片与截图鉴伪。** 上传照片、转账回单或通缉令，本地做 ELA 重压缩比对（分块差异定位局部篡改）、EXIF 软件痕迹审查、人脸边缘与频域检查，单张不到 1 秒；配置视觉大模型时再叠加图文涉诈识别，没配就走规则兜底。

**工具链。** 一个独立的 FastMCP 服务，对外开五个工具：威胁情报校验、话术库比对、风险画像评级、Webhook 告警（飞书、钉钉、企业微信）、带 SHA-256 指纹的 PDF 报告。前端的 MCP 面板能看到每次调用的参数、耗时和返回摘要。

---

## 🧠 几个关键取舍

具体做的时候，有几处是主动放弃了更省事的办法：

| 遇到的情况 | 省事的做法为什么不行 | 换成什么 | 代价 |
| :--- | :--- | :--- | :--- |
| 视频被平台压过一道 | 生成伪影被抹平，换一个生成器就换一套指纹 | 不看纹理，改测绿通道心跳 | 需要至少 3 秒、正脸、光照稳定 |
| 只测生理会被反制 | rPPG 本身能被改成任意心率 | 生理、几何、交互三层叠着用 | 链路变长，任一环失败都要能降级 |
| 检测完没有下文 | 弹窗提示之后，骗子挂断就消失 | 蜜罐主动周旋，MCP 同步固定证据 | 多轮对话耗时，依赖话术库覆盖度 |
| 话术三个月就旧了 | 新套路出现得比人工整理快 | 联网采集、人工审核、每周自动进化 | 要留审核环节，否则脏数据会进库 |

这些选择单看都不新鲜，接成一条链才有用：检测完能接着反制，反制完留下记录，记录能拿去举证。

---

## 🎬 三分钟演示路径

按这个顺序点一遍，主要能力就都过完了：

| # | 操作 | 你会看到 |
| :--- | :--- | :--- |
| 1 | 打开 <https://www.modelscope.cn/studios/Ljr93311/PoXiang-AntiFraud>（本地部署则用 `http://localhost:8080`） | 深色总览页：定位一句话、8 个技术栈徽章、实时知识库条数 |
| 2 | 点「活体物理鉴伪」→ 在内置样本库里点「AI 换脸 · 边缘闪烁」 | 风险分 / BPM / SNR + 物理事件表；再点「正常真人」对比分数差 |
| 3 | 进「AI 蜜罐」→ 点预设「冒充公检法」 | 多轮周旋、意图识别、右侧 MCP 调用链与提取到的卡号 |
| 4 | 进「司法举证」→ 固化一条 → 校验整条链 | SHA-256 哈希链、篡改检测、一键导出 JSON |
| 5 | 进「云原生观测台」→ 拖 QPS 滑块 | 真实 CPU / 内存 / 探针延迟 + 2→6 副本扩缩容动画 |
| 6 | 打开 `http://localhost:8080/docs` | Swagger，全部接口可直接 Try it out |
| 7 | 回「活体鉴伪」→ 切「🖼️ 照片与截图鉴伪」→ 点「PS 篡改转账截图」 | 风险 76、ELA 红框定位被粘贴的金额、EXIF 显示 Photoshop |



---

## 🔄 RAG 自进化闭环

| 环节 | 实现 |
| :--- | :--- |
| **离线语料** | `data/antifraud_kb.json`：**158 条 / 10 类** —— 40 条人工精编 + 80 条场景种子（`seed:scenario`）+ 38 条真实新闻案例（`web:bing` 32 / `web:chinanews` 4 / `web:12321` 2，逐条带原文 url），字段 `id` / `title` / `content` / `category` / `scam_script` / `risk_level` / `counter_strategy` / `keywords` / `source` |
| **在线检索** | 混合检索：ChromaDB 内存实例（字符 2/3-gram 哈希向量，不下载 embedding 模型、不产生 `chroma_db/`）负责语义召回，bigram **IDF 加权覆盖率**负责关键词召回，两路候选合并后按 `0.55×余弦 + 0.45×覆盖率 + 关键词加分` 重排 |
| **新套路沉淀** | 蜜罐页「沉淀上链」与观测台「知识飞轮」：一键从会话提炼 → 按场景与话术自动归入 10 个标准类目（不接受「未分类」这种兜底写法）→ 写入内存集合与 `antifraud_kb`（热更新，下一次检索即命中）→ 可导出 |
| **联网采集** | 飞轮页「🌐 一键联网采集」或 `POST /api/v1/kb/web-harvest`：`feedparser` 解析 **Bing 新闻 RSS / 中新网法治 / 12321 举报中心** 三源，`trafilatura` 提取正文；6 个关键词轮换组合抓取，先过案例相关性判定（案件词 vs 宣传词，12321 源单独豁免）再按 url + 内容 hash 去重入库；**抓不到就返回 0 条，不做任何模板补齐** |
| **定时进化** | 双通道：`.github/workflows/kb_auto_harvest.yml` 每 6 小时无人值守采集 → ETL 清洗 → `validate_kb.py` 校验 → 有新增则回写 `main` 并触发魔搭同步；服务进程内 `lifespan` 另有同频后台任务（`AUTO_HARVEST_INTERVAL_HOURS`，默认 6，设 0 关闭，pytest 环境自动禁用） |
| **持续演进** | `.github/workflows/ci_and_evolve.yml`：push 与每周一定时触发，自动校验 JSON 结构与去重并执行 `pytest` |

> 检索相关度阈值 **0.18**，实测 12 条样本：9 条反诈 query 过 8 条，3 条无关 query 全部被拦（「今天天气怎么样」返回空结果并提示未命中，而不是硬凑三条）。

> 数据飞轮：`线上会话 → 人工确认 → 沉淀入库 → 导出合并 → CI 校验 → 下次部署生效`。

---

## 🛠️ 技术栈与选型说明

| 模块分层 | 核心技术 / 依赖库 | 选型理由 |
| :--- | :--- | :--- |
| **前端交互与可视化** | `Vue 3`、`Vite`、`Vue Router` | 5 个路由页的深色科技风 SPA；直接以 SVG 绘制 rPPG 波形与频谱，零图表库依赖；构建产物由 FastAPI 同源托管 |
| **生物信号与视觉** | `OpenCV (headless)`、`NumPy`、`SciPy`、`MediaPipe` | 轻量化 CPU 即可实时运行，无需昂贵 GPU；`headless` 版本适配 Linux 云端部署 |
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
│   ├── models.py                 # 4 张表：鉴伪 / 蜜罐 / 举证 / 知识库
│   ├── report_id.py              # 报告编号：uuid 取 6 位 + canonical payload 哈希（跨进程幂等）
│   └── kb_hash.py                # 知识库 content_hash 单一口径（采集与 seed 共用）
├── frontend/                     # Vue 3 + Vite 前端（5 个路由页）
│   ├── src/views/                # 总览 / 活体鉴伪 / 蜜罐 / 举证 / 观测台
│   ├── src/components/           # 模型配置弹窗、取证报告弹窗
│   ├── src/composables/          # 全局配置与 localStorage 持久化
│   ├── package.json              # 依赖与构建脚本
│   └── dist/                     # 构建产物（gitignore，镜像内由 node 阶段生成）
├── Dockerfile                    # 两阶段：node 构建前端 → python 运行 + 模型预置
├── docker-compose.yml            # 单容器编排：api(8080→7860)，容器名 poxiang-api
├── .dockerignore                 # 构建上下文瘦身（排除密钥 / 缓存）
├── k8s/                          # 生产清单（已通过 kubeconform -strict）
│   ├── deployment.yaml           # 2 副本、资源配额、/health 探针、Secret 注入
│   ├── service.yaml              # ClusterIP + 可选 NodePort
│   └── hpa.yaml                  # HPA：2–6 副本，CPU 70% 触发扩容
├── assets/
│   └── demo/                     # 早期演示视频（保留兼容）
├── data/
│   ├── samples/                  # 视频对照样本：2 正常 + 6 异常（单个 0.2–2.1MB）
│   │   └── images/               # 图片对照样本：正常照片 / PS 回单 / AI 人脸 / 假通缉令
│   ├── antifraud_kb.json         # 158 条反诈语料源文件（80 场景种子 + 40 人工 + 38 真实新闻）
│   └── poxiang.db                # 运行时 SQLite（gitignore）
├── scripts/
│   ├── clean_and_seed_db.py      # 清洗 + 入库（去重 / 修分类 / 标准化风险）
│   ├── web_harvest_kb.py         # 联网采集 + 结构化 + 去重入库（API / CI 共用）
│   ├── run_benchmark.py          # 本地基准评测（内存 / 抽取 P-R / 视频基线）
│   ├── make_demo_samples.py      # 用 OpenCV 合成 8 个视频样本并写 manifest
│   ├── make_demo_images.py       # 用 Pillow 合成 4 张图片样本（含 ELA 热点）
│   ├── prefetch_models.py        # 构建期预下载 11MB MediaPipe 模型
│   ├── validate_kb.py            # CI 校验：字段 / 规模 / 去重 / scene 唯一
│   └── verify.py                 # 一键离线验收：校验 + 测试 + 幂等 + 构建，结果落盘 data/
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

跑起来之后你会得到三个入口，都在同一个容器、同一个端口上：

| 访问地址 | 内容 | 说明 |
| :--- | :--- | :--- |
| <http://localhost:8080> | Vue 全栈界面 | 总览 / 活体鉴伪 / 蜜罐 / 举证 / 观测台 |
| <http://localhost:8080/docs> | FastAPI Swagger | 全部接口可直接 Try it out |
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

1. **`--build`**：两阶段构建镜像 —— node 阶段编译 Vue 前端，python 阶段装图形库与 Python 依赖、预置 11MB MediaPipe 模型，最后把前端产物和代码一起拷进去
2. **建容器**：只起一个服务 `api`（容器名 `poxiang-api`），Vue 静态站点与 FastAPI 由同一个 uvicorn 提供，同源、无跨域
3. **等健康检查**：`/health` 探针通过前状态是 `starting`，通过后转 `healthy`，宿主机 `8080` 映射到容器内 `7860`

`-d` 表示后台运行。**不加 `-d` 会把日志一直刷在终端里**，看起来像卡住，其实是在正常运行——面试演示时建议加 `-d`。

成功时终端会打印：

```
✔ Container poxiang-api  Healthy
```

---

### 4. 确认部署成功（三步）

**第一步：看容器状态**

```bash
docker compose ps
```

```
NAME            STATUS                    PORTS
poxiang-api     Up 25 seconds (healthy)   0.0.0.0:8080->7860/tcp
```

状态要是 `Up ... (healthy)`：

- `starting` → 还在初始化，等 10 秒再看
- `restarting` 或 `unhealthy` → 起不来，进第二步看日志

**第二步：看接口**

```bash
curl http://localhost:8080/health
```

期望的关键字段：

```json
{"status":"ok","version":"5.1.0","kb":{"documents":158,"categories":10}}
```

**第三步：看界面**

浏览器打开 <http://localhost:8080>，能看到深色总览页与四张能力卡片，就是完整成功。

失败时第一时间看日志，而不是猜：

```bash
docker compose logs --tail 50 api
```

---

### 5. 演示路径

部署成功后就该看效果了，按顶部 [🎬 三分钟演示路径](#-三分钟演示路径) 走一遍即可——
七步覆盖视频鉴伪、蜜罐反制、知识沉淀、PDF 举证和 Swagger。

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

#### 7.1 单机部署（最简单）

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

> **安全提醒**：8080 上的 API 没有任何鉴权，直接暴露公网等于把算力借给别人。生产环境建议只开 80/443，用 Nginx 反代 + HTTPS，API 仅内网可达；或加一层 API Key 校验。

#### 7.2 Kubernetes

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
| 镜像 | `ghcr.io/donk380/poxiang-antifraud:5.1.0`（CI 目前只做构建验证，推送步骤已在工作流中预留注释） |

> 即使没创建 Secret，Pod 也能正常启动（`optional: true`），自动降级为演示模式，不会 CrashLoopBackOff。
> 构建上下文由 `.dockerignore` 瘦身：`.env`、本地检材视频、本地模型缓存、`frontend/node_modules` 都不会送进构建上下文；镜像内的 11MB MediaPipe 模型由构建期 `prefetch_models.py` 单独下载。仓库自带的演示样本 `data/samples/` 例外放行，因为演示路径要直接用到它们。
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
正常情况下不该等。11MB 的两个 MediaPipe `.task` 模型在**镜像构建阶段**已由 `scripts/prefetch_models.py` 预置到 `/app/models`，容器一启动就能用，首帧鉴伪约 4 秒。命名卷 `poxiang-models` 首次创建时从镜像继承这些文件，`docker compose down` 后重建也不重下。

只有一种情况会慢：构建时网络不通，预置步骤降级跳过，首次请求就退回现场下载（可能超过 1 分钟）。这时重新 `docker compose build` 一次，让模型进镜像即可。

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
首次启动时 api 要初始化 ChromaDB（约 0.3 秒灌 158 条向量）并加载 MediaPipe，通常 30 秒内转 healthy。超过 2 分钟仍是 `starting`，看 `docker compose logs api` 是否有 Python 异常。

---

## 📊 实测性能与准确率评测

### 1. 性能基线（本机 CPU：Windows 11 / Python 3.13 / 无 GPU）

| 环节 | 测试条件 | 实测 | 备注 |
| :--- | :--- | ---: | :--- |
| rPPG 频谱分析 | 12 s / 144 帧 / 768×432 | **1.26 s** | Haar 检测 + 三块 ROI 独立 FFT |
| 物理破防检测 | 12 s / 144 帧 @ 12 FPS | **86.2 s**（Windows）/ **≈2.7 s**（Linux 容器） | MediaPipe 1.3 CPU delegate 平台差异显著 |
| FastAPI 视频鉴伪 | 12 s 视频，HTTP 全链路 | **86.7 s**（Windows）/ **4.0 s**（Linux 容器） | 线上容器口径约 4 s |
| 知识库加载 | 158 条灌入 Chroma 内存 | **0.50 s** | 仅 `get_store()`；全模块导入另计 7.6 s |
| 冷启动常驻内存 | 核心模块 + 158 条知识库 | **313.4 MB**（解释器基线 25.2 MB，增量 288.2 MB） | `psutil` 读 RSS |
| 威胁情报校验 | 单次 MCP `tools/call` | **23 ms** | 真 MCP 内存传输 |
| 司法级 PDF 生成 | 六章节 / 2 页 | **31–46 ms** | reportlab + SHA-256，约 6.6 KB |
| FastAPI 蜜罐对话 | 单轮，RAG 模板兜底 | **0.2 s** | 意图识别 + 检索 + 情报提取 |
| 全量测试 | **48** 个用例 | **6.7 s** | `pytest tests -q` |

> 长视频策略：超过 15 秒自动截取前 15 秒；rPPG 保持原帧率，MediaPipe 按 12 FPS 抽帧。
> Windows 与 Linux 相差约 30 倍，原因是 MediaPipe Python wheel 在 Windows 上未走 XNNPACK 加速路径；线上容器（Ubuntu + python:3.11-slim）实测 4.0 s。

### 3. 一键离线验收（无代理可跑）

```bash
python scripts/verify.py
```

一条命令跑完全部离线必过项，**不需要联网、不需要代理**：

| 项 | 内容 |
| :--- | :--- |
| 知识库校验 | 字段完整性、条目下限、分类集合、id / scene 唯一性 |
| 回归测试 | `pytest tests -q` 全量用例 |
| 数据幂等 | `clean_and_seed_db` 二次运行须 `inserted=0` 且总数不变（该脚本退出码恒为 0，只能解析 JSON 判断） |
| 前端构建 | `npm run build`，构建缓存重定向到 `data/.npm-cache`，不写 C 盘 |
| 前端编号约定 | 静态检查 `EvidenceView.vue` 不得出现前端自造的 `EVID-` 编号 |

终端输出 PASS/FAIL 汇总表；机器可读报告落盘 `data/last_verify_report.json`，含每项的命令、退出码、耗时与日志摘录（限 20 行 / 4KB），便于第三方追溯。任何一项 FAIL 时其余各项仍会跑完，退出码为 1。

脚本内部会优先使用项目 `.venv` 的解释器起子进程，因此用系统 `python` 直接执行也能跑通。

### 2. 准确率评测（本地自建验证集，可复现）

复现命令：

```bash
python scripts/run_benchmark.py            # 完整：内存 + 抽取 + 视频
python scripts/run_benchmark.py --skip-video  # 只跑内存与抽取（约 20 秒）
```

| 指标 | 数据集 | 样本量 | 实测结果 | 目标 |
| :--- | :--- | ---: | :--- | :--- |
| rPPG 心率 MAE | 无公开标注集，未宣称 MAE | — | 同视频 3 次重复：**72.75 / 72.75 / 72.75 BPM，极差 0.00** | ≤ 5 BPM |
| 物理破防拦截率 | 自建攻击样本（静态帧 / 高噪声 / 遮挡） | **3** | **3/3**（高噪声判定 52.1 中风险；静态帧与遮挡取不到有效脉搏，按拒绝处理） | ≥ 85% |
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
- [x] **v5.0**：FastAPI 微服务层（Swagger）、Docker 单容器编排（Vue 3 与 FastAPI 同源托管）、K8s Deployment/Service/HPA（2–6 副本）、CI 镜像构建验证
- [x] **v5.1**：内置视频 / 图片双样本库、涉诈实体提取、场景随机、举证预填、三步式主动破防、照片与涉诈截图鉴伪（ELA + EXIF + 频域）、检索匹配度排序与分类强约束

---

## 🧭 已知局限与演进方向

**已知局限（如实说明，不粉饰）**

| 项 | 现状 | 影响 |
| :--- | :--- | :--- |
| 检索后端 | 进程内嵌入式 ChromaDB，重启回到 158 条 JSON 基线 | 多副本之间不共享新增条目，属于单机边界 |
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
