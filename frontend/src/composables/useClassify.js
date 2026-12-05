const RULES = [
  ["屏幕共享与远程控制", ["屏幕共享", "共享屏幕", "远程控制", "会议软件", "投屏"]],
  ["冒充公检法", ["公安", "警察", "公检法", "检察院", "法院", "经侦", "安全账户", "涉案", "通缉令", "取保"]],
  ["AI换脸与拟声冒充", ["换脸", "拟声", "AI", "数字人", "合成", "视频会议", "克隆"]],
  ["冒充老板与财务转账", ["老板", "领导", "财务", "CEO", "高管", "董事长", "保证金", "付款"]],
  ["冒充客服退款与理赔", ["客服", "退款", "理赔", "快递", "订单", "赔付"]],
  ["刷单返利与兼职", ["刷单", "返利", "兼职", "垫付", "任务"]],
  ["杀猪盘与虚假投资", ["投资", "杀猪盘", "理财", "裸聊", "相亲", "博彩", "收益"]],
  ["验证码与账户盗刷", ["验证码", "盗刷", "短信", "密码"]],
  ["贷款征信与校园贷", ["贷款", "征信", "校园贷", "额度"]],
  ["熟人借钱与换号诈骗", ["熟人", "亲友", "子女", "爸妈", "借钱", "换号", "战友", "同学", "住院", "手术"]]
];

const STOP = new Set(["视频", "诈骗", "案例", "最新", "对方", "我们", "这个", "那个", "然后", "现在", "已经"]);
const DEFAULT_CATEGORY = "AI换脸与拟声冒充";

export function isDirty(value) {
  const v = (value || "").trim();
  return !v || v === "未分类" || v === "未识别" || v === "uncategorized" || v === "其他" || v.startsWith("未识别") || v.startsWith("未分类");
}

export function inferCategory(text) {
  const hay = (text || "").toLowerCase();
  for (const [category, words] of RULES) {
    if (words.some((w) => hay.includes(w.toLowerCase()))) return category;
  }
  if (["转账", "打款", "汇款", "银行卡", "卡号"].some((w) => hay.includes(w))) return "冒充老板与财务转账";
  if (["视频", "人脸", "直播", "镜头"].some((w) => hay.includes(w))) return "AI换脸与拟声冒充";
  return DEFAULT_CATEGORY;
}

export function buildKeywords(text, category, limit = 5) {
  const hay = (text || "").toLowerCase();
  const picked = [];
  for (const [name, words] of RULES) {
    if (name !== category) continue;
    for (const word of words) {
      if (hay.includes(word.toLowerCase()) && !picked.includes(word)) picked.push(word);
    }
  }
  const tokens = (text || "").match(/[\u4e00-\u9fa5]{2,6}/g) || [];
  for (const token of tokens) {
    if (picked.length >= limit) break;
    if (STOP.has(token) || picked.includes(token)) continue;
    picked.push(token);
  }
  for (const fallback of [category, "视频诈骗", "转账"]) {
    if (picked.length >= 3) break;
    if (!picked.includes(fallback)) picked.push(fallback);
  }
  return picked.slice(0, limit);
}

export function buildScene(text, category) {
  const keywords = buildKeywords(text, category, 2);
  return `${category}：${keywords[0] || "新变种"}（会话提取）`;
}
