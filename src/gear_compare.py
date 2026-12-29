"""比较当前已装备与背包对照装备的自身伤害贡献。"""
from __future__ import annotations

from dataclasses import dataclass
import re

# 主属性每点提供的技能伤害比例。
MAIN_STAT_DAMAGE_PER_POINT = 0.001
# 百分比换算。
PERCENT_DIVISOR = 100.0
# 乘区与加伤区的基准值。
BUCKET_BASE = 1.0
# 背包贡献必须高于已装备才建议更换。
REPLACE_RATIO_MIN = 1.0
# 命中区间取平均时的除数。
HIT_RANGE_AVERAGE_DIVISOR = 2.0
# 输出变化百分比保留的小数位数。
OUTPUT_DELTA_DECIMALS = 1

_MAIN_STAT_PATTERN = re.compile(r"\+\s*([\d,]+)\s*点?(力量|智力|敏捷|意力)")
_HIT_RANGE_PATTERN = re.compile(r"每次命中伤害\D*([\d,]+)\s*[-–]\s*([\d,]+)")
_DPS_PATTERN = re.compile(r"([\d,]+)\s*每秒伤害")
_APS_PATTERN = re.compile(r"每秒攻击次数[^0-9]*([\d.]+)")
_PLUS_PERCENT_PATTERN = re.compile(r"^\+\s*([\d.]+)\s*%")
_X_PERCENT_PATTERN = re.compile(r"^[x×]\s*([\d.]+)\s*%")
_BRACKET_X_PATTERN = re.compile(r"([\d.]+)\s*%\s*\[x\]")
_ASPECT_PERCENT_PATTERN = re.compile(r"伤害提高\s*([\d.]+)\s*%")
_WEAPON_DAMAGE_PATTERN = re.compile(r"武器伤害")
_ATTACK_SPEED_PATTERN = re.compile(r"攻击速度")
_EMPTY_SOCKET_PATTERN = re.compile(r"空插槽")
_POWER_LINE_PATTERN = re.compile(r"已刻印|伤害提高|威能")
_SOCKET_BONUS_PATTERN = re.compile(r"^[x×+].*(增倍|伤害|抗性|护甲|生命|属性)")


@dataclass(frozen=True)
class GearPiece:
    """一件装备自身的伤害相关数值。"""

    name: str  # 装备名称
    hit_min: float  # 每次命中伤害下限
    hit_max: float  # 每次命中伤害上限
    attacks_per_second: float  # 每秒攻击次数
    main_stat: float  # 装备提供的主属性
    additive_damage: float  # 以 + 开头的伤害加成合计，小数
    front_multipliers: tuple  # 前乘区：暴击、易伤、元素等 x% 增倍，小数
    back_multipliers: tuple  # 后乘区：威能、嬗变等数字后带 [x] 的倍增，小数
    raw_lines: tuple  # 原始词缀行


@dataclass(frozen=True)
class GearCompareAdvice:
    """两件装备对比后的更换建议。"""

    equipped_score: float  # 已装备自身贡献
    bag_score: float  # 背包对照装备自身贡献
    recommend_replace: bool  # 是否建议更换
    output_delta_ratio: float  # 背包相对已装备的输出变化比例，正数为提升
    reason: str  # 建议说明


def parse_number(text):
    """去掉千分位后转成浮点数。"""
    return float(str(text or "0").replace(",", ""))


def normalize_ocr_line(line):
    """把 OCR 常见符号误差收成解析器可识别的文本。"""
    text = str(line or "").strip()
    if not text:
        return ""
    replacements = (
        ("×", "x"),
        ("Ｘ", "x"),
        ("ｘ", "x"),
        ("［", "["),
        ("］", "]"),
        ("％", "%"),
        ("＋", "+"),
    )
    for source, target in replacements:
        text = text.replace(source, target)
    return text


def parse_gear_piece(name, lines):
    """从装备面板文本行解析一件装备的自身贡献字段。"""
    hit_min = 0.0
    hit_max = 0.0
    attacks_per_second = 0.0
    main_stat = 0.0
    additive_damage = 0.0
    front_multipliers = []
    back_multipliers = []
    cleaned = tuple(
        normalize_ocr_line(line) for line in lines or () if normalize_ocr_line(line)
    )
    in_socket_section = False
    power_seen = False
    for line in cleaned:
        if _EMPTY_SOCKET_PATTERN.search(line):
            in_socket_section = True
            continue
        if _POWER_LINE_PATTERN.search(line):
            power_seen = True
        if in_socket_section or (power_seen and _SOCKET_BONUS_PATTERN.search(line)):
            in_socket_section = True
            continue
        hit = _HIT_RANGE_PATTERN.search(line)
        if hit:
            hit_min = parse_number(hit.group(1))
            hit_max = parse_number(hit.group(2))
            continue
        aps = _APS_PATTERN.search(line)
        if aps:
            attacks_per_second = parse_number(aps.group(1))
            continue
        stat = _MAIN_STAT_PATTERN.search(line)
        if stat:
            main_stat += parse_number(stat.group(1))
            continue
        if _WEAPON_DAMAGE_PATTERN.search(line) or _ATTACK_SPEED_PATTERN.search(line):
            continue
        bracket = _BRACKET_X_PATTERN.search(line)
        if bracket:
            back_multipliers.append(parse_number(bracket.group(1)) / PERCENT_DIVISOR)
            continue
        x_percent = _X_PERCENT_PATTERN.search(line)
        if x_percent:
            front_multipliers.append(parse_number(x_percent.group(1)) / PERCENT_DIVISOR)
            continue
        plus_percent = _PLUS_PERCENT_PATTERN.search(line)
        if plus_percent and "伤害" in line:
            additive_damage += parse_number(plus_percent.group(1)) / PERCENT_DIVISOR
            continue
        aspect = _ASPECT_PERCENT_PATTERN.search(line)
        if aspect:
            back_multipliers.append(parse_number(aspect.group(1)) / PERCENT_DIVISOR)
    if hit_min <= 0.0 and hit_max <= 0.0:
        dps_line = next((line for line in cleaned if _DPS_PATTERN.search(line)), "")
        dps_match = _DPS_PATTERN.search(dps_line)
        if dps_match and attacks_per_second > 0.0:
            average = parse_number(dps_match.group(1)) / attacks_per_second
            hit_min = average
            hit_max = average
    return GearPiece(
        name=str(name or "").strip(),
        hit_min=hit_min,
        hit_max=hit_max,
        attacks_per_second=attacks_per_second,
        main_stat=main_stat,
        additive_damage=additive_damage,
        front_multipliers=tuple(front_multipliers),
        back_multipliers=tuple(back_multipliers),
        raw_lines=cleaned,
    )


def _bucket_product(values):
    """把同一乘区里的百分比倍增连乘。"""
    product = BUCKET_BASE
    for value in values or ():
        product *= BUCKET_BASE + value
    return product


def gear_contribution(piece):
    """按武器伤害、攻速、主属性、加伤区、前乘区和后乘区计算单件装备自身贡献。"""
    if not isinstance(piece, GearPiece):
        return 0.0
    hit_avg = (piece.hit_min + piece.hit_max) / HIT_RANGE_AVERAGE_DIVISOR
    aps = piece.attacks_per_second if piece.attacks_per_second > 0.0 else BUCKET_BASE
    main_stat = BUCKET_BASE + piece.main_stat * MAIN_STAT_DAMAGE_PER_POINT
    additive = BUCKET_BASE + piece.additive_damage
    front = _bucket_product(piece.front_multipliers)
    back = _bucket_product(piece.back_multipliers)
    return hit_avg * aps * main_stat * additive * front * back


def output_delta_ratio(equipped_score, bag_score):
    """计算背包相对已装备的输出变化比例。"""
    if equipped_score <= 0.0:
        return 0.0
    return bag_score / equipped_score - BUCKET_BASE


def format_output_delta(delta_ratio, english=False):
    """把输出变化比例格式化成提升或减少百分比。"""
    percent = abs(delta_ratio) * PERCENT_DIVISOR
    shown = f"{percent:.{OUTPUT_DELTA_DECIMALS}f}%"
    if delta_ratio > 0.0:
        return f"Increase {shown}" if english else f"提升 {shown}"
    if delta_ratio < 0.0:
        return f"Decrease {shown}" if english else f"减少 {shown}"
    return "No change" if english else "输出持平"


def compare_gear(equipped, bag):
    """只比较两件装备自身贡献，条件威能默认按生效计入，镶嵌加成不计入。"""
    equipped_score = gear_contribution(equipped)
    bag_score = gear_contribution(bag)
    recommend = bag_score > equipped_score * REPLACE_RATIO_MIN
    delta_ratio = output_delta_ratio(equipped_score, bag_score)
    delta_text = format_output_delta(delta_ratio)
    if recommend:
        reason = f"建议更换：背包装备自身伤害贡献更高，{delta_text}"
    else:
        reason = f"不建议更换：已装备自身伤害贡献不低于背包，{delta_text}"
    return GearCompareAdvice(
        equipped_score=equipped_score,
        bag_score=bag_score,
        recommend_replace=recommend,
        output_delta_ratio=delta_ratio,
        reason=reason,
    )
