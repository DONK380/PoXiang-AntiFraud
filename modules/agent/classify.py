"""破相 PoXiang · 规则兜底分类器。

用于两处：
1. 蜜罐意图识别失败（返回「未识别」）时，按话术关键词给出可用的诈骗分类；
2. 知识飞轮一键填充 / 历史脏数据清理时，禁止出现「未识别」「未分类」。

纯规则实现，不依赖网络或大模型，保证离线可用。
"""

from __future__ import annotations

import re
from typing import List, Tuple

# 分类 → 关键词（顺序即优先级：越具体越靠前）
CATEGORY_RULES: List[Tuple[str, List[str]]] = [
    ("屏幕共享与远程控制", ["屏幕共享", "共享屏幕", "远程控制", "会议软件", "投屏", "腾讯会议"]),
    ("冒充公检法", ["公安", "警察", "公检法", "检察院", "法院", "经侦", "安全账户", "涉案", "通缉令", "取保"]),
    ("AI换脸与拟声冒充", ["换脸", "拟声", "AI", "数字人", "合成", "视频会议", "克隆"]),
    ("冒充老板与财务转账", ["老板", "领导", "财务", "CEO", "高管", "董事长", "转账", "付款", "保证金"]),
    ("冒充客服退款与理赔", ["客服", "退款", "理赔", "快递", "订单", "赔付"]),
    ("刷单返利与兼职", ["刷单", "返利", "兼职", "垫付", "任务"]),
    ("杀猪盘与虚假投资", ["投资", "杀猪盘", "理财", "裸聊", "相亲", "博彩", "收益"]),
    ("验证码与账户盗刷", ["验证码", "盗刷", "短信", "密码"]),
    ("贷款征信与校园贷", ["贷款", "征信", "校园贷", "额度"]),
    ("熟人借钱与换号诈骗", ["熟人", "亲友", "子女", "爸妈", "借钱", "换号", "战友", "同学", "住院", "手术"]),
]

DEFAULT_CATEGORY = "AI换脸与拟声冒充"
DIRTY_VALUES = {"", "未分类", "未识别", "uncategorized", "unknown", "其他"}

_CN = re.compile(r"[\u4e00-\u9fa5]{2,6}")
_STOP = {"视频", "诈骗", "案例", "最新", "对方", "我们", "这个", "那个", "然后", "现在", "已经"}


def is_dirty(text: str) -> bool:
    value = (text or "").strip()
    return value in DIRTY_VALUES or value.startswith("未识别") or value.startswith("未分类")


def infer_category(text: str) -> str:
    """按关键词给分类；全部不命中时按「转账 / 视频」等兜底。"""
    haystack = (text or "").lower()
    for category, words in CATEGORY_RULES:
        if any(word.lower() in haystack for word in words):
            return category
    if any(word in haystack for word in ["转账", "打款", "汇款", "银行卡", "卡号"]):
        return "冒充老板与财务转账"
    if any(word in haystack for word in ["视频", "人脸", "直播", "镜头"]):
        return "AI换脸与拟声冒充"
    return DEFAULT_CATEGORY


def infer_intent(text: str) -> str:
    """给蜜罐日志用的意图名（比分类更口语化）。"""
    category = infer_category(text)
    mapping = {
        "屏幕共享与远程控制": "冒充客服引导屏幕共享",
        "冒充公检法": "冒充公检法",
        "AI换脸与拟声冒充": "冒充熟人 / AI 换脸",
        "冒充老板与财务转账": "冒充老板要求转账",
        "冒充客服退款与理赔": "冒充客服退款",
        "刷单返利与兼职": "刷单返利",
        "杀猪盘与虚假投资": "虚假投资 / 杀猪盘",
        "验证码与账户盗刷": "验证码盗刷",
        "贷款征信与校园贷": "贷款征信",
        "熟人借钱与换号诈骗": "冒充亲友借钱",
    }
    return mapping.get(category, "冒充熟人 / AI 换脸")


def build_keywords(text: str, category: str, limit: int = 5) -> List[str]:
    """从话术里抽 3–5 个有效关键词，优先命中分类规则词。"""
    haystack = (text or "").lower()
    picked: List[str] = []
    for name, words in CATEGORY_RULES:
        if name != category:
            continue
        for word in words:
            if word.lower() in haystack and word not in picked:
                picked.append(word)
    for token in _CN.findall(text or ""):
        if len(picked) >= limit:
            break
        if token in _STOP or token in picked:
            continue
        picked.append(token)
    for fallback in [category, "视频诈骗", "转账"]:
        if len(picked) >= 3:
            break
        if fallback not in picked:
            picked.append(fallback)
    return picked[:limit]


def build_title(text: str, category: str) -> str:
    """生成专业标题，避免出现「未识别」。"""
    keywords = build_keywords(text, category, 3)
    head = keywords[0] if keywords else category
    return "{}类：{}（会话提取）".format(category, head)
