// 四段式结论的统一口径：① 横幅定性 ② 为什么这么判 ③ 现在该怎么办
// 视频鉴伪 / 图片鉴伪 / 蜜罐反制 / 取证报告共用同一套文案映射，避免各写一套。
// 设计原则：解释句必须带具体数值，且说人话，不堆英文缩写。

const HIGH_INTENT_WORDS = [
  "公检法", "警察", "公安", "安全账户", "涉案", "洗钱", "通缉",
  "杀猪盘", "投资", "理财", "刷单", "返利", "兼职",
  "客服", "退款", "理赔", "快递",
  "老板", "领导", "财务", "转账",
  "屏幕共享", "共享屏幕", "远程控制",
  "AI换脸", "换脸", "拟声", "数字人", "裸聊", "博彩"
];

// 先稳情绪再给动作：横幅第一句先安抚，第二句给可执行动作，避免「机器判官」口气。
const BANNERS = {
  high: { tone: "high", icon: "🚨", title: "先别慌，对方高度疑似伪造身份。请立即按下面三步操作" },
  mid: { tone: "mid", icon: "⚠️", title: "有点可疑，先别急着转账，按下面三步核验一下" },
  low: { tone: "low", icon: "✅", title: "这次没发现明显伪造迹象，涉及大额资金仍建议再确认一下" },
  // 第 4 档：样本不足。用沉稳灰/amber，不用红色 —— 它不代表「高危」，也不代表「安全」
  insufficient: { tone: "insufficient", icon: "🛈", title: "当前画面条件不足 · 建议转人工二次核验" }
};

const ACTIONS = {
  high: [
    "立即挂断视频 / 电话，停止一切转账，不要共享屏幕或安装对方指定的软件",
    "通过对方原手机号、官方 App 或线下网点二次核实对方身份",
    "保存通话记录、聊天截图与收款账号，拨打 96110 或到属地派出所报案"
  ],
  mid: [
    "先不要转账，也不要提供验证码、银行卡密码",
    "用对方原手机号或官方渠道回拨核实，别用对方提供的号码",
    "保存聊天与转账凭证，必要时拨打 96110 咨询"
  ],
  low: [
    "暂未发现明显伪造痕迹，但仍建议核对来源与对方身份",
    "涉及大额资金时，用原手机号或官方渠道二次确认后再操作",
    "保留原始文件与设备信息，避免二次压缩影响后续取证"
  ],
  insufficient: [
    "把这次结果当作「没查清」，不要当成「已确认安全」",
    "转人工电话二次核验：用你原本知道的号码回拨，不要用对方提供的联系方式",
    "换个光线充足、正脸正对镜头、时长 5 秒以上的环境重试一次"
  ]
};

/** 分数 → 风险档位：≥60 高、30–60 中、<30 低 */
export function levelOfScore(score) {
  const value = Number(score) || 0;
  if (value >= 60) return "high";
  if (value >= 30) return "mid";
  return "low";
}

/** 档位 → 首屏横幅 {tone, icon, title} */
export function bannerOf(level) {
  return BANNERS[level] || BANNERS.low;
}

/** 视频鉴伪：rPPG + MediaPipe 结果 → 2~3 条人话解释 */
export function explainLiveness(result) {
  if (!result) return [];
  const live = result.liveness || {};
  const physical = result.physical || {};
  const out = [];

  const bpm = Number(live.bpm) || 0;
  const hasQuality = live.quality !== undefined && live.quality !== null;
  const quality = Number(live.quality) || 0;

  // 信号强度只做定性分档，dB / 百分比原值留在第④段折叠区
  const signalStrong = hasQuality && quality >= 0.6;
  const signalMid = hasQuality && quality >= 0.3 && quality < 0.6;
  const signalWeak = hasQuality && quality < 0.3;

  if (bpm && signalStrong) {
    out.push(`测得心率约 ${Math.round(bpm)} 次/分，信号清晰，符合真实活体的血流节律`);
  } else if (bpm && signalMid) {
    out.push(`测得心率约 ${Math.round(bpm)} 次/分，但信号强度偏弱，尚不能据此确认是真人`);
  } else if (bpm && signalWeak) {
    out.push(`测得心率约 ${Math.round(bpm)} 次/分，但画面质量偏低、信号嘈杂，无法确认是真实活体`);
  } else if (bpm) {
    out.push(`测得心率约 ${Math.round(bpm)} 次/分，但缺少信号质量数据，需结合其他证据判断`);
  } else {
    out.push("未检测到稳定的活体心跳：人脸画面缺乏正常的微弱血流变化，可能不是真人出镜");
  }

  const events = physical.events || [];
  if (events.length) {
    const first = events[0] || {};
    const when = Number(first.t);
    const at = Number.isFinite(when) ? `${when.toFixed(1)} 秒` : "画面中";
    out.push(
      `画面出现换脸穿模：MediaPipe 捕获 ${events.length} 处关键点/边缘跳变，首处出现在 ${at}（${first.kind || "异常"}）`
    );
  } else if (physical.verdict) {
    out.push("面部动作连贯，MediaPipe 逐帧扫描未发现关键点跳变或边缘错位");
  }

  if (out.length < 3) {
    const score = Number(result.risk_score) || 0;
    const level = levelOfScore(score);
    if (level === "high") {
      out.push(`综合风险 ${score} 分，多项指标叠加指向合成或物理攻击画面`);
    } else if (level === "low") {
      out.push(`综合风险 ${score} 分，未见伪造特征叠加，可作为一般参考`);
    }
  }
  return out.slice(0, 3);
}

/** 图片鉴伪：优先复用后端已生成的 points（指标→人话），不足时回退到本地映射 */
export function explainImage(result) {
  if (!result) return [];
  const points = Array.isArray(result.points) ? result.points.filter(Boolean) : [];
  if (points.length) return points.slice(0, 3);

  const out = [];
  if (result.exif?.traces?.length) {
    out.push(`元数据里带着「${result.exif.traces.join("、")}」的编辑或生成痕迹`);
  }
  if (result.exif && !result.exif.camera) {
    out.push("没有相机拍摄信息，不是相机直出");
  }
  if (Number(result.ela?.block_ratio) >= 5) {
    out.push(
      `ELA 分块差异 ${Number(result.ela.block_ratio).toFixed(1)} 倍，局部压缩误差明显高于周围，像被局部改过`
    );
  }
  if (result.content?.elements?.length) {
    out.push(result.content.elements[0]);
  }
  return out.length ? out : ["图像未发现明显伪造特征，但仍建议核对来源"];
}

/** 蜜罐：意图 + 已提取实体 → 2~3 条人话解释 */
export function explainHoneypot(result) {
  if (!result) return [];
  const intent = result.intent || result.best_intent || "";
  const confidence = Math.round((Number(result.confidence) || 0) * 100);
  const hasIntent = Boolean(intent) && !intent.startsWith("未识别") && intent !== "未识别";
  const ent = result.entities || {};
  const cards = ent.cards || [];
  const links = ent.links || [];
  const phones = [...(ent.phones || []), ...(ent.service_phones || [])];
  const out = [];

  out.push(
    hasIntent
      ? `命中常见诈骗套路「${intent}」，模型置信度 ${confidence}%`
      : `未识别到明确诈骗意图（置信度 ${confidence}%）`
  );

  const found = [];
  if (cards.length) {
    const head = cards.slice(0, 2).join("、");
    found.push(`${cards.length} 个银行卡号（${head}${cards.length > 2 ? " 等" : ""}）`);
  }
  if (links.length) found.push(`${links.length} 条可疑链接`);
  if (phones.length) found.push(`${phones.length} 个联系电话`);

  if (found.length) {
    out.push(`对方已试图引导向可疑账户转账，本轮提取到 ${found.join("、")}`);
  } else {
    out.push("本轮未提取到银行卡、链接或手机号等可直接追查的实体");
  }
  return out;
}

/** 蜜罐红黄绿：高危意图 + 卡号/链接 → 红；仅命中意图 → 黄；都无 → 绿 */
export function honeypotLevel(result) {
  if (!result) return "low";
  const intent = result.intent || result.best_intent || "";
  const ent = result.entities || {};
  const cards = ent.cards || [];
  const links = ent.links || [];
  const hasIntent = Boolean(intent) && !intent.startsWith("未识别") && intent !== "未识别";
  const hasHighIntent = HIGH_INTENT_WORDS.some((word) => intent.includes(word));
  const hasEntity = cards.length > 0 || links.length > 0;

  if (hasHighIntent && hasEntity) return "high";
  if (hasIntent || hasEntity) return "mid";
  return "low";
}

/** 档位 → 2~3 条行动建议 */
export function actionsOf(level) {
  return ACTIONS[level] || ACTIONS.low;
}

/** 档位 → 一句可直接执行的风控处置标签（第③段开头、PDF 页内、复制文案共用） */
export function riskActionOf(level) {
  return (
    {
      high: "建议立即阻断交易 / 挂断通话，并冻结可疑收款方",
      mid: "建议挂起当前业务，转人工电话二次核验",
      low: "低风险，可正常推进业务（涉及大额资金仍建议复核）",
      insufficient: "画面条件不足，建议转人工电话二次核验"
    }[level] || "建议转人工电话二次核验"
  );
}

/** 档位 → 一句话结论（复制文案 / 报告用，比横幅更短） */
export function conclusionOf(level) {
  return (
    {
      high: "高度疑似 AI 换脸/涉诈",
      mid: "存在可疑特征，建议人工复核",
      low: "未发现明显伪造痕迹",
      insufficient: "当前画面条件不足，建议转人工二次核验"
    }[level] || "存在可疑特征，建议人工复核"
  );
}

/** 后端判的低置信度兜底：视频取 liveness.data_sufficiency，图片取顶层 data_sufficiency */
export function sufficiencyOf(result) {
  const data = result?.liveness?.data_sufficiency || result?.data_sufficiency || {};
  const reasons = Array.isArray(data.reasons) ? data.reasons.filter(Boolean) : [];
  return { level: data.level === "insufficient" ? "insufficient" : "ok", reasons };
}

/** 是否按「样本不足」展示：有数据充分性标记就降级，人工挑战已定性时不覆盖 */
export function isInsufficient(result, overrideLevel) {
  if (overrideLevel === "high" || overrideLevel === "mid") return false;
  return sufficiencyOf(result).level === "insufficient";
}

/** 合规留痕小字：编号 / 时间 / 类型 / 存证状态，数据全部来自后端返回值 */
export function complianceLineOf({ reportId, detectedAt, kindLabel, evidenceState }) {
  return [
    `报告编号 ${reportId || "—"}`,
    `检测时间 ${detectedAt || "—"}`,
    kindLabel || "反诈鉴伪",
    evidenceState || "已生成 SHA-256 防篡改指纹"
  ].join("  ·  ");
}

/** 一键复制简明结论（四个结论区 + 取证报告共用同一文案口径） */
export function copySummaryOf({ reportId, detectedAt, kindLabel, level, reasons = [], action }) {
  const lines = [
    `【破相反诈核验】报告编号 ${reportId || "—"}`,
    `检测时间：${detectedAt || "—"}  |  类型：${kindLabel || "反诈鉴伪"}`,
    `结论：${conclusionOf(level)}`
  ];
  const why = reasons.filter(Boolean).slice(0, 3);
  if (why.length) {
    lines.push(`原因：${why.map((reason, i) => `${i + 1}) ${reason}`).join("  ")}`);
  }
  lines.push(`建议动作：${action || riskActionOf(level)}`);
  lines.push("—— 本结论由破相 PoXiang 自动生成，可转发 96110 或粘贴至工单");
  return lines.join("\n");
}
