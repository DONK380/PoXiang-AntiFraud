"""破相 PoXiang · AIGC 反诈防御系统（v2.0，单文件 Streamlit 应用）。

三个模块：
  01 活体与物理破防鉴伪  —— rPPG 生物信号频谱对比 + 主动破防指令
  02 AI 蜜罐反制周旋      —— AI 替身接管通话，套取收款账号
  03 司法级举证报告      —— reportlab 生成带页码 / 哈希指纹的 PDF

全部数据为本地模拟数据，不联网、不需要任何 API Key。
"""

from __future__ import annotations

import sys

# 【云端部署防报错】Streamlit Cloud 等 Linux 容器的自带 SQLite 版本偏低，
# ChromaDB 1.x 需要 >= 3.35，这里在导入任何第三方库之前用 pysqlite3 顶替标准库实现。
if sys.platform.startswith("linux"):
    try:  # pragma: no cover - 仅在 Linux 触发
        import pysqlite3  # type: ignore

        sys.modules["sqlite3"] = pysqlite3
    except Exception:
        pass

import base64
import hashlib
import html
import io
import json
import importlib
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import plotly.graph_objects as go
import streamlit as st

from modules.agent import honeypot_graph, rag_store
from modules.mcp import bridge as mcp_bridge
from modules.vision import mediapipe_check as physical_module
from modules.vision import rppg as rppg_module

# 知识库模块 schema 版本（见 modules/agent/rag_store.py 的 KB_SCHEMA_VERSION）
KB_SCHEMA_REQUIRED = 2


def _ensure_fresh_modules() -> None:
    """自愈：进程内残留旧版模块时按磁盘源码重载。

    Streamlit 热重载只会重跑 app.py，不会重载被 import 的 modules.*。
    线上曾因此出现「当前 34 条 / 0 类」——那是 v3 内置话术（34 条、无 categories()）
    的实例仍在内存里。检测到 schema 版本落后就 reload，避免必须手动 Reboot 应用。
    """
    global rag_store, honeypot_graph

    if getattr(rag_store, "KB_SCHEMA_VERSION", 0) >= KB_SCHEMA_REQUIRED:
        return

    try:
        rag_store = importlib.reload(rag_store)
    except Exception:  # 重载失败时继续用旧模块，但页面不能崩
        return
    try:  # 工作流直接依赖 rag_store，一并刷新
        honeypot_graph = importlib.reload(honeypot_graph)
    except Exception:
        pass


_ensure_fresh_modules()

try:  # reportlab 属于可选重依赖，导入失败时页面仍需可用
    from reportlab.lib import colors as rl_colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import (
        CondPageBreak,
        HRFlowable,
        KeepTogether,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    REPORTLAB_AVAILABLE = True
except Exception:  # pragma: no cover - 仅依赖缺失时触发
    REPORTLAB_AVAILABLE = False

# ---------------------------------------------------------------------------
# 常量（模块级只放配置与常量）
# ---------------------------------------------------------------------------

CJK_FONT = "STSong-Light"
TZ8 = timezone(timedelta(hours=8))

CYAN = "#00E5FF"
MAGENTA = "#FF2E63"

# 活体鉴伪默认值（用户尚未上传视频 / 未分析时的兜底演示值）
DEMO_BPM = 72.0
DEMO_SNR_DB = 9.8
DEMO_RISK = 78.0

# 蜜罐情报常量
INTEL_CARD_NO = "6222 0202 0011 8899 356"
INTEL_CARD_HOLDER = "陈某某"
INTEL_BANK = "XX 银行 XX 支行"
RISK_SCORE = 96
HONEYPOT_DURATION = "03:42"
EVIDENCE_SHA = "9f2c7d1a4b8e0356c9f1a72d4e6b80c3d5f7a9e2b4c6d8f0a1b3c5d7e9f2a4b6"

# 8 条蜜罐脚本：骗子 4 条 / AI 替身 4 条
HONEYPOT_SCRIPT = [
    {
        "role": "scam",
        "time": "14:02:11",
        "text": "喂？是王女士本人吗？这里是市公安局经侦支队。我们查到你的身份证被人冒用，在异地开立了一个涉案账户，需要你配合做资金核查。",
    },
    {
        "role": "ai",
        "time": "14:02:26",
        "text": "啊……警察同志您好。我没有办过那张卡呀，身份证一直在我身边的。那我现在应该怎么办？我有点慌。",
    },
    {
        "role": "scam",
        "time": "14:02:52",
        "text": "不要紧张，配合我们核查就行。你现在把卡里的钱转到一个安全账户，核查完 24 小时内原路退回。你卡里大概有多少钱？",
    },
    {
        "role": "ai",
        "time": "14:03:10",
        "text": "好的好的。那我转过去需要用哪个账户呢？我这边信号不太好，您能把收款卡号报给我吗？我怕转错了更麻烦。",
    },
    {
        "role": "scam",
        "time": "14:03:33",
        "text": "记一下：卡号 6222 0202 0011 8899 356，户名陈某某，开户行 XX 银行 XX 支行。转完把回单截图发我，这事不要跟任何人说。",
    },
    {
        "role": "ai",
        "time": "14:03:58",
        "text": "6222 0202 0011 8899 356……我念一遍您听听对不对。对了，户名是耳东陈吗？我手机银行要填开户行的，您再说一遍全称好吗？",
    },
    {
        "role": "scam",
        "time": "14:04:20",
        "text": "对，耳东陈。XX 银行 XX 支行。快点，核查窗口只有 30 分钟，超时系统会冻结你名下所有账户。你打开屏幕共享，我远程指导你。",
    },
    {
        "role": "ai",
        "time": "14:04:41",
        "text": "明白了，我这就去手机银行操作。不过我这边有转账限额，可能得分两笔。您先别挂，我操作完马上把回单发给您。",
    },
]

# 蜜罐话术改由 modules/agent 的 ChromaDB 知识库 + LangGraph 工作流生成，此处不再内置关键词回复表。


# ---------------------------------------------------------------------------
# 样式
# ---------------------------------------------------------------------------


def inject_css() -> None:
    """注入暗黑科技风样式（深空底 + 网格 + 青/品红辉光 + 扫描光线）。"""
    st.markdown(
        """
<style>
:root{
  --px-cyan:#00E5FF;
  --px-magenta:#FF2E63;
  --px-text:#E6F1FF;
  --px-dim:#8FA6BF;
  --px-line:rgba(0,229,255,.18);
  --px-mono:ui-monospace,"SFMono-Regular","JetBrains Mono","Cascadia Mono",Consolas,"Courier New",monospace;
}
@keyframes px-scan{0%{background-position:-45% 0}100%{background-position:145% 0}}
@keyframes px-pulse{0%,100%{opacity:.35;transform:scale(.85)}50%{opacity:1;transform:scale(1.1)}}
@keyframes px-rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}

html,body{background-color:#05080F;}
.stApp{
  color:var(--px-text);
  background-color:#05080F;
  background-image:
    radial-gradient(1200px 620px at 12% -12%, rgba(0,229,255,.12), transparent 62%),
    radial-gradient(900px 520px at 96% -6%, rgba(255,46,99,.10), transparent 60%),
    linear-gradient(rgba(255,255,255,.026) 1px, transparent 1px),
    linear-gradient(90deg, rgba(255,255,255,.026) 1px, transparent 1px);
  background-size:auto,auto,44px 44px,44px 44px;
  background-attachment:fixed;
}
.stApp::before{
  content:"";position:fixed;top:0;left:0;width:100%;height:2px;pointer-events:none;z-index:99999;
  background-image:linear-gradient(90deg,rgba(0,229,255,0),rgba(0,229,255,.9),rgba(255,46,99,.85),rgba(0,229,255,0));
  background-size:42% 100%;background-repeat:no-repeat;animation:px-scan 5.5s linear infinite;
}
header[data-testid="stHeader"]{background:transparent;}
#MainMenu,footer{visibility:hidden;}
/* 隐藏顶部工具栏（Deploy / 菜单 / 运行状态），但**不能**用 display:none ——
   Streamlit 1.68 的「展开侧边栏」按钮 stExpandSidebarButton 是 stToolbar 的子节点，
   整体隐藏会让侧边栏折叠后再也打不开（API Key 输入框随之消失）。
   改用 visibility:hidden（保留布局占位），再把展开按钮单独显形。 */
[data-testid="stToolbar"],.stAppToolbar{visibility:hidden;}
[data-testid="stToolbar"] [data-testid="stExpandSidebarButton"],
[data-testid="stToolbar"] [data-testid="stExpandSidebarButton"] *,
.stAppToolbar [data-testid="stExpandSidebarButton"],
.stAppToolbar [data-testid="stExpandSidebarButton"] *{
  visibility:visible!important;opacity:1!important;
}
[data-testid="stToolbar"] [data-testid="stExpandSidebarButton"]{display:flex!important;}
[data-testid="stMainMenu"],[data-testid="stStatusWidget"],[data-testid="stDeployButton"]{display:none!important;}
/* 侧边栏内的「折叠」按钮默认仅 hover 显示，这里固定为常显，避免找不到入口 */
[data-testid="stSidebarCollapseButton"],
[data-testid="stSidebarCollapseButton"] *{visibility:visible!important;opacity:1!important;}
.block-container{padding-top:1.1rem;padding-bottom:3rem;max-width:1400px;}
.stApp p,.stApp li,.stApp span,.stApp div{color:inherit;}

/* ---- 通用卡片 ---- */
.px-card{
  border:1px solid var(--px-line);
  background:linear-gradient(160deg,#0B1420,#070C15);
  border-radius:14px;
  padding:16px 18px;
  box-shadow:0 0 0 1px rgba(0,229,255,.03) inset, 0 18px 40px rgba(0,0,0,.35);
  animation:px-rise .4s ease both;
}
.px-card-title{font-size:13px;letter-spacing:.14em;color:var(--px-dim);text-transform:uppercase;margin-bottom:10px;}
.px-num{font-family:var(--px-mono);font-variant-numeric:tabular-nums;}

/* ---- Hero ---- */
.px-hero{
  display:flex;justify-content:space-between;align-items:flex-end;gap:24px;flex-wrap:wrap;
  border:1px solid var(--px-line);border-radius:18px;padding:26px 28px;margin-bottom:18px;
  background:linear-gradient(140deg,rgba(11,20,32,.94),rgba(7,12,21,.86));
  box-shadow:0 24px 60px rgba(0,0,0,.45), 0 0 42px rgba(0,229,255,.06) inset;
  position:relative;overflow:hidden;
}
.px-hero::after{
  content:"";position:absolute;right:-90px;top:-90px;width:280px;height:280px;border-radius:50%;
  background:radial-gradient(circle,rgba(255,46,99,.20),transparent 65%);pointer-events:none;
}
.px-title{
  font-size:2.55rem;line-height:1.1;margin:0 0 6px;font-weight:800;letter-spacing:.02em;
  background:linear-gradient(92deg,#E6F1FF 0%,#7FEBFF 34%,#00E5FF 58%,#FF2E63 100%);
  -webkit-background-clip:text;background-clip:text;color:transparent;-webkit-text-fill-color:transparent;
  filter:drop-shadow(0 0 22px rgba(0,229,255,.25));
}
.px-sub{font-size:14px;color:var(--px-dim);letter-spacing:.08em;margin-bottom:14px;}
.px-pills{display:flex;gap:8px;flex-wrap:wrap;}
.px-pill{
  display:inline-flex;align-items:center;gap:6px;font-size:11.5px;letter-spacing:.06em;
  padding:5px 11px;border-radius:999px;color:#BFE9F5;
  border:1px solid rgba(0,229,255,.26);background:rgba(0,229,255,.07);
}
.px-pill.magenta{border-color:rgba(255,46,99,.34);background:rgba(255,46,99,.08);color:#FFC2D1;}
.px-dot{
  width:6px;height:6px;border-radius:50%;background:var(--px-cyan);display:inline-block;
  box-shadow:0 0 10px var(--px-cyan);animation:px-pulse 2s ease-in-out infinite;
}
.px-hero-code{font-family:var(--px-mono);font-size:11px;letter-spacing:.16em;color:#5F7A93;text-align:right;}
.px-hero-note{font-family:var(--px-mono);font-size:11px;color:#3E5468;text-align:right;margin-top:4px;}

/* ---- 模块代号 ---- */
.px-module{font-family:var(--px-mono);font-size:11px;letter-spacing:.22em;color:#4E6A80;margin:2px 0 12px;}
.px-module b{color:var(--px-cyan);font-weight:600;}

/* ---- Tabs ---- */
.stTabs [data-baseweb="tab-list"]{gap:6px;border-bottom:1px solid rgba(0,229,255,.14);background:transparent;}
.stTabs [data-baseweb="tab"]{
  background:transparent;color:#8FA6BF;font-weight:600;font-size:14px;letter-spacing:.02em;
  padding:10px 18px;border-radius:10px 10px 0 0;transition:color .2s ease,background .2s ease;
}
.stTabs [data-baseweb="tab"]:hover{color:#CFEFFF;background:rgba(0,229,255,.05);}
.stTabs [aria-selected="true"]{
  color:var(--px-cyan)!important;
  background:linear-gradient(180deg,rgba(0,229,255,.12),rgba(0,229,255,0));
  box-shadow:inset 0 -2px 0 var(--px-cyan),0 0 20px rgba(0,229,255,.22);
}
.stTabs [data-baseweb="tab-highlight"]{background-color:transparent;}
.stTabs [data-baseweb="tab-border"]{background:transparent;}
.stTabs [data-baseweb="tab-panel"]{padding-top:14px;}

/* ---- 按钮 ---- */
.stButton>button{
  border-radius:10px;font-weight:600;letter-spacing:.04em;
  border:1px solid rgba(0,229,255,.34);color:#DCF6FF;
  background:linear-gradient(135deg,rgba(0,229,255,.14),rgba(0,229,255,.03));
  transition:box-shadow .2s ease,border-color .2s ease,transform .2s ease;
}
.stButton>button:hover{border-color:var(--px-cyan);box-shadow:0 0 20px rgba(0,229,255,.35);transform:translateY(-1px);}
.stButton>button:focus:not(:active){border-color:var(--px-cyan);color:#EAFBFF;}
.stButton>button[kind="primary"],.stButton>button[data-testid="stBaseButton-primary"]{
  background:linear-gradient(135deg,#00E5FF,#0A84FF);color:#02121A;border:none;
  box-shadow:0 10px 26px rgba(0,229,255,.28);
}
.stDownloadButton>button{
  border-radius:10px;border:1px solid rgba(0,229,255,.4);color:#DCF6FF;font-weight:600;
  background:linear-gradient(135deg,rgba(0,229,255,.16),rgba(0,229,255,.04));
}
.stDownloadButton>button:hover{border-color:var(--px-cyan);box-shadow:0 0 20px rgba(0,229,255,.32);}

/* ---- 上传器 ---- */
[data-testid="stFileUploaderDropzone"]{
  background:rgba(11,20,32,.55);border:1px dashed rgba(0,229,255,.30);border-radius:14px;
  transition:border-color .2s ease,box-shadow .2s ease;
}
[data-testid="stFileUploaderDropzone"]:hover{border-color:var(--px-cyan);box-shadow:0 0 22px rgba(0,229,255,.16);}
[data-testid="stFileUploaderDropzone"] small{color:#7E94A8;}

/* ---- 虚线占位框 ---- */
.px-dropzone{
  border:1.5px dashed rgba(0,229,255,.30);border-radius:14px;padding:34px 20px;text-align:center;
  background:radial-gradient(circle at 50% 0%,rgba(0,229,255,.06),transparent 60%);
  color:#7E94A8;font-size:13.5px;line-height:1.7;
}
.px-dropzone .px-drop-icon{font-size:30px;display:block;margin-bottom:8px;opacity:.85;}
.px-dropzone b{color:#BFE9F5;font-weight:600;}
.px-demo-tag{display:block;margin-top:10px;font-size:11px;letter-spacing:.08em;color:#FFB3C6;}

/* ---- 指标卡 ---- */
.px-metric{
  border:1px solid var(--px-line);border-radius:12px;padding:14px 16px;
  background:linear-gradient(160deg,#0B1420,#070C15);height:100%;
}
.px-metric-label{font-size:11px;letter-spacing:.12em;color:#7E94A8;text-transform:uppercase;}
.px-metric-value{font-family:var(--px-mono);font-size:26px;font-weight:700;color:var(--px-cyan);line-height:1.3;
  text-shadow:0 0 18px rgba(0,229,255,.45);}
.px-metric-value.magenta{color:var(--px-magenta);text-shadow:0 0 18px rgba(255,46,99,.45);}
.px-metric-hint{font-size:11px;color:#5F7A93;margin-top:2px;}

/* ---- 结论条 ---- */
.px-verdict{
  margin-top:14px;border-radius:12px;padding:13px 16px;font-size:13.5px;line-height:1.6;
  border:1px solid rgba(255,46,99,.34);border-left:3px solid var(--px-magenta);
  background:linear-gradient(90deg,rgba(255,46,99,.12),rgba(255,46,99,.02));
  color:#FFD6DF;
}
.px-verdict b{color:#FFFFFF;letter-spacing:.02em;}
.px-verdict span{color:#FF9FB4;font-size:12.5px;display:block;margin-top:4px;}

/* ---- 破防指令卡 ---- */
.px-attack{
  position:relative;border:1px solid var(--px-line);border-radius:14px;padding:16px;height:100%;
  background:linear-gradient(160deg,#0B1420,#070C15);
  transition:transform .22s ease,border-color .22s ease,box-shadow .22s ease;
}
.px-attack:hover{transform:translateY(-4px);border-color:rgba(0,229,255,.55);box-shadow:0 14px 34px rgba(0,229,255,.14);}
.px-attack-top{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;}
.px-attack-no{font-family:var(--px-mono);font-size:12px;letter-spacing:.14em;color:var(--px-cyan);}
.px-tag-wait{
  font-size:10.5px;letter-spacing:.08em;color:#FFB3C6;border:1px solid rgba(255,46,99,.35);
  background:rgba(255,46,99,.08);border-radius:999px;padding:2px 8px;
}
.px-attack-title{font-size:16px;font-weight:700;color:#EAF7FF;margin-bottom:8px;}
.px-attack-cmd{font-size:12.5px;color:#A9C2D6;line-height:1.65;min-height:52px;}
.px-attack-point{font-size:11.5px;color:#FF7D97;line-height:1.55;margin-top:8px;border-top:1px dashed rgba(255,46,99,.22);padding-top:8px;}

/* ---- 流水线 ---- */
.px-pipe{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;}
.px-pipe-step{
  border:1px solid rgba(0,229,255,.14);border-radius:12px;padding:14px;
  background:rgba(11,20,32,.55);position:relative;
}
.px-pipe-step.active{border-color:rgba(255,46,99,.45);box-shadow:inset 0 0 0 1px rgba(255,46,99,.14),0 0 22px rgba(255,46,99,.10);}
.px-pipe-idx{font-family:var(--px-mono);font-size:10.5px;letter-spacing:.16em;color:#4E6A80;}
.px-pipe-name{font-size:13.5px;color:#DCE9F5;margin:6px 0 6px;font-weight:600;}
.px-pipe-state{font-size:11px;letter-spacing:.08em;color:#4ED6A8;}
.px-pipe-step.active .px-pipe-state{color:#FF7D97;}
.px-pipe-bar{height:3px;border-radius:2px;margin-top:10px;background:rgba(0,229,255,.55);box-shadow:0 0 12px rgba(0,229,255,.5);}
.px-pipe-step.active .px-pipe-bar{background:rgba(255,46,99,.65);box-shadow:0 0 12px rgba(255,46,99,.5);}

/* ---- 蜜罐说明条 ---- */
.px-banner{
  border:1px solid rgba(255,46,99,.28);border-left:3px solid var(--px-magenta);border-radius:12px;
  padding:13px 16px;font-size:13px;color:#C9DCEA;line-height:1.65;
  background:linear-gradient(90deg,rgba(255,46,99,.10),rgba(11,20,32,.35));
}
.px-banner b{font-family:var(--px-mono);letter-spacing:.14em;color:#FF9FB4;font-size:11.5px;display:block;margin-bottom:4px;}

/* ---- 聊天气泡 ---- */
.px-chat{
  border:1px solid var(--px-line);border-radius:14px;padding:14px 16px;min-height:420px;
  background:linear-gradient(180deg,rgba(11,20,32,.75),rgba(7,12,21,.6));
}
.px-msg{display:flex;gap:10px;margin:12px 0;animation:px-rise .35s ease both;}
.px-msg.right{flex-direction:row-reverse;}
.px-avatar{
  flex:0 0 34px;width:34px;height:34px;border-radius:10px;display:flex;align-items:center;justify-content:center;
  font-size:16px;background:#0B1420;
}
.px-avatar.scam{border:1px solid rgba(255,46,99,.55);box-shadow:0 0 14px rgba(255,46,99,.22);}
.px-avatar.ai{border:1px solid rgba(0,229,255,.55);box-shadow:0 0 14px rgba(0,229,255,.22);}
.px-bubble-wrap{max-width:78%;}
.px-msg.right .px-bubble-wrap{text-align:right;}
.px-name{font-size:11px;letter-spacing:.05em;color:#7E94A8;margin-bottom:4px;}
.px-msg.right .px-name{color:#6FC7DD;}
.px-bubble{
  display:inline-block;text-align:left;border-radius:12px;padding:10px 13px;font-size:13.5px;line-height:1.6;
  color:#DCE9F5;background:linear-gradient(160deg,#0B1420,#070C15);border:1px solid rgba(0,229,255,.16);
}
.px-msg.left .px-bubble{border-left:2px solid rgba(255,46,99,.65);}
.px-msg.right .px-bubble{border-right:2px solid rgba(0,229,255,.65);background:linear-gradient(160deg,rgba(0,229,255,.08),rgba(7,12,21,.9));}
.px-time{font-family:var(--px-mono);font-size:10.5px;color:#5B7186;margin-top:4px;}

/* ---- 情报面板 ---- */
.px-intel{border:1px solid rgba(255,46,99,.26);border-radius:14px;padding:16px;background:linear-gradient(160deg,#0F1119,#070C15);}
.px-intel-label{font-family:var(--px-mono);font-size:11px;letter-spacing:.18em;color:#7E94A8;margin-top:12px;}
.px-intel-label:first-child{margin-top:0;}
.px-intel-card{
  font-family:var(--px-mono);font-size:17px;letter-spacing:.06em;color:var(--px-cyan);
  text-shadow:0 0 16px rgba(0,229,255,.55);margin-top:3px;word-break:break-all;
}
.px-intel-value{font-size:13.5px;color:#DCE9F5;margin-top:3px;}
.px-chips{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;}
.px-chip{font-size:11px;color:#FFB3C6;border:1px solid rgba(255,46,99,.32);background:rgba(255,46,99,.08);border-radius:999px;padding:2px 9px;}
.px-risk{height:8px;border-radius:999px;background:rgba(255,255,255,.07);margin-top:8px;overflow:hidden;}
.px-risk-fill{height:100%;border-radius:999px;background:linear-gradient(90deg,#FF2E63,#FF7D97);box-shadow:0 0 14px rgba(255,46,99,.6);}
.px-badge{
  display:inline-block;margin-top:14px;font-size:11.5px;letter-spacing:.06em;color:#7BFFD0;
  border:1px solid rgba(78,214,168,.4);background:rgba(78,214,168,.08);border-radius:8px;padding:5px 10px;
}
.px-hash{font-family:var(--px-mono);font-size:10.5px;color:#5B7186;margin-top:6px;word-break:break-all;}
.px-mini{border:1px solid var(--px-line);border-radius:12px;padding:12px;background:rgba(11,20,32,.6);text-align:center;}
.px-mini-v{font-family:var(--px-mono);font-size:16px;color:var(--px-cyan);font-weight:700;}
.px-mini-k{font-size:10.5px;letter-spacing:.08em;color:#7E94A8;margin-top:3px;}

/* ---- 举证模块 ---- */
.px-ok{
  border:1px solid rgba(78,214,168,.35);border-left:3px solid #4ED6A8;border-radius:12px;
  padding:12px 16px;font-size:13px;color:#B8FFE4;background:rgba(78,214,168,.07);
}
.px-skeleton{
  border:1px dashed rgba(0,229,255,.22);border-radius:14px;padding:20px;
  background:rgba(11,20,32,.4);color:#5F7A93;font-size:12.5px;line-height:1.9;
}
.px-skeleton .sk-line{height:9px;border-radius:5px;background:linear-gradient(90deg,rgba(0,229,255,.14),rgba(0,229,255,.04));margin:9px 0;}
.px-evi-table{width:100%;border-collapse:collapse;font-size:12.5px;}
.px-evi-table th{
  text-align:left;font-weight:600;color:#7FE9FB;font-size:11px;letter-spacing:.10em;
  border-bottom:1px solid rgba(0,229,255,.22);padding:9px 10px;background:rgba(0,229,255,.05);
}
.px-evi-table td{border-bottom:1px solid rgba(255,255,255,.06);padding:9px 10px;color:#C9DCEA;}
.px-evi-table td.mono{font-family:var(--px-mono);color:#8FE7F5;}
.px-evi-table td.ok{color:#7BFFD0;}

/* ---- 输入框 ---- */
[data-testid="stChatInput"] textarea,[data-testid="stChatInputTextArea"]{
  background:rgba(11,20,32,.85)!important;color:#E6F1FF!important;border-radius:12px!important;
}
[data-testid="stChatInput"]{border:1px solid rgba(0,229,255,.26);border-radius:14px;background:rgba(11,20,32,.7);}
.stTextInput>div>div>input{background:rgba(11,20,32,.85);color:#E6F1FF;border:1px solid rgba(0,229,255,.24);border-radius:10px;}
.stTextInput label{color:#7E94A8;}

/* ---- MCP 终端追踪 ---- */
.px-term{
  position:relative;
  border:1px solid rgba(0,229,255,.22);border-radius:12px;background:#04070C;overflow:hidden;
  box-shadow:0 18px 40px rgba(0,0,0,.45),0 0 30px rgba(0,229,255,.05) inset;
}
.px-term::after{
  content:"";position:absolute;left:0;right:0;bottom:0;height:20px;pointer-events:none;
  background:linear-gradient(180deg,rgba(4,7,12,0),rgba(4,7,12,.96));
}
.px-term-bar{
  display:flex;align-items:center;gap:8px;padding:8px 12px;border-bottom:1px solid rgba(0,229,255,.16);
  background:linear-gradient(90deg,rgba(0,229,255,.10),rgba(7,12,21,.2));
  font-family:var(--px-mono);font-size:11px;letter-spacing:.12em;color:#7FE9FB;
}
.px-term-dots{display:flex;gap:5px;margin-right:6px;}
.px-term-dots i{width:8px;height:8px;border-radius:50%;display:block;background:#FF2E63;opacity:.85;}
.px-term-dots i:nth-child(2){background:#FFC857;}
.px-term-dots i:nth-child(3){background:#4ED6A8;}
.px-term-body{
  max-height:320px;overflow-y:auto;padding:10px 12px;
  font-family:var(--px-mono);font-size:11.5px;line-height:1.8;
}
.px-term-line{white-space:pre-wrap;word-break:break-all;color:#9FB6C9;}
.px-term-line .ts{color:#4E6A80;}
.px-term-line .lv{display:inline-block;min-width:76px;font-weight:700;}
.px-term-line.lv-discover .lv{color:#7FE9FB;}
.px-term-line.lv-call .lv{color:#FFC857;}
.px-term-line.lv-response .lv{color:#4ED6A8;}
.px-term-line.lv-graph .lv{color:#8FA6BF;}
.px-term-line.lv-warn .lv{color:#FF2E63;}
.px-term-empty{color:#4E6A80;font-style:italic;}

/* ---- 侧边栏仓库链接 ---- */
.px-repo{
  display:inline-block;font-family:var(--px-mono);font-size:11.5px;color:#8FE7F5;text-decoration:none;
  border:1px solid rgba(0,229,255,.28);border-radius:8px;padding:6px 10px;background:rgba(0,229,255,.06);
  transition:border-color .2s ease,box-shadow .2s ease,color .2s ease;
}
.px-repo:hover{border-color:var(--px-cyan);box-shadow:0 0 16px rgba(0,229,255,.25);color:#EAFBFF;}

/* ---- 响应式 ---- */
@media (max-width:1100px){
  .px-title{font-size:2rem;}
  .px-pipe{grid-template-columns:repeat(2,1fr);}
}
</style>
""",
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# 数据与工具
# ---------------------------------------------------------------------------


def demo_liveness_result() -> dict:
    """构造内置演示结果（不依赖任何视频文件，方便体验者一键演示）。"""
    rppg = rppg_module.demo_result(bpm=DEMO_BPM)
    physical = physical_module.demo_result()
    return {
        "rppg": rppg,
        "physical": physical,
        "physical_error": "",
        "source": "demo",
        "file_name": "内置演示样本 · demo_face_attack.mp4",
        "file_size": 0,
        "analyzed_at": datetime.now(TZ8).strftime("%H:%M:%S"),
    }


def combined_risk(rppg, physical) -> tuple:
    """综合风险评分 = 物理破防 70% + 信号质量缺口 30%。"""
    signal_gap = 100.0 * (1.0 - float(rppg.quality))
    physical_risk = float(physical.risk_score) if physical is not None else 50.0
    risk = float(np.clip(0.7 * physical_risk + 0.3 * signal_gap, 0.0, 100.0))
    if risk >= 60:
        verdict = "高风险 · 高度疑似合成或物理攻击"
    elif risk >= 30:
        verdict = "中风险 · 存在可疑特征，建议人工复核"
    else:
        verdict = "低风险 · 未发现明显破防特征"
    return risk, verdict


def build_rppg_figure(result) -> go.Figure:
    """实测 rPPG 波形 vs 按心率重构的基准波形。"""
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=result.times,
            y=result.waveform,
            name="实测 rPPG（G 通道）",
            mode="lines",
            line=dict(color=CYAN, width=2.0),
            fill="tozeroy",
            fillcolor="rgba(0,229,255,0.09)",
            hovertemplate="%{x:.2f}s · %{y:.3f}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=result.times,
            y=result.reference,
            name="基准脉搏波（{:.0f} BPM 重构）".format(result.bpm),
            mode="lines",
            line=dict(color=MAGENTA, width=1.6, dash="dash"),
            hovertemplate="%{x:.2f}s · %{y:.3f}<extra></extra>",
        )
    )

    stacked = np.concatenate([np.asarray(result.waveform), np.asarray(result.reference)])
    bound = max(0.35, float(np.max(np.abs(stacked))) * 1.18)

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=10, r=10, t=30, b=10),
        height=340,
        legend=dict(orientation="h", y=1.14, x=0, bgcolor="rgba(0,0,0,0)", font=dict(size=11)),
        font=dict(color="#A9C2D6", size=11),
        hovermode="x unified",
    )
    fig.update_xaxes(
        title=dict(text="时间 (s)", font=dict(size=11)),
        gridcolor="rgba(255,255,255,0.06)",
        zeroline=False,
        linecolor="rgba(255,255,255,0.10)",
    )
    fig.update_yaxes(
        title=dict(text="归一化幅值", font=dict(size=11)),
        gridcolor="rgba(255,255,255,0.06)",
        zeroline=False,
        linecolor="rgba(255,255,255,0.10)",
        range=[-bound, bound],
    )
    return fig


def sha256_of(obj) -> str:
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def build_evidence_payload(liveness: dict = None) -> dict:
    """构造一次举证所需的全部要素（供 PDF 与页面展示共用）。

    ``liveness`` 为标签页 1 的最近一次分析结果；为空时退回内置演示值，并在报告中注明数据来源。
    """
    now = datetime.now(TZ8)
    report_id = "PX-{}-{:04X}".format(now.strftime("%Y%m%d"), random.randint(0, 0xFFFF))
    generated_at = now.strftime("%Y-%m-%d %H:%M:%S") + " UTC+8"

    rppg = (liveness or {}).get("rppg")
    physical = (liveness or {}).get("physical")
    source = (liveness or {}).get("source", "demo")

    if rppg is not None:
        bpm = float(rppg.bpm)
        snr = float(rppg.snr_db)
        quality = float(rppg.quality)
        risk, verdict = combined_risk(rppg, physical)
    else:
        bpm, snr, quality = DEMO_BPM, DEMO_SNR_DB, 0.90
        risk, verdict = DEMO_RISK, "高风险 · 高度疑似合成或物理攻击"

    event_count = len(physical.events) if physical is not None else 0
    physical_verdict = physical.verdict if physical is not None else "未执行物理破防检测"
    data_source = "内置演示数据" if (rppg is None or source == "demo") else "用户上传视频"
    metrics = physical.metrics if physical is not None else {}
    file_name = (liveness or {}).get("file_name") or "内置演示样本"
    duration = float(rppg.duration) if rppg is not None else 12.0

    evidence = [
        {
            "id": "BX-01",
            "type": "生物信号活体鉴伪",
            "summary": "心率 {:.0f} BPM / 信噪比 {:.1f} dB / 综合风险 {:.0f}/100".format(bpm, snr, risk),
        },
        {
            "id": "BX-02",
            "type": "AI 蜜罐交互记录",
            "summary": "通话接管 {}，录音转写 {} 条，套取收款账号 1 个".format(HONEYPOT_DURATION, len(HONEYPOT_SCRIPT)),
        },
        {
            "id": "BX-03",
            "type": "收款账号情报",
            "summary": "卡号 {} / 户名 {} / 风险评分 {}/100".format(INTEL_CARD_NO, INTEL_CARD_HOLDER, RISK_SCORE),
        },
        {
            "id": "BX-04",
            "type": "报告元数据与哈希指纹",
            "summary": "报告要素 JSON 规范化序列化后计算 SHA-256，作为完整性锚点",
        },
    ]
    for item in evidence:
        item["sha256"] = sha256_of(
            {"id": item["id"], "type": item["type"], "summary": item["summary"], "report_id": report_id}
        )

    payload = {
        "report_id": report_id,
        "generated_at": generated_at,
        "engine": "PoXiang v2.0",
        "data_source": data_source,
        "file_name": file_name,
        "duration": round(duration, 1),
        "bpm": round(bpm, 1),
        "snr_db": round(snr, 2),
        "signal_quality": round(quality, 3),
        "risk_score": round(risk, 1),
        "verdict": verdict,
        "physical_verdict": physical_verdict,
        "event_count": event_count,
        "max_yaw": metrics.get("max_yaw", 0.0),
        "occlusion_seconds": metrics.get("occlusion_seconds", 0.0),
        "jitter_events": metrics.get("jitter_events", 0),
        "evidence": evidence,
    }
    payload["sha256"] = sha256_of(payload)
    return payload


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


class _NumberedCanvas(rl_canvas.Canvas if REPORTLAB_AVAILABLE else object):
    """两遍渲染，实现「第 X 页 · 共 Y 页」页脚。"""

    def __init__(self, *args, **kwargs):
        rl_canvas.Canvas.__init__(self, *args, **kwargs)
        self._saved_page_states = []

    def showPage(self):  # noqa: N802 - reportlab 接口命名
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_footer(total)
            rl_canvas.Canvas.showPage(self)
        rl_canvas.Canvas.save(self)

    def _draw_footer(self, total: int):
        self.saveState()
        self.setStrokeColor(rl_colors.HexColor("#C9D6E3"))
        self.setLineWidth(0.5)
        self.line(42, 44, A4[0] - 42, 44)
        self.setFont(CJK_FONT, 8)
        self.setFillColor(rl_colors.HexColor("#6B7C8F"))
        self.drawString(42, 32, "PoXiang · 破相 AIGC 反诈防御系统")
        self.drawRightString(A4[0] - 42, 32, "第 {} 页 · 共 {} 页".format(self._pageNumber, total))
        self.restoreState()


def _pdf_styles() -> dict:
    base = ParagraphStyle(
        "px-base",
        fontName=CJK_FONT,
        fontSize=9.5,
        leading=15.5,
        textColor=rl_colors.HexColor("#1B2430"),
        wordWrap="CJK",
    )
    return {
        "base": base,
        "title": ParagraphStyle(
            "px-title", parent=base, fontSize=20, leading=27, textColor=rl_colors.HexColor("#0B1420")
        ),
        "conf": ParagraphStyle(
            "px-conf",
            parent=base,
            fontSize=8,
            leading=11,
            alignment=TA_RIGHT,
            textColor=rl_colors.HexColor("#8894A3"),
        ),
        "meta": ParagraphStyle("px-meta", parent=base, fontSize=8.6, leading=14, textColor=rl_colors.HexColor("#55677A")),
        "h2": ParagraphStyle(
            "px-h2",
            parent=base,
            fontSize=11.5,
            leading=18,
            textColor=rl_colors.HexColor("#00707F"),
            spaceBefore=12,
            spaceAfter=6,
        ),
        "cell": ParagraphStyle("px-cell", parent=base, fontSize=8.6, leading=13.5),
        "cell_head": ParagraphStyle(
            "px-cell-head",
            parent=base,
            fontSize=8.6,
            leading=13.5,
            textColor=rl_colors.HexColor("#EAF7FF"),
        ),
        "sign": ParagraphStyle("px-sign", parent=base, fontSize=9.2, leading=22, textColor=rl_colors.HexColor("#1B2430")),
    }


def _pdf_table(rows, widths, styles, header=True):
    table = Table(rows, colWidths=widths, hAlign="LEFT")
    style = [
        ("FONTNAME", (0, 0), (-1, -1), CJK_FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 8.6),
        ("TEXTCOLOR", (0, 0), (-1, -1), rl_colors.HexColor("#1B2430")),
        ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#C9D6E3")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]
    if header:
        style += [
            ("BACKGROUND", (0, 0), (-1, 0), rl_colors.HexColor("#0B1420")),
            ("TEXTCOLOR", (0, 0), (-1, 0), rl_colors.HexColor("#7FE9FB")),
        ]
    table.setStyle(TableStyle(style))
    return table


def _cell(text: str, styles, head: bool = False) -> Paragraph:
    return Paragraph(str(text), styles["cell_head"] if head else styles["cell"])


def build_pdf(meta: dict) -> bytes:
    """用 reportlab 生成 A4 举证报告，返回 PDF 字节流。"""
    if not REPORTLAB_AVAILABLE:
        raise RuntimeError("reportlab 不可用，无法生成 PDF 举证报告")

    pdfmetrics.registerFont(UnicodeCIDFont(CJK_FONT))

    styles = _pdf_styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=42,
        rightMargin=42,
        topMargin=52,
        bottomMargin=58,
        title="破相 PoXiang 司法级电子证据举证报告",
        author="破相 PoXiang",
        subject="AIGC 换脸诈骗电子数据取证",
    )
    page_w = A4[0] - 84  # 511pt

    story = []
    # ---- 页眉 ----
    story.append(Paragraph("POXIANG · CONFIDENTIAL", styles["conf"]))
    story.append(Spacer(1, 6))
    story.append(Paragraph("司法级电子证据举证报告", styles["title"]))
    story.append(Spacer(1, 6))
    story.append(
        Paragraph(
            "报告编号：{}　　生成时间：{}　　分析引擎：{}".format(
                meta["report_id"], meta["generated_at"], meta["engine"]
            ),
            styles["meta"],
        )
    )
    story.append(
        HRFlowable(
            width="100%",
            thickness=1.2,
            color=rl_colors.HexColor("#00A9C0"),
            spaceBefore=6,
            spaceAfter=4,
            dash=None,
        )
    )

    # ---- 一、案件摘要 ----
    summary_rows = [
        [_cell("项目", styles, True), _cell("内容", styles, True)],
        [_cell("检材", styles), _cell("{}（{:.1f} 秒）".format(meta.get("file_name", "内置演示样本"), meta.get("duration", 0.0)), styles)],
        [_cell("数据来源", styles), _cell(meta.get("data_source", "内置演示数据"), styles)],
        [_cell("分析引擎", styles), _cell("{} · rPPG 频域分析 + MediaPipe FaceMesh 物理破防".format(meta.get("engine", "PoXiang v2.0")), styles)],
        [_cell("取证时间", styles), _cell(meta["generated_at"], styles)],
    ]
    # 章节标题与表格绑定为不可拆分单元，杜绝「标题留在页尾、表格跑到下一页」的孤行分页
    story.append(
        KeepTogether(
            [
                Paragraph("一、案件摘要", styles["h2"]),
                _pdf_table(summary_rows, [86, page_w - 86], styles),
            ]
        )
    )

    # ---- 二、证据一 ----
    bpm_ok = 40.0 <= float(meta.get("bpm", 0.0)) <= 180.0
    liveness_rows = [
        [_cell("检测项", styles, True), _cell("观测值", styles, True), _cell("判定", styles, True)],
        [_cell("心率（rPPG 频谱）", styles), _cell("{:.0f} BPM".format(meta["bpm"]), styles), _cell("生理区间内" if bpm_ok else "超出区间", styles)],
        [_cell("信号信噪比（SNR）", styles), _cell("{:.1f} dB".format(meta["snr_db"]), styles), _cell("信号可用" if meta["snr_db"] >= 3 else "噪声偏高", styles)],
        [_cell("物理破防检测", styles), _cell("{:.0f}/100".format(meta["risk_score"]), styles), _cell(meta["physical_verdict"], styles)],
        [_cell("物理异常事件", styles), _cell("{} 条".format(meta["event_count"]), styles), _cell("已记录时间戳", styles)],
        [_cell("综合结论", styles), _cell(meta["verdict"], styles), _cell("建议人工复核", styles)],
    ]
    story.append(
        KeepTogether(
            [
                Paragraph("二、证据一 · 生物信号与物理破防", styles["h2"]),
                _pdf_table(liveness_rows, [158, 205, page_w - 363], styles),
                Spacer(1, 6),
                Paragraph(
                    "判定依据：rPPG 心率 {:.0f} BPM、信噪比 {:.1f} dB（信号质量 {:.0%}）；MediaPipe FaceMesh 检出 {} 条物理异常，"
                    "最大偏航角 {:.0f}°、遮挡累计 {:.1f} 秒、关键点跳变 {} 次。".format(
                        meta["bpm"],
                        meta["snr_db"],
                        float(meta.get("signal_quality", 0.0)),
                        meta["event_count"],
                        float(meta.get("max_yaw", 0.0)),
                        float(meta.get("occlusion_seconds", 0.0)),
                        int(meta.get("jitter_events", 0)),
                    ),
                    styles["base"],
                ),
            ]
        )
    )

    # ---- 三、证据二 ----
    chat_rows = [[_cell("时间", styles, True), _cell("角色", styles, True), _cell("内容摘录", styles, True)]]
    for item in (HONEYPOT_SCRIPT[0], HONEYPOT_SCRIPT[4], HONEYPOT_SCRIPT[5], HONEYPOT_SCRIPT[6]):
        role = "诈骗分子" if item["role"] == "scam" else "AI 替身"
        chat_rows.append([_cell(item["time"], styles), _cell(role, styles), _cell(item["text"], styles)])
    story.append(
        KeepTogether(
            [
                Paragraph("三、证据二 · AI 蜜罐交互记录（摘录）", styles["h2"]),
                _pdf_table(chat_rows, [56, 58, page_w - 114], styles),
                Spacer(1, 6),
                Paragraph(
                    "说明：AI 替身全程未确认任何「安全账户」指令，通过反复确认卡号、户名与开户行反向套取收款账户信息，"
                    "通话时长 {}，为资金冻结争取窗口期。".format(HONEYPOT_DURATION),
                    styles["base"],
                ),
            ]
        )
    )

    # ---- 四、证据三 ----
    intel_rows = [
        [_cell("字段", styles, True), _cell("值", styles, True)],
        [_cell("收款账号", styles), _cell(INTEL_CARD_NO, styles)],
        [_cell("户名", styles), _cell(INTEL_CARD_HOLDER, styles)],
        [_cell("开户行", styles), _cell(INTEL_BANK, styles)],
        [_cell("风险评分", styles), _cell("{}/100".format(RISK_SCORE), styles)],
        [_cell("涉案话术标签", styles), _cell("冒充公检法 / 安全账户 / 屏幕共享", styles)],
    ]
    story.append(
        KeepTogether(
            [
                Paragraph("四、证据三 · 收款账号情报", styles["h2"]),
                _pdf_table(intel_rows, [100, page_w - 100], styles),
            ]
        )
    )

    # ---- 五、证据链 ----
    chain_rows = [[_cell("证据编号", styles, True), _cell("类型", styles, True), _cell("SHA-256（前 16 位）", styles, True), _cell("状态", styles, True)]]
    for item in meta["evidence"]:
        chain_rows.append(
            [
                _cell(item["id"], styles),
                _cell(item["type"], styles),
                _cell(item["sha256"][:16], styles),
                _cell("已固化", styles),
            ]
        )
    story.append(
        KeepTogether(
            [
                Paragraph("五、证据链完整性", styles["h2"]),
                _pdf_table(chain_rows, [64, 148, 176, page_w - 388], styles),
                Spacer(1, 6),
                Paragraph(
                    "报告整体哈希指纹（SHA-256）：{}".format(meta["sha256"]),
                    styles["meta"],
                ),
            ]
        )
    )

    # ---- 六、声明 ----
    # 声明较长，只在标题处做条件分页：剩余空间不足 90pt 时整节换页，避免标题成为孤行
    story.append(CondPageBreak(90))
    story.append(
        KeepTogether(
            [
                Paragraph("六、声明", styles["h2"]),
                Paragraph(
                    "1. 本报告由破相 PoXiang 系统自动生成，所有证据要素均经 SHA-256 哈希固化，任一字段被修改将导致指纹不一致。",
                    styles["base"],
                ),
            ]
        )
    )
    story.append(
        Paragraph(
            "2. 本报告所用检材与数据为本地模拟数据，仅用于系统功能演示，不构成法律意见，不得单独作为诉讼证据使用。",
            styles["base"],
        )
    )
    story.append(
        Paragraph(
            "3. 如需提交司法机关，应同时移交原始检材、录音文件与完整交互日志，可由具备资质的电子数据鉴定机构复核。",
            styles["base"],
        )
    )
    story.append(Spacer(1, 18))
    story.append(Paragraph("取证人员：________________　　审核人：________________　　日期：________________", styles["sign"]))

    doc.build(story, canvasmaker=_NumberedCanvas)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 组件片段
# ---------------------------------------------------------------------------


def _module_tag(code: str, name: str) -> None:
    st.markdown(
        '<div class="px-module"><b>{}</b> · {}</div>'.format(code, name),
        unsafe_allow_html=True,
    )


def _metric_card(label: str, value: str, hint: str, magenta: bool = False) -> str:
    cls = "px-metric-value magenta" if magenta else "px-metric-value"
    return (
        '<div class="px-metric">'
        '<div class="px-metric-label">{}</div>'
        '<div class="{}">{}</div>'
        '<div class="px-metric-hint">{}</div>'
        "</div>"
    ).format(label, cls, value, hint)


def _load_dotenv() -> dict:
    """极简 .env 解析（避免额外引入 python-dotenv）。"""
    path = Path(__file__).resolve().parent / ".env"
    data = {}
    if path.exists():
        try:
            for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                data[key.strip()] = value.strip().strip('"').strip("'")
        except Exception:
            pass
    return data


def _secret(name: str, default: str = "") -> str:
    """按 st.secrets → 环境变量 → .env 的顺序读取配置，绝不硬编码。"""
    try:
        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:
        pass
    if os.environ.get(name):
        return os.environ[name]
    return _load_dotenv().get(name, default)


def _ensure_mcp_discovery() -> dict:
    """首次渲染时执行一次 tools/list，作为 MCP 面板的发现记录。"""
    state = st.session_state
    if "mcp_tools" not in state:
        started = time.time()
        try:
            tools = mcp_bridge.list_tools()
        except Exception as exc:
            tools = []
            state["mcp_discovery"] = {
                "ts": datetime.now().strftime("%H:%M:%S"),
                "level": "WARN",
                "title": "tools/list",
                "detail": "工具发现失败，已降级：{}".format(exc),
            }
        else:
            state["mcp_tools"] = tools
            state["mcp_discovery"] = {
                "ts": datetime.now().strftime("%H:%M:%S"),
                "level": "DISCOVER",
                "title": "tools/list",
                "detail": "发现 {} 个工具：{}（{} ms）".format(
                    len(tools),
                    " / ".join(t.get("name", "") for t in tools),
                    int((time.time() - started) * 1000),
                ),
            }
        if "mcp_tools" not in state:
            state["mcp_tools"] = tools
    return state.get("mcp_discovery") or {
        "ts": datetime.now().strftime("%H:%M:%S"),
        "level": "DISCOVER",
        "title": "tools/list",
        "detail": "MCP 工具清单为空",
    }


def _render_mcp_panel(trace, title: str = "MCP 协议实时追踪", subtitle: str = "") -> None:
    rows = []
    for item in trace or []:
        level = str(item.get("level", "GRAPH")).upper()
        cls = {"DISCOVER": "discover", "CALL": "call", "RESPONSE": "response", "WARN": "warn"}.get(level, "graph")
        detail = item.get("detail", "")
        rows.append(
            '<div class="px-term-line lv-{}"><span class="ts">[{}]</span> '
            '<span class="lv">{}</span>{}{}</div>'.format(
                cls,
                html.escape(str(item.get("ts", ""))),
                level,
                html.escape(str(item.get("title", ""))),
                ("  " + html.escape(str(detail))) if detail else "",
            )
        )
    body = "".join(rows) or (
        '<div class="px-term-empty">// 尚无 MCP 调用记录：启动一次蜜罐会话或生成取证报告后，'
        "这里会实时打印协议往返</div>"
    )
    st.markdown(
        '<div class="px-term">'
        '<div class="px-term-bar"><span class="px-term-dots"><i></i><i></i><i></i></span>{}'
        '<span style="margin-left:auto;color:#4E6A80;">{}</span></div>'
        '<div class="px-term-body">{}</div></div>'.format(
            html.escape(title), html.escape(subtitle), body
        ),
        unsafe_allow_html=True,
    )


def render_sidebar() -> dict:
    """侧边栏运行时配置：密钥只存在于当前会话，不写盘、不入库。"""
    with st.sidebar:
        st.markdown('<div class="px-card-title">接口配置 · RUNTIME</div>', unsafe_allow_html=True)
        st.caption("留空即演示模式：RAG 模板话术 + 模拟告警，公开部署不会报错。")
        api_key = st.text_input("大模型 API Key", type="password", value=_secret("OPENAI_API_KEY"), key="cfg_key")
        base_url = st.text_input("Base URL", value=_secret("OPENAI_BASE_URL"), key="cfg_base")
        model = st.text_input("模型名称", value=_secret("OPENAI_MODEL", "gpt-4o-mini"), key="cfg_model")
        webhook = st.text_input(
            "紧急告警 Webhook URL", type="password", value=_secret("ALERT_WEBHOOK_URL"), key="cfg_hook"
        )
        st.caption("支持飞书 / 钉钉 / 企业微信群机器人地址；留空则模拟发送。")

        st.divider()
        st.markdown('<div class="px-card-title">运行状态 · STATUS</div>', unsafe_allow_html=True)
        try:
            _store = rag_store.get_store()
            rag_stats = _store.stats()
            doc_count, cat_count = _kb_counts(_store)
            graph_stats = honeypot_graph.graph_status()
            st.caption("RAG：{} · {} 条话术 / {} 类".format(
                rag_stats["backend"], doc_count, cat_count
            ))
            st.caption("LangGraph：{}".format("已编排" if graph_stats["langgraph"] else "线性兜底"))
            st.caption("MCP：{}".format("已连接" if graph_stats["mcp_bridge"] else "直连降级"))
        except Exception as exc:
            st.caption("运行时状态不可用：{}".format(exc))
        st.caption("LLM：{}".format("已配置 Key" if api_key else "演示模式"))

        st.divider()
        st.markdown(
            '<a class="px-repo" href="https://github.com/DONK380/PoXiang-AntiFraud" target="_blank" rel="noopener">'
            "⌥ GitHub 仓库 · DONK380/PoXiang-AntiFraud</a>",
            unsafe_allow_html=True,
        )
        st.caption("MIT License · v5.0 · 在线体验（国内直连）：modelscope.cn/studios/Ljr93311/PoXiang-AntiFraud")

    return {"api_key": api_key, "base_url": base_url, "model": model, "webhook": webhook}


ATTACK_CARDS = [
    ("01", "摸鼻子", "请对方用手指轻触鼻尖并停留 2 秒", "鼻翼边缘纹理撕裂 / 关键点漂移"),
    ("02", "侧头 45°", "请对方缓慢向左转头至 45°", "侧脸轮廓与耳部几何失真"),
    ("03", "手掌遮脸", "手掌横向掠过面部 3 秒", "遮挡边缘融合伪影"),
    ("04", "快速眨眼", "连续快速眨眼 3 次", "眼睑时序不一致 / 瞳孔高光错位"),
]

PIPELINE_STEPS = ["视频解码", "FaceMesh 关键点", "rPPG 频谱分析", "物理破防判定"]


def _pipeline_html(has_result: bool) -> str:
    parts = []
    for idx, name in enumerate(PIPELINE_STEPS, start=1):
        state = "完成" if has_result else "待运行"
        parts.append(
            '<div class="px-pipe-step">'
            '<div class="px-pipe-idx">STEP {:02d}</div>'
            '<div class="px-pipe-name">{}</div>'
            '<div class="px-pipe-state">{}</div>'
            '<div class="px-pipe-bar"></div>'
            "</div>".format(idx, name, state)
        )
    return '<div class="px-pipe">{}</div>'.format("".join(parts))


# ---------------------------------------------------------------------------
# 标签页 1
# ---------------------------------------------------------------------------


def _liveness_placeholder() -> None:
    st.markdown(
        '<div class="px-skeleton" style="margin-top:6px;">'
        '<b style="color:#8FA6BF;">尚未分析 · NO SIGNAL</b>'
        '<div class="sk-line" style="width:78%;"></div>'
        '<div class="sk-line" style="width:92%;"></div>'
        '<div class="sk-line" style="width:64%;"></div>'
        '<div style="margin-top:12px;font-size:12px;line-height:1.8;">'
        "上传一段正脸视频后点击「⚡ 开始鉴伪分析」，系统会提取额头/脸颊 G 通道并做 FFT 频谱分析；"
        "没带视频时可直接点「🧪 一键加载演示数据」。</div></div>",
        unsafe_allow_html=True,
    )


def _run_liveness_analysis(uploaded, status) -> dict:
    """执行 rPPG + 物理破防两段分析；物理破防失败不阻断整体结果。"""
    try:
        data = uploaded.getvalue()
    except Exception as exc:
        raise rppg_module.RppgError("读取视频失败：{}".format(exc))
    if not data:
        raise rppg_module.RppgError("视频内容为空，请重新上传")

    status.write("① rPPG：定位额头 / 双脸颊 ROI，提取 G 通道均值并做 0.7–3.0 Hz 带通滤波…")
    bar1 = st.progress(0.0)
    try:
        rppg_res = rppg_module.analyze_video(
            data,
            sample_fps=30,
            max_seconds=15,
            progress=lambda v: bar1.progress(min(1.0, max(0.0, float(v)))),
        )
    finally:
        bar1.empty()

    status.write("② MediaPipe FaceMesh：检测大角度侧脸、手部遮挡与关键点跳变…")
    physical_res, physical_error = None, ""
    bar2 = st.progress(0.0)
    try:
        physical_res = physical_module.analyze_video(
            data,
            sample_fps=12,
            max_seconds=15,
            progress=lambda v: bar2.progress(min(1.0, max(0.0, float(v)))),
        )
    except physical_module.PhysicalCheckError as exc:
        physical_error = str(exc)
    finally:
        bar2.empty()

    return {
        "rppg": rppg_res,
        "physical": physical_res,
        "physical_error": physical_error,
        "source": "video",
        "file_name": uploaded.name,
        "file_size": len(data),
        "analyzed_at": datetime.now(TZ8).strftime("%H:%M:%S"),
    }


def _render_physical_panel(result) -> None:
    st.markdown('<div class="px-card-title">物理破防检测 · PHYSICAL CHALLENGE</div>', unsafe_allow_html=True)

    if not result:
        st.markdown(
            '<div class="px-skeleton">尚未执行物理破防检测。上传视频后开始分析，'
            "系统会逐帧输出侧脸、遮挡与关键点异常的判定。</div>",
            unsafe_allow_html=True,
        )
        return

    physical = result.get("physical")
    error = result.get("physical_error", "")
    if physical is None:
        st.markdown(
            '<div class="px-skeleton">物理破防模块未完成：{}</div>'.format(html.escape(error or "未知原因")),
            unsafe_allow_html=True,
        )
        return

    left, right = st.columns([4, 6], gap="medium")
    metrics = physical.metrics or {}
    with left:
        level = "高" if physical.risk_score >= 55 else ("中" if physical.risk_score >= 25 else "低")
        color = MAGENTA if level != "低" else "#4ED6A8"
        st.markdown(
            '<div class="px-card" style="padding:18px 20px;">'
            '<div class="px-metric-label">物理破防判定</div>'
            '<div style="font-size:17px;font-weight:700;color:#EAF7FF;margin:6px 0 4px;">{verdict}</div>'
            '<div style="font-family:var(--px-mono);font-size:26px;color:{color};text-shadow:0 0 16px {shadow};">'
            "{score:.0f}<span style=\"font-size:13px;color:#7E94A8;\"> /100</span></div>"
            '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">'
            '<span class="px-chip" style="color:#BFE9F5;border-color:rgba(0,229,255,.32);background:rgba(0,229,255,.07);">'
            "最大偏航 {yaw:.0f}°</span>"
            '<span class="px-chip" style="color:#BFE9F5;border-color:rgba(0,229,255,.32);background:rgba(0,229,255,.07);">'
            "遮挡 {occ:.1f}s</span>"
            '<span class="px-chip" style="color:#BFE9F5;border-color:rgba(0,229,255,.32);background:rgba(0,229,255,.07);">'
            "跳变 {jit} 次</span>"
            '<span class="px-chip" style="color:#BFE9F5;border-color:rgba(0,229,255,.32);background:rgba(0,229,255,.07);">'
            "人脸检出 {face:.0%}</span>"
            "</div>"
            '<div class="px-hash">分析帧数 {frames} · 数据来源 {src}</div>'
            "</div>".format(
                verdict=html.escape(physical.verdict),
                color=color,
                shadow="rgba(255,46,99,.45)" if level != "低" else "rgba(78,214,168,.35)",
                score=physical.risk_score,
                yaw=float(metrics.get("max_yaw", 0.0)),
                occ=float(metrics.get("occlusion_seconds", 0.0)),
                jit=int(metrics.get("jitter_events", 0)),
                face=float(metrics.get("face_ratio", 0.0)),
                frames=physical.frames_analyzed,
                src="内置演示数据" if physical.source == "demo" else "用户上传视频",
            ),
            unsafe_allow_html=True,
        )

    with right:
        st.markdown('<div class="px-metric-label">异常时间戳 · ANOMALY TIMELINE</div>', unsafe_allow_html=True)
        if not physical.events:
            st.markdown(
                '<div class="px-skeleton" style="margin-top:8px;">未检出异常事件 · 未发现大角度侧脸、遮挡或关键点跳变</div>',
                unsafe_allow_html=True,
            )
        else:
            rows = "".join(
                "<tr><td class='mono'>{}</td><td>{}</td><td>{}</td>"
                "<td style=\"color:{};font-weight:600;\">{}</td></tr>".format(
                    "{:.1f}s".format(event.t),
                    html.escape(event.kind),
                    html.escape(event.detail),
                    MAGENTA if event.severity == "高" else "#FFB3C6",
                    html.escape(event.severity),
                )
                for event in physical.events
            )
            st.markdown(
                '<table class="px-evi-table" style="margin-top:8px;"><thead><tr>'
                "<th>时间</th><th>类型</th><th>详情</th><th>等级</th></tr></thead>"
                "<tbody>{}</tbody></table>".format(rows),
                unsafe_allow_html=True,
            )
        for warning in physical.warnings:
            st.caption("⚠ " + warning)


def render_tab_liveness() -> None:
    _module_tag("MODULE 01", "LIVENESS")
    state = st.session_state
    if "liveness" not in state:
        state["liveness"] = None

    left, right = st.columns([5, 7], gap="medium")

    with left:
        st.markdown('<div class="px-card-title">视频取证台 · EVIDENCE INTAKE</div>', unsafe_allow_html=True)
        uploaded = st.file_uploader("上传待鉴伪视频", type=["mp4", "mov", "avi", "mkv", "webm"])

        if uploaded is not None:
            try:
                payload = uploaded.getvalue()
            except Exception as exc:
                payload = b""
                st.error("读取上传文件失败：{}。请重新上传或压缩视频体积。".format(exc))
            try:
                if payload:
                    st.video(payload)
            except Exception as exc:  # 编码不被浏览器支持时也不能白屏
                st.warning("当前浏览器无法预览该视频，仍可继续分析。({})".format(exc))
            size_mb = len(payload) / (1024 * 1024)
            st.markdown(
                (
                    '<div class="px-card" style="margin-top:10px;">'
                    '<div class="px-metric-label">当前检材</div>'
                    '<div style="font-size:14px;color:#E6F1FF;margin:4px 0 10px;word-break:break-all;">{name}</div>'
                    '<div style="display:flex;gap:18px;flex-wrap:wrap;font-size:12px;color:#8FA6BF;">'
                    '<span>大小 <b class="px-num" style="color:#00E5FF;">{size:.2f} MB</b></span>'
                    '<span>分析上限 <b class="px-num" style="color:#00E5FF;">前 15s</b></span>'
                    '<span>采样 <b class="px-num" style="color:#00E5FF;">原帧率</b></span>'
                    "</div></div>"
                ).format(name=html.escape(uploaded.name), size=size_mb),
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<div class="px-dropzone">'
                '<span class="px-drop-icon">🎬</span>'
                "拖入可疑视频，支持 MP4 / MOV / AVI，≤500MB<br/>"
                "<b>当前为演示模式：可一键加载内置样本</b>"
                '<div class="px-demo-tag">DEMO SAMPLE · demo_face_attack.mp4</div>'
                "</div>",
                unsafe_allow_html=True,
            )

        b1, b2 = st.columns([1.2, 1])
        with b1:
            run_clicked = st.button(
                "⚡ 开始鉴伪分析",
                key="lv_run",
                type="primary",
                disabled=uploaded is None,
                help="上传视频后可执行真实 rPPG 与 MediaPipe 分析",
            )
        with b2:
            demo_clicked = st.button("🧪 一键加载演示数据", key="lv_demo")

        st.caption("全部分析在本机完成：长视频自动截取前 15 秒，单次分析约 10–30 秒。")

        if run_clicked and uploaded is not None:
            status = st.status("正在进行活体鉴伪分析…", expanded=True)
            with status:
                try:
                    result = _run_liveness_analysis(uploaded, status)
                except rppg_module.RppgError as exc:
                    status.update(label="分析未完成 · 未检测到可用生物信号", state="error", expanded=True)
                    st.warning("rPPG 提取失败：{}".format(exc))
                    st.info("可点击「🧪 一键加载演示数据」查看完整流程，或换一段正脸、光线均匀、时长 ≥3 秒的视频。")
                except Exception as exc:  # 兜底：绝不白屏
                    status.update(label="分析异常", state="error", expanded=True)
                    st.error("分析过程出现未预期错误：{}".format(exc))
                else:
                    state["liveness"] = result
                    status.update(label="分析完成", state="complete", expanded=False)

        if demo_clicked:
            state["liveness"] = demo_liveness_result()

    with right:
        result = state.get("liveness")
        st.markdown('<div class="px-card-title">rPPG 生物心率波形对比 · SPECTRUM</div>', unsafe_allow_html=True)

        if result is None:
            _liveness_placeholder()
        else:
            rppg_res = result["rppg"]
            physical = result.get("physical")
            risk, verdict = combined_risk(rppg_res, physical)

            st.plotly_chart(build_rppg_figure(rppg_res), config={"displayModeBar": False})

            c1, c2, c3 = st.columns(3)
            with c1:
                st.markdown(
                    _metric_card("心率 BPM", "{:.0f}".format(rppg_res.bpm), "FFT 主峰 · 0.7–3.0 Hz"),
                    unsafe_allow_html=True,
                )
            with c2:
                st.markdown(
                    _metric_card("信噪比 SNR", "{:.1f} dB".format(rppg_res.snr_db), "峰值带 / 背景噪声"),
                    unsafe_allow_html=True,
                )
            with c3:
                st.markdown(
                    _metric_card("综合风险", "{:.0f}".format(risk), "物理 70% + 信号 30%", magenta=True),
                    unsafe_allow_html=True,
                )

            source_tag = "内置演示数据" if result.get("source") == "demo" else "真实视频提取"
            st.markdown(
                '<div class="px-verdict"><b>判定：{}</b>'
                "<span>数据来源：{} · 检材：{} · 分析于 {} · 信号质量 {:.0%}</span></div>".format(
                    html.escape(verdict),
                    source_tag,
                    html.escape(str(result.get("file_name", ""))),
                    html.escape(str(result.get("analyzed_at", ""))),
                    float(rppg_res.quality),
                ),
                unsafe_allow_html=True,
            )

            if rppg_res.truncated:
                st.info(
                    "视频较长（{:.0f} 秒），已自动截取前 15 秒进行快速鉴伪；"
                    "如需完整分析请先剪辑再上传。".format(rppg_res.source_duration or 0.0)
                )

            for warning in rppg_res.warnings:
                st.caption("⚠ " + warning)

    st.markdown('<div style="height:18px;"></div>', unsafe_allow_html=True)
    _render_physical_panel(state.get("liveness"))

    st.markdown('<div style="height:18px;"></div>', unsafe_allow_html=True)
    st.markdown('<div class="px-card-title">主动破防指令 · CHALLENGE-REPONSE</div>', unsafe_allow_html=True)
    cols = st.columns(4)
    for col, (no, title, cmd, point) in zip(cols, ATTACK_CARDS):
        with col:
            st.markdown(
                (
                    '<div class="px-attack">'
                    '<div class="px-attack-top"><span class="px-attack-no">{no}</span>'
                    '<span class="px-tag-wait">待执行</span></div>'
                    '<div class="px-attack-title">{title}</div>'
                    '<div class="px-attack-cmd">{cmd}</div>'
                    '<div class="px-attack-point">破防点 · {point}</div>'
                    "</div>"
                ).format(no=no, title=title, cmd=cmd, point=point),
                unsafe_allow_html=True,
            )

    st.markdown('<div style="height:18px;"></div>', unsafe_allow_html=True)
    st.markdown('<div class="px-card-title">鉴伪流水线 · PIPELINE</div>', unsafe_allow_html=True)
    st.markdown(_pipeline_html(state.get("liveness") is not None), unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 标签页 2
# ---------------------------------------------------------------------------


def _honeypot_intro() -> None:
    st.markdown(
        '<div class="px-banner"><b>HONEYPOT · 蜜罐反制</b>'
        "AI 替身接管通话，拖延时间、套取收款账号，为冻结争取窗口期。</div>",
        unsafe_allow_html=True,
    )


def _bubble_html(role: str, name: str, text: str, ts: str) -> str:
    side = "left" if role == "scam" else "right"
    avatar_cls = "scam" if role == "scam" else "ai"
    emoji = "🎭" if role == "scam" else "🛡️"
    return (
        '<div class="px-msg {side}">'
        '<div class="px-avatar {acls}">{emoji}</div>'
        '<div class="px-bubble-wrap">'
        '<div class="px-name">{name}</div>'
        '<div class="px-bubble">{text}</div>'
        '<div class="px-time">{ts}</div>'
        "</div></div>"
    ).format(side=side, acls=avatar_cls, emoji=emoji, name=name, text=text, ts=ts)


def _hp_time(index: int) -> str:
    base = datetime(2026, 12, 3, 14, 2, 11) + timedelta(seconds=23 * index)
    return base.strftime("%H:%M:%S")


def _hp_messages(result) -> list:
    """把 LangGraph 的 turns 展开成逐条消息（骗子一句 + AI 一句）。"""
    messages = []
    for turn in (result or {}).get("turns", []):
        messages.append({"role": "scam", "text": turn.get("utterance", "")})
        messages.append({"role": "ai", "text": turn.get("reply", "")})
    return messages


def _run_honeypot_session(cfg: dict) -> dict:
    """对内置 4 句骗子话术跑一遍 LangGraph 工作流。"""
    utterances = [item["text"] for item in HONEYPOT_SCRIPT if item.get("role") == "scam"]
    return honeypot_graph.run_dialogue(utterances, config=cfg)


def _render_transcript(state) -> None:
    result = state.get("hp_result")
    messages = _hp_messages(result)
    shown = messages[: int(state.get("hp_step", 0))]

    if not shown and not state.get("hp_extra"):
        body = (
            '<div class="px-msg left"><div class="px-avatar scam">🎭</div>'
            '<div class="px-bubble-wrap"><div class="px-name">诈骗分子 · 未知号码</div>'
            '<div class="px-bubble" style="color:#7E94A8;">［待接管］来电已进入破相蜜罐队列，'
            "AI 替身尚未接管。点击「一键开启 AI 替身」开始周旋。</div>"
            '<div class="px-time">--:--:--</div></div></div>'
        )
    else:
        chunks = []
        for idx, msg in enumerate(shown):
            if msg["role"] == "scam":
                chunks.append(_bubble_html("scam", "诈骗分子 · 未知号码", msg["text"], _hp_time(idx)))
            else:
                chunks.append(_bubble_html("ai", "AI 替身 · 小破", msg["text"], _hp_time(idx)))
        for extra in state.get("hp_extra", []):
            chunks.append(_bubble_html("ai", "AI 替身 · 小破", extra["text"], extra["ts"]))
        body = "".join(chunks)

    st.markdown('<div class="px-chat">' + body + "</div>", unsafe_allow_html=True)

    result = state.get("hp_result") or {}
    engine = result.get("engine", "")
    if state.get("hp_active"):
        badge = "● 通话已接管 {} · {}".format(HONEYPOT_DURATION, engine or "等待工作流")
        st.markdown(
            '<div style="font-family:var(--px-mono);font-size:11.5px;color:#7BFFD0;'
            'letter-spacing:.08em;margin-top:8px;">{}</div>'.format(badge),
            unsafe_allow_html=True,
        )


KB_RISK_OPTIONS = {"高危": "high", "中危": "medium", "低危": "low"}


def _kb_entries(store) -> list:
    """取知识库条目列表，兼容不同版本的属性名。"""
    for attr in ("entries", "docs", "items", "knowledge", "_entries"):
        value = getattr(store, attr, None)
        if isinstance(value, (list, tuple)) and value:
            return list(value)
    return []


def _kb_categories(store) -> list:
    """取知识库分类列表。

    兼容性说明：线上曾出现 `'RagStore' object has no attribute 'categories'`——
    成因是进程内缓存了旧版模块（Streamlit 热重载不会重载被 import 的模块）。
    这里做双重兜底：先调用 categories()，缺失或异常则直接从条目推导，
    保证沉淀面板不会因为一个元信息方法而整体不可用。
    """
    getter = getattr(store, "categories", None)
    if callable(getter):
        try:
            cats = [str(c).strip() for c in (getter() or []) if str(c).strip()]
            if cats:
                return cats
        except Exception:
            pass

    cats = []
    for entry in _kb_entries(store):
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("category") or "").strip()
        if name and name not in cats:
            cats.append(name)
    return cats or ["未分类"]


def _kb_counts(store) -> tuple:
    """返回 (条目数, 分类数)，以 store 实际内容为准，避免读到旧 stats 缓存。"""
    categories = _kb_categories(store)
    entries = _kb_entries(store)
    documents = len(entries)
    if not documents:
        try:
            documents = int(store.stats().get("documents", 0))
        except Exception:
            documents = 0
    class_count = len(categories) if categories != ["未分类"] else 0
    return documents, class_count


def _render_kb_sink(state) -> None:
    """RAG 自进化：把本次会话的新套路沉淀进内存知识库，并支持导出 JSON 片段。"""
    store = rag_store.get_store()
    stats = store.stats()
    doc_count, cat_count = _kb_counts(store)
    result = state.get("hp_result") or {}
    turns = result.get("turns") or []

    st.markdown('<div style="height:16px;"></div>', unsafe_allow_html=True)
    st.markdown('<div class="px-card-title">沉淀新套路 · KNOWLEDGE FLYWHEEL</div>', unsafe_allow_html=True)
    st.caption(
        "把本次会话中新出现的套路提炼为标准条目，实时写入内存知识库；当前 {} 条 / {} 类，"
        "写入后立即可被检索，并可导出 JSON 合并回主库。".format(doc_count, cat_count)
    )

    if st.button("↺ 用本次会话填充", key="kb_prefill", disabled=not turns):
        first = turns[0] if turns else {}
        state["kb_scene"] = "{}（会话新变种）".format(first.get("intent", "新套路"))
        state["kb_script"] = first.get("utterance", "")
        state["kb_counter"] = first.get("reply", "")
        state["kb_kw"] = ""
        st.rerun()

    for key in ("kb_scene", "kb_script", "kb_counter", "kb_kw"):
        state.setdefault(key, "")

    with st.container(border=True):
        c1, c2 = st.columns([2, 1])
        categories = _kb_categories(store)
        # 热重载后分类列表可能从 ["未分类"] 变成 10 个真实分类，
        # 旧的选中值若不在新选项里会让 selectbox 报错，先清掉让它回到第一项。
        if state.get("kb_cat") not in categories:
            state.pop("kb_cat", None)
        with c1:
            category = st.selectbox("分类", categories, key="kb_cat")
        with c2:
            risk_label = st.selectbox("风险等级", list(KB_RISK_OPTIONS), key="kb_risk")

        scene = st.text_input("场景名称", key="kb_scene")
        script = st.text_area("诈骗话术", key="kb_script", height=90)
        counter = st.text_area("反制策略", key="kb_counter", height=90)
        keyword_text = st.text_input("关键词（逗号分隔）", key="kb_kw")

        if st.button("⬆ 沉淀至知识库", key="kb_add", type="primary"):
            try:
                entry = store.add_entry(
                    scene=scene,
                    scam_script=script,
                    counter_strategy=counter,
                    category=category,
                    risk_level=KB_RISK_OPTIONS[risk_label],
                    keywords=[k.strip() for k in keyword_text.replace("，", ",").split(",") if k.strip()],
                )
                state["kb_added"] = (state.get("kb_added") or []) + [entry]
                st.success(
                    "已写入 {} · 当前知识库 {} 条（热更新，下一次检索即生效）".format(
                        entry["id"], store.stats()["documents"]
                    )
                )
            except Exception as exc:
                st.warning("写入失败：{}".format(exc))

        added = state.get("kb_added") or []
        if added:
            st.download_button(
                "⬇ 导出 JSON 片段（{} 条）".format(len(added)),
                data=store.export_entries(added),
                file_name="antifraud_kb_delta.json",
                mime="application/json",
                key="kb_export",
            )
            st.caption("把导出的 entries 合并进 data/antifraud_kb.json 后，CI 会自动校验格式与去重。")


def render_tab_honeypot() -> None:
    _module_tag("MODULE 02", "HONEYPOT")
    _honeypot_intro()

    state = st.session_state
    state.setdefault("hp_step", 0)
    state.setdefault("hp_extra", [])
    state.setdefault("hp_active", False)
    state.setdefault("hp_result", None)
    state.setdefault("hp_trace", [])

    cfg = state.get("runtime_cfg") or {}

    left, right = st.columns([8, 4], gap="medium")

    with left:
        st.markdown('<div class="px-card-title">通话接管台 · LIVE TRANSCRIPT</div>', unsafe_allow_html=True)
        _render_transcript(state)

        b1, b2, b3 = st.columns([2, 1.4, 1.2])
        with b1:
            if st.button("▶ 一键开启 AI 替身", key="hp_takeover", type="primary"):
                if state.get("hp_result") is None:
                    with st.spinner("LangGraph 正在编排蜜罐会话…"):
                        state["hp_result"] = _run_honeypot_session(cfg)
                    state["hp_trace"] = [_ensure_mcp_discovery()] + list(state["hp_result"].get("trace", []))
                state["hp_active"] = True
                state["hp_step"] = len(HONEYPOT_SCRIPT)
                st.rerun()
        with b2:
            if st.button("推进一回合", key="hp_next"):
                if state.get("hp_result") is None:
                    state["hp_result"] = _run_honeypot_session(cfg)
                    state["hp_trace"] = [_ensure_mcp_discovery()] + list(state["hp_result"].get("trace", []))
                if state["hp_step"] < len(HONEYPOT_SCRIPT):
                    state["hp_step"] += 1
                    state["hp_active"] = True
                st.rerun()
        with b3:
            if st.button("重置对话", key="hp_reset"):
                state["hp_step"] = 0
                state["hp_active"] = False
                state["hp_extra"] = []
                state["hp_result"] = None
                state["hp_trace"] = [_ensure_mcp_discovery()]
                st.rerun()

        submitted = _chat_input(state)
        if submitted:
            base = datetime(2026, 12, 3, 14, 5, 0) + timedelta(seconds=37 * len(state["hp_extra"]))
            state["hp_extra"].append({"text": submitted, "ts": base.strftime("%H:%M:%S")})
            state["hp_active"] = True

            entities = honeypot_graph.extract_entities(submitted)
            targets = list(entities.get("cards", [])) + list(entities.get("links", []))
            if targets and "hp_trace" in state:
                state["hp_trace"].append(
                    {
                        "ts": datetime.now().strftime("%H:%M:%S"),
                        "level": "GRAPH",
                        "title": "manual.extract",
                        "detail": "手动接话提取到 {} 个涉诈目标".format(len(targets)),
                    }
                )
                for target in targets[:2]:
                    started = datetime.now()
                    call = mcp_bridge.call_tool("check_threat_intel", {"target": target})
                    state["hp_trace"].append(
                        {
                            "ts": started.strftime("%H:%M:%S"),
                            "level": "CALL" if call.get("ok") else "WARN",
                            "title": "mcp.call::check_threat_intel",
                            "detail": "{} · {} ms · transport={}".format(
                                "OK" if call.get("ok") else "FAILED",
                                call.get("elapsed_ms"),
                                call.get("transport"),
                            ),
                        }
                    )
            st.rerun()

    with right:
        _render_intel_panel(state.get("hp_result"))

    st.markdown('<div style="height:16px;"></div>', unsafe_allow_html=True)
    _render_mcp_panel(
        state.get("hp_trace") or [],
        title="MCP LIVE TRACE · HONEYPOT",
        subtitle="tools/list → tools/call → response",
    )

    try:
        _render_kb_sink(state)
    except Exception as exc:  # 知识库写入异常不能拖垮整页
        st.warning("知识库沉淀面板暂不可用：{}".format(exc))


def _chat_input(state):
    """内联接话输入框。

    不用 ``st.chat_input``：它会被 Streamlit 固定在视口底部，在标签页/分栏内会压住按钮。
    这里用 text_input + 发送按钮，视觉与布局都可控。
    """
    c1, c2 = st.columns([5, 1])
    with c1:
        value = st.text_input(
            "以 AI 替身身份接话",
            key="hp_chat_manual",
            label_visibility="collapsed",
            placeholder="以 AI 替身身份接话…（回车或点发送）",
        )
    with c2:
        sent = st.button("发送", key="hp_chat_send")
    return value if (sent and value and value.strip()) else None


def _fmt_card(value: str) -> str:
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    if len(digits) < 12:
        return value or "未提取"
    return " ".join(digits[i : i + 4] for i in range(0, len(digits), 4))


def _render_intel_panel(result=None) -> None:
    result = result or {}
    entities = result.get("entities") or {}
    turns = result.get("turns") or []

    cards = entities.get("cards") or []
    links = entities.get("links") or []
    card = cards[0] if cards else INTEL_CARD_NO

    intent = turns[0].get("intent", "") if turns else ""
    retrieved = (turns[0].get("retrieved") or []) if turns else []
    chips = [intent] if intent else []
    if retrieved:
        chips += [t for t in (retrieved[0].get("tags") or [])[:2] if t]
    if not chips:
        chips = ["冒充公检法", "安全账户", "屏幕共享"]
    chips_html = "".join('<span class="px-chip">{}</span>'.format(html.escape(c)) for c in chips[:3])

    risk = 0
    for call in result.get("mcp_calls") or []:
        payload = call.get("result") or {}
        if call.get("tool") == "check_threat_intel" and payload.get("score"):
            risk = max(risk, float(payload["score"]))
    score = int(risk) if risk else (RISK_SCORE if not result else 62)

    st.markdown('<div class="px-card-title">情报提取 · INTEL</div>', unsafe_allow_html=True)
    st.markdown(
        (
            '<div class="px-intel">'
            '<div class="px-intel-label">收款账号 · ACCOUNT</div>'
            '<div class="px-intel-card">{card}</div>'
            '<div class="px-intel-label">涉诈链接 · LINK</div>'
            '<div class="px-intel-value" style="word-break:break-all;">{link}</div>'
            '<div class="px-intel-label">涉案话术 · PATTERN</div>'
            '<div class="px-chips">{chips}</div>'
            '<div class="px-intel-label">风险评分 · RISK SCORE</div>'
            '<div style="font-family:var(--px-mono);font-size:20px;color:#FF2E63;'
            'text-shadow:0 0 16px rgba(255,46,99,.5);">{score}<span style="font-size:12px;color:#7E94A8;"> /100</span></div>'
            '<div class="px-risk"><div class="px-risk-fill" style="width:{score}%"></div></div>'
            '<div class="px-badge">● 已锁定 · 待移交反诈中心</div>'
            '<div class="px-hash">证据已固化 SHA-256: {sha}…</div>'
            "</div>"
        ).format(
            card=html.escape(_fmt_card(card)),
            link=html.escape(links[0] if links else "未提取（本轮话术未含链接）"),
            chips=chips_html,
            score=score,
            sha=EVIDENCE_SHA[:8],
        ),
        unsafe_allow_html=True,
    )

    st.markdown('<div style="height:12px;"></div>', unsafe_allow_html=True)
    m1, m2, m3 = st.columns(3)
    minis = [
        (m1, HONEYPOT_DURATION, "通话时长"),
        (m2, "{} 个".format(len(cards) or 1), "套取账号"),
        (m3, "{} 条".format(len(retrieved) * 2 or 6), "话术样本"),
    ]
    for col, value, label in minis:
        with col:
            st.markdown(
                '<div class="px-mini"><div class="px-mini-v">{}</div>'
                '<div class="px-mini-k">{}</div></div>'.format(value, label),
                unsafe_allow_html=True,
            )


# ---------------------------------------------------------------------------
# 标签页 3
# ---------------------------------------------------------------------------


def render_tab_evidence() -> None:
    _module_tag("MODULE 03", "EVIDENCE")
    st.markdown(
        '<div class="px-banner" style="border-left-color:#00E5FF;border-color:rgba(0,229,255,.28);'
        'background:linear-gradient(90deg,rgba(0,229,255,.09),rgba(11,20,32,.35));">'
        '<b style="color:#7FE9FB;">EVIDENCE · 司法级举证</b>'
        "报告符合电子数据取证要素：精确时间戳、SHA-256 哈希指纹、完整证据链，可直接归档或移交。</div>",
        unsafe_allow_html=True,
    )

    st.markdown('<div style="height:14px;"></div>', unsafe_allow_html=True)
    state = st.session_state
    if "pdf_bytes" not in state:
        state["pdf_bytes"] = None
    if "report_meta" not in state:
        state["report_meta"] = None
    if "mcp_archive" not in state:
        state["mcp_archive"] = None
    if "mcp_trace" not in state:
        state["mcp_trace"] = []

    if st.button("⚖ 生成司法级举证报告", key="ev_generate", type="primary"):
        try:
            meta = build_evidence_payload(liveness=state.get("liveness"))
            liveness = state.get("liveness") or {}
            physical = liveness.get("physical")
            hp_entities = (state.get("hp_result") or {}).get("entities") or {}

            report_payload = {
                "report_id": meta["report_id"],
                "generated_at": meta["generated_at"],
                "bpm": meta["bpm"],
                "snr_db": meta["snr_db"],
                "risk_score": meta["risk_score"],
                "verdict": meta["verdict"],
                "account": (hp_entities.get("cards") or [INTEL_CARD_NO])[0],
                "holder": INTEL_CARD_HOLDER,
                "bank": INTEL_BANK,
                "data_source": meta["data_source"],
                "physical_events": [
                    {"t": event.t, "kind": event.kind, "detail": event.detail}
                    for event in (physical.events if physical is not None else [])
                ],
            }

            state["mcp_trace"] = [_ensure_mcp_discovery()]
            started = datetime.now()
            call = mcp_bridge.call_tool("generate_and_archive_pdf", {"report": report_payload})
            state["mcp_trace"].append(
                {
                    "ts": started.strftime("%H:%M:%S"),
                    "level": "CALL" if call.get("ok") else "WARN",
                    "title": "mcp.call::generate_and_archive_pdf",
                    "detail": "{} · {} ms · transport={} · 参数 {} 字段".format(
                        "OK" if call.get("ok") else "FAILED",
                        call.get("elapsed_ms"),
                        call.get("transport"),
                        len(report_payload),
                    ),
                }
            )
            payload = call.get("result") or {}
            if call.get("ok") and payload.get("pdf_base64"):
                state["mcp_trace"].append(
                    {
                        "ts": datetime.now().strftime("%H:%M:%S"),
                        "level": "RESPONSE",
                        "title": "mcp.response::generate_and_archive_pdf",
                        "detail": "status=200 · /{} · {} 页 · SHA-256 {}…".format(
                            payload.get("file", ""), payload.get("pages", "?"), payload.get("sha256", "")[:16]
                        ),
                    }
                )
                state["pdf_bytes"] = base64.b64decode(payload["pdf_base64"])
                state["mcp_archive"] = {
                    "file": payload.get("file", ""),
                    "sha256": payload.get("sha256", ""),
                    "pages": payload.get("pages", 0),
                    "bytes": payload.get("bytes", 0),
                }
            else:
                state["mcp_trace"].append(
                    {
                        "ts": datetime.now().strftime("%H:%M:%S"),
                        "level": "WARN",
                        "title": "mcp.fallback",
                        "detail": "MCP 生成失败，回退本地 reportlab：{}".format(call.get("error", ""))[:120],
                    }
                )
                state["pdf_bytes"] = build_pdf(meta)
                state["mcp_archive"] = None

            state["report_meta"] = meta
        except Exception as exc:  # 生成失败不能白屏
            state["pdf_bytes"] = None
            state["report_meta"] = None
            state["mcp_archive"] = None
            st.error("举证报告生成失败：{}".format(exc))

    meta = state.get("report_meta")
    pdf_bytes = state.get("pdf_bytes")

    if pdf_bytes and meta:
        st.markdown(
            '<div class="px-ok">✔ 司法级举证报告已生成并完成哈希固化，可下载归档。</div>',
            unsafe_allow_html=True,
        )
        st.markdown('<div style="height:12px;"></div>', unsafe_allow_html=True)

        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown(
                '<div class="px-metric"><div class="px-metric-label">报告编号</div>'
                '<div class="px-num" style="font-size:16px;color:#00E5FF;">{}</div>'
                '<div class="px-metric-hint">PoXiang Evidence ID</div></div>'.format(meta["report_id"]),
                unsafe_allow_html=True,
            )
        with c2:
            st.markdown(
                '<div class="px-metric"><div class="px-metric-label">生成时间</div>'
                '<div class="px-num" style="font-size:14px;color:#E6F1FF;">{}</div>'
                '<div class="px-metric-hint">UTC+8 精确到秒</div></div>'.format(meta["generated_at"]),
                unsafe_allow_html=True,
            )
        with c3:
            st.markdown(
                '<div class="px-metric"><div class="px-metric-label">SHA-256 指纹</div>'
                '<div class="px-num" style="font-size:12px;color:#00E5FF;word-break:break-all;">{}…</div>'
                '<div class="px-metric-hint">对报告要素 JSON 计算</div></div>'.format(meta["sha256"][:24]),
                unsafe_allow_html=True,
            )

        st.markdown('<div style="height:12px;"></div>', unsafe_allow_html=True)
        st.download_button(
            "⬇ 下载 PDF 举证报告",
            data=pdf_bytes,
            file_name="PoXiang_Evidence_{}.pdf".format(meta["report_id"]),
            mime="application/pdf",
            key="ev_download",
        )
        archive = state.get("mcp_archive")
        if archive:
            st.caption(
                "✔ 由 MCP 工具 generate_and_archive_pdf 生成并归档 · {} · {} 页 · SHA-256 {}…".format(
                    archive.get("file", ""), archive.get("pages", "?"), archive.get("sha256", "")[:16]
                )
            )

        st.markdown('<div style="height:14px;"></div>', unsafe_allow_html=True)
        st.markdown('<div class="px-card-title">证据链预览 · CHAIN OF CUSTODY</div>', unsafe_allow_html=True)
        rows = "".join(
            "<tr><td class='mono'>{id}</td><td>{type}</td><td class='mono'>{sha}…</td>"
            "<td class='ok'>已固化</td></tr>".format(id=e["id"], type=e["type"], sha=e["sha256"][:16])
            for e in meta["evidence"]
        )
        st.markdown(
            '<table class="px-evi-table"><thead><tr><th>证据编号</th><th>类型</th>'
            "<th>SHA-256（前 16 位）</th><th>状态</th></tr></thead><tbody>{}</tbody></table>".format(rows),
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<div class="px-skeleton">'
            "<b style=\"color:#8FA6BF;\">报告预览骨架 · 尚未生成</b>"
            '<div class="sk-line" style="width:62%;"></div>'
            '<div class="sk-line" style="width:88%;"></div>'
            '<div class="sk-line" style="width:74%;"></div>'
            '<div class="sk-line" style="width:52%;"></div>'
            "<div style=\"margin-top:12px;font-size:12px;\">"
            "点击上方按钮后将生成 A4 六章节 PDF：案件摘要 / 活体鉴伪 / 蜜罐记录 / 账号情报 / 证据链 / 声明，"
            "含页码与哈希指纹。</div></div>",
            unsafe_allow_html=True,
        )

    st.markdown('<div style="height:16px;"></div>', unsafe_allow_html=True)
    _render_mcp_panel(
        state.get("mcp_trace") or [_ensure_mcp_discovery()],
        title="MCP LIVE TRACE · EVIDENCE",
        subtitle="generate_and_archive_pdf",
    )


# ---------------------------------------------------------------------------
# 云原生观测台（v5.0 第 4 个标签页）
# ---------------------------------------------------------------------------


def _cloud_probe(url: str) -> dict:
    """探测远程 /health；失败返回带 error 的字典，不抛异常。"""
    import requests

    started = time.perf_counter()
    try:
        resp = requests.get(url.rstrip("/") + "/health", timeout=2.5)
        latency = (time.perf_counter() - started) * 1000
        if resp.status_code != 200:
            return {"error": "HTTP {}".format(resp.status_code), "latency_ms": latency}
        data = resp.json()
        data["latency_ms"] = latency
        return data
    except Exception as exc:
        return {"error": "{}: {}".format(type(exc).__name__, exc), "latency_ms": (time.perf_counter() - started) * 1000}


def _local_snapshot() -> dict:
    """采集 Streamlit 进程自身的 CPU / 内存占用。"""
    try:
        import psutil

        proc = psutil.Process()
        return {
            "cpu": round(float(proc.cpu_percent(interval=0.1)), 1),
            "mem_mb": round(proc.memory_info().rss / (1024 * 1024), 1),
            "threads": int(proc.num_threads()),
        }
    except Exception:
        return {}


def render_tab_cloud() -> None:
    st.markdown("#### ☁️ 云原生观测台")
    st.caption(
        "上半部分是真实探针：本地进程资源 + 远程 FastAPI `/health`；下半部分是 HPA 并发扩容沙盘，"
        "与 `k8s/hpa.yaml` 的 min 2 / max 6 / CPU 70% 保持一致。"
    )

    # ---- 1. 远程探针 ----
    default_base = os.getenv("POXIANG_API_BASE", "http://127.0.0.1:8000")
    probe_col, btn_col = st.columns([4, 1])
    base_url = probe_col.text_input(
        "FastAPI 探针地址",
        value=st.session_state.get("cloud_probe_base", default_base),
        key="cloud_probe_base",
        help="容器内填 http://poxiang-api:8000；本机填 http://127.0.0.1:8000",
    )
    refresh = btn_col.button("刷新探针", key="cloud_probe_refresh", width="stretch")

    if refresh or "cloud_probe_cache" not in st.session_state:
        st.session_state["cloud_probe_cache"] = _cloud_probe(base_url)
    probe = st.session_state.get("cloud_probe_cache") or {}

    local = _local_snapshot() if refresh or "cloud_local_cache" not in st.session_state else st.session_state["cloud_local_cache"]
    if refresh or "cloud_local_cache" not in st.session_state:
        st.session_state["cloud_local_cache"] = local

    if probe.get("error"):
        st.warning("远程探针不可达：{}".format(probe["error"]))
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("本地进程 CPU", "{} %".format(local.get("cpu", "—")))
        c2.metric("本地进程内存", "{} MB".format(local.get("mem_mb", "—")))
        c3.metric("远程延迟", "{:.0f} ms".format(probe.get("latency_ms", 0)))
        c4.metric("知识库", "—")
    else:
        res = probe.get("resources") or {}
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("容器 CPU", "{} %".format(res.get("cpu_percent", "—")))
        c2.metric("容器内存", "{} MB".format(res.get("memory_mb", "—")))
        c3.metric("探针延迟", "{:.0f} ms".format(probe.get("latency_ms", 0)))
        c4.metric("知识库", "{} 条".format(probe.get("kb", {}).get("documents", "—")))

        modules = probe.get("modules") or {}
        st.markdown(
            " ".join(
                "{} {}".format("🟢" if ok else "🔴", name)
                for name, ok in modules.items()
            )
        )
        st.caption(
            "版本 {} · 运行 {:.0f}s · 线程数 {} · 采样时刻 {}".format(
                probe.get("version", "—"),
                float(probe.get("uptime_seconds", 0)),
                res.get("threads", "—"),
                res.get("sampled_at", "—"),
            )
        )

    st.divider()

    # ---- 2. HPA 沙盘 ----
    st.markdown("##### K8s HPA 并发扩容沙盘")
    st.caption("拖动滑块模拟并发 QPS。沙盘按「单副本约 8 QPS 达到 70% CPU」估算副本数，夹在 [2, 6] 区间。")

    qps = st.slider("模拟并发 QPS", min_value=1, max_value=50, value=6, step=1, key="cloud_qps")
    need = -(-qps // int(8 * 0.7))  # ceil
    replicas = max(2, min(6, need))
    per_pod = min(160, round(qps / (replicas * 8) * 100))

    m1, m2, m3 = st.columns(3)
    m1.metric("目标副本", "{}".format(replicas))
    m2.metric("单副本 CPU 估算", "{} %".format(per_pod))
    m3.metric("扩展状态", "扩容中" if per_pod > 70 else "稳定")

    pods = "　".join(
        "🟦" if i < 2 else "🟪" for i in range(replicas)
    )
    st.markdown(
        "<div style='font-size:26px;letter-spacing:6px;line-height:1.6'>{}</div>".format(pods),
        unsafe_allow_html=True,
    )
    st.progress(min(1.0, per_pod / 100.0), text="单副本负载 {}% / 阈值 70%".format(per_pod))

    st.dataframe(
        [
            {"HPA 字段": "minReplicas", "值": "2", "含义": "常态保底，滚动发布不断流"},
            {"HPA 字段": "maxReplicas", "值": "6", "含义": "上限，防止打爆节点"},
            {"HPA 字段": "targetCPUUtilization", "值": "70%", "含义": "平均 CPU 超阈值触发扩容"},
            {"HPA 字段": "scaleDown.stabilizationWindow", "值": "300s", "含义": "缩容冷却 5 分钟，避免抖动"},
        ],
        hide_index=True,
        width="stretch",
    )


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def _render_hero() -> None:
    st.markdown(
        """
<div class="px-hero">
  <div class="px-hero-left">
    <h1 class="px-title">破相 PoXiang</h1>
    <div class="px-sub">AIGC 换脸 · 声纹克隆　实时鉴伪与反制系统</div>
    <div class="px-pills">
      <span class="px-pill"><i class="px-dot"></i>系统在线</span>
      <span class="px-pill">引擎 v5.0 · 云原生 API + MCP</span>
      <span class="px-pill">本地推理</span>
      <span class="px-pill magenta">证据链已就绪</span>
    </div>
  </div>
  <div class="px-hero-right">
    <div class="px-hero-code">POXIANG / ANTI-FRAUD CORE</div>
    <div class="px-hero-note">LOCAL CV INFERENCE · MEDIAPIPE TASKS</div>
  </div>
</div>
""",
        unsafe_allow_html=True,
    )


def main() -> None:
    st.set_page_config(
        page_title="破相 PoXiang · AIGC 反诈防御系统",
        page_icon="🛡️",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_css()
    st.session_state["runtime_cfg"] = render_sidebar()
    _render_hero()

    tab_liveness, tab_honeypot, tab_evidence, tab_cloud = st.tabs(
        ["活体与物理破防鉴伪", "AI 蜜罐反制周旋", "司法级举证报告", "☁️ 云原生观测台"]
    )

    with tab_liveness:
        try:
            render_tab_liveness()
        except Exception as exc:
            st.error("活体鉴伪模块渲染异常：{}".format(exc))

    with tab_honeypot:
        try:
            render_tab_honeypot()
        except Exception as exc:
            st.error("蜜罐反制模块渲染异常：{}".format(exc))

    with tab_evidence:
        try:
            render_tab_evidence()
        except Exception as exc:
            st.error("举证报告模块渲染异常：{}".format(exc))

    with tab_cloud:
        try:
            render_tab_cloud()
        except Exception as exc:
            st.error("云原生观测台渲染异常：{}".format(exc))


if __name__ == "__main__":
    main()
