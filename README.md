<div align="center">

# 👁️ PoXiang（破相）—— 多模态 AIGC 反诈鉴伪与智能体反制系统

**基于 rPPG 生物活体信号提取、MediaPipe 物理破防、LangGraph + ChromaDB 蜜罐工作流与 FastMCP 外部工具链的端到端反诈工程方案**

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue?logo=python)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.35%2B-FF4B4B?logo=streamlit)](https://streamlit.io/)
[![LangGraph](https://img.shields.io/badge/Orchestration-LangGraph-1C3C3C)](https://langchain-ai.github.io/langgraph/)
[![FastMCP](https://img.shields.io/badge/Protocol-FastMCP-6E40C9)](https://github.com/jlowin/fastmcp)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[在线演示 Demo（部署后替换链接）](https://your-app-name.streamlit.app) · [架构设计](#-系统架构) · [快速开始](#-快速开始本地部署) · [核心功能](#-核心功能)

</div>

> **当前进度：v3.0** — rPPG、MediaPipe 物理破防、ChromaDB-RAG、LangGraph 蜜罐工作流与 FastMCP 工具链均已接入真实实现；无 Key 时自动降级为演示模式。

---

## 📖 项目背景与痛点

随着实时 AI 换脸（Deepfake）与拟声技术的普及，“熟人盗号 + 实时视频转账”类诈骗频发。现有方案存在三大工程痛点：

1. **高压缩视频下传统算法失效**：多数鉴伪方案依赖单一 CNN 静态像素分类，在微信/QQ 等社交软件的高强度视频压缩下，像素伪影被抹平，准确率断崖式下跌。
2. **被动检测缺乏反制闭环**：传统工具仅停留在“弹窗提示风险”阶段，无法有效收集骗子的收款账户、涉诈链接等关键证据。
3. **工具调用高度耦合**：多数 AI 应用将外部告警、报告生成硬编码在业务逻辑中，缺乏标准化的协议解耦与可观测性。

**PoXiang（破相）** 跳出单一像素鉴伪思路，构建了 **“生物活体检测 + 物理交互破防 + Agent 蜜罐周旋 + MCP 标准外部取证”** 的全链路自动化闭环。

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

## 🏗️ 系统架构

```mermaid
graph TD
    A[用户上传视频 / 实时交互] --> B[Streamlit 暗黑风前端界面]
    
    subgraph 视觉与信号处理层
        B --> C1[OpenCV + NumPy/SciPy<br/>rPPG 绿通道 FFT 心率提取]
        B --> C2[MediaPipe FaceMesh<br/>侧脸/遮挡物理穿帮检测]
    end
    
    subgraph 智能体编排层
        B --> D1[LangGraph 状态机工作流]
        D1 <--> D2[(ChromaDB<br/>反诈话术 RAG 知识库)]
        D1 --> D3[正则提取涉诈账号/链接]
    end
    
    subgraph 外部工具层 - FastMCP 协议解耦
        D3 -- MCP Client 动态调用 --> E[FastMCP Server]
        E --> F1[Webhook 外部手机告警<br/>飞书/钉钉/企微]
        E --> F2[外部威胁情报核验]
        E --> F3[司法级 PDF 取证归档<br/>SHA-256 哈希防篡改]
    end
```

---

## 🛠️ 技术栈与选型说明

| 模块分层 | 核心技术 / 依赖库 | 选型理由 |
| :--- | :--- | :--- |
| **前端交互与可视化** | `Streamlit`、`Plotly` | 纯 Python 快速构建响应式暗黑风风控大屏，原生支持交互式波形图与云端一键托管 |
| **生物信号与视觉** | `OpenCV (headless)`、`NumPy`、`SciPy`、`MediaPipe` | 轻量化 CPU 即可实时运行，无需昂贵 GPU；`headless` 版本完美适配 Linux 云端部署 |
| **RAG 与 Agent 编排** | `LangGraph`、`ChromaDB`、`OpenAI SDK` | 状态机精准控制蜜罐周旋流转，避免大模型失控；兼容 DeepSeek/硅基流动等主流接口 |
| **外部工具协议** | `FastMCP`、`Requests`、`ReportLab / FPDF2` | 基于标准 MCP 协议实现 AI 能力与外部通知/文件系统的彻底解耦，易于扩展 |

---

## 📂 项目目录结构

```text
PoXiang-AntiFraud/
├── app.py                      # Streamlit 主入口（4大功能标签页 + MCP 实时追踪面板）
├── requirements.txt            # Python 依赖清单（含 Linux 云端 SQLite 兼容补丁）
├── packages.txt                # Streamlit Cloud 系统级依赖（libgl1 等）
├── .gitignore                  # 隐私与大文件屏蔽规则（严格拦截 .env、视频、PDF）
├── README.md                   # 项目文档
└── modules/                    # 核心业务分层模块
    ├── vision/
    │   ├── rppg.py             # rPPG 绿色通道提取与 FFT 频谱分析
    │   └── mediapipe_check.py  # MediaPipe 人脸关键点与物理遮挡穿帮检测
    ├── agent/
    │   ├── rag_store.py        # ChromaDB 反诈话术向量库初始化与检索
    │   └── honeypot_graph.py   # LangGraph 反诈蜜罐状态机编排
    └── mcp/
        └── mcp_server.py       # 独立 FastMCP 服务端（告警、情报校验、PDF 取证）
```

---

## 🚀 快速开始（本地部署）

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
streamlit run app.py
```
启动后浏览器将自动打开 `http://localhost:8501`。

---

## 🔒 安全与工程化设计

- **密钥零硬编码**：所有大模型 API Key 与告警 Webhook 均通过运行时侧边栏输入、`st.secrets` 或本地 `.env` 注入，源码中零敏感信息。
- **数据隐私隔离**：`.gitignore` 严格拦截本地测试视频（`*.mp4`）、生成的举证报告（`*.pdf`）及本地向量库缓存（`chroma_db/`）。
- **跨平台云端适配**：针对 Linux 云端容器环境，通过 `opencv-python-headless`、`packages.txt` 以及 `pysqlite3-binary` 运行时动态替换，解决无头环境与 ChromaDB SQLite 版本冲突问题。

---

## 🗺️ 迭代路线图 (Roadmap)

- [x] **v1.0**：完成 Streamlit 暗黑风 MVP 骨架、基础波形展示与 PDF 报告导出
- [x] **v2.0**：接入真实 OpenCV + SciPy rPPG 频谱分析与 MediaPipe 物理破防检测
- [x] **v3.0**：接入 ChromaDB RAG 知识库、LangGraph 蜜罐状态机与 FastMCP 外部工具链
- [ ] **v4.0**：完善风控数据大屏、架构文档与公网部署上线

---

## 📄 开源协议与免责声明

本项目基于 [MIT License](LICENSE) 开源，由 **DONK380** 独立开发维护。项目仅用于反诈技术研究、学习交流与安全防御演示，请勿用于任何非法用途。
