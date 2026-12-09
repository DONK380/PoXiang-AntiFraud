"""校验 data/antifraud_kb.json：字段完整性、规模、ID / 话术去重、分类与风险等级。

在 CI 中作为准入检查运行：
    python scripts/validate_kb.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KB_PATH = ROOT / "data" / "antifraud_kb.json"
REQUIRED = {"id", "category", "scene", "scam_script", "risk_level", "counter_strategy", "keywords"}
RISK_LEVELS = {"high", "medium", "low"}
MIN_ENTRIES = 100
MIN_SCRIPT_LEN = 20
MIN_COUNTER_LEN = 15
EXPECTED_CATEGORIES = {
    "AI换脸与拟声冒充",
    "冒充老板与财务转账",
    "熟人借钱与换号诈骗",
    "冒充公检法",
    "屏幕共享与远程控制",
    "杀猪盘与虚假投资",
    "刷单返利与兼职",
    "冒充客服退款与理赔",
    "验证码与账户盗刷",
    "贷款征信与校园贷",
}


def main() -> int:
    if not KB_PATH.exists():
        print("::error::找不到知识库文件：{}".format(KB_PATH))
        return 1

    try:
        payload = json.loads(KB_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print("::error::JSON 解析失败：{}".format(exc))
        return 1

    entries = payload.get("entries") or []
    errors = []
    warnings = []

    if len(entries) < MIN_ENTRIES:
        errors.append("条目数 {} 少于下限 {}".format(len(entries), MIN_ENTRIES))

    ids, scripts = set(), set()
    scenes = {}       # scene -> 出现次数（用于识别变体异常）
    categories = {}   # category -> 条目数

    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            errors.append("第 {} 条不是对象（实际类型：{}）".format(index + 1, type(entry).__name__))
            continue
        where = "第 {} 条({})".format(index + 1, entry.get("id", "无 id"))

        missing = REQUIRED - set(entry)
        if missing:
            errors.append("{} 缺少字段：{}".format(where, ", ".join(sorted(missing))))
            continue

        eid = entry["id"]
        if eid in ids:
            errors.append("{} id 重复".format(where))
        ids.add(eid)

        if entry["risk_level"] not in RISK_LEVELS:
            errors.append("{} risk_level 非法：{}".format(where, entry["risk_level"]))

        script = entry["scam_script"]
        if len(script) < MIN_SCRIPT_LEN:
            errors.append("{} 话术过短（{} 字）".format(where, len(script)))
        if script in scripts:
            errors.append("{} 话术重复".format(where))
        scripts.add(script)

        scene = entry["scene"]
        if not scene:
            errors.append("{} scene 为空".format(where))
        scenes[scene] = scenes.get(scene, 0) + 1

        if len(entry["counter_strategy"]) < MIN_COUNTER_LEN:
            errors.append("{} 反制策略过短".format(where))

        keywords = entry["keywords"]
        if not isinstance(keywords, list) or not keywords:
            errors.append("{} keywords 必须是非空数组".format(where))
        elif len(keywords) > 8:
            warnings.append("{} keywords 超过 8 个".format(where))

        categories[entry["category"]] = categories.get(entry["category"], 0) + 1

    missing_categories = EXPECTED_CATEGORIES - set(categories)
    if missing_categories:
        errors.append("缺少分类：{}".format("、".join(sorted(missing_categories))))

    # 同一 scene 出现多次 = 同一篇文章被重复入库（标题+正文 vs 纯正文会绕过 content_hash）
    duplicated_scenes = {scene: count for scene, count in scenes.items() if count > 1}
    for scene, count in sorted(duplicated_scenes.items()):
        errors.append("场景重复 {} 次：{}".format(count, scene))

    # 同一场景通常对应 4 个渠道变体，超过 4 条说明话术重复度异常
    for scene, count in scenes.items():
        if count > 4:
            warnings.append("场景「{}」重复 {} 条，疑似变体过多".format(scene, count))

    print("知识库路径：{}".format(KB_PATH))
    print("条目总数：{}".format(len(entries)))
    print("分类分布：")
    for name, count in sorted(categories.items(), key=lambda kv: -kv[1]):
        print("  - {:<16} {}".format(name, count))
    for item in warnings[:5]:
        print("::warning::{}".format(item))

    if errors:
        for item in errors[:20]:
            print("::error::{}".format(item))
        print("校验失败：{} 个问题".format(len(errors)))
        return 1

    print("校验通过：{} 条，{} 类，无重复。".format(len(entries), len(categories)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
