"""构筑装备词缀短名，以及回火、精造标记。"""
import re

# D2Core 回火词缀 key 前缀。
AFFIX_TEMPER_PREFIX = "Tempered_"
# 去掉数值区间后残留的乘区标记。
AFFIX_MULT_MARK = "[x]"
# 倍增词缀开头的乘号，例如 x[13 - 25]% 或 x40%。
AFFIX_MULT_PREFIX_PATTERN = r"^[x×]\s*"
# 词缀描述里的区间，例如 [100 - 121]。
AFFIX_RANGE_PATTERN = r"[+\-]?\s*\[[^\]]*\]\s*%?"
# 开头没有方括号的数值，例如 +100、+35.0%。
AFFIX_LEADING_NUMBER_PATTERN = r"^[+\-]?\s*\d[\d,]*(?:\.\d+)?\s*%?\s*"
# 属性、抗性、伤害前的量词「点」；「点数」要保留。
AFFIX_POINT_UNIT_PATTERN = r"点(?!数)"
# 连续空白收成单个空格。
AFFIX_SPACE_PATTERN = r"\s{2,}"


def short_affix_name(text):
    """去掉数值、区间、乘号和属性前的「点」，只保留词缀短名。"""
    cleaned = re.sub(AFFIX_RANGE_PATTERN, "", str(text or ""))
    cleaned = cleaned.replace(AFFIX_MULT_MARK, "")
    cleaned = re.sub(AFFIX_MULT_PREFIX_PATTERN, "", cleaned)
    cleaned = re.sub(AFFIX_LEADING_NUMBER_PATTERN, "", cleaned)
    cleaned = re.sub(AFFIX_SPACE_PATTERN, " ", cleaned).strip()
    cleaned = re.sub(AFFIX_POINT_UNIT_PATTERN, "", cleaned)
    cleaned = re.sub(AFFIX_SPACE_PATTERN, " ", cleaned).strip()
    return cleaned


def is_tempered_affix(key="", tempered=False):
    """词缀库标记或 Tempered_ 前缀都视为回火。"""
    return bool(tempered) or str(key or "").startswith(AFFIX_TEMPER_PREFIX)


def affix_row(name, tempered=False, masterwork=False):
    """一条装备词缀：短名、是否回火、是否精造。"""
    return {
        "name": str(name or "").strip(),
        "tempered": bool(tempered),
        "masterwork": bool(masterwork),
    }


def ordered_affix_rows(rows):
    """普通词缀保持原顺序，回火词缀全部移到末尾。"""
    normal, tempered = [], []
    for row in rows or ():
        if not isinstance(row, dict) or not row.get("name"):
            continue
        (tempered if row.get("tempered") else normal).append(row)
    return tuple(normal + tempered)


def affix_names(rows):
    """抽出词缀短名，供原有核对逻辑继续使用。"""
    return tuple(row["name"] for row in ordered_affix_rows(rows))
