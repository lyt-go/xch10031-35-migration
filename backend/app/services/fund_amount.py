"""经费存量金额原文归一化。

存量台账里金额以「元」「万元」和备注文字并存，本模块只负责把格式明确的
金额原文归一为整数元；对含预估文字、币种不清、金额范围等不可直接支付的
文字给出审核标记，绝不产出可支付金额。

规则要点：
- ``3万元`` 与 ``30000元`` / ``30,000元`` 归一为同一个整数 ``30000``；
- 结构化数字（预算金额等数值字段）按系统本位币「元」处理；
- 同一原文里出现多个一致写法（如 ``3万元（30000元）``）仍判为明确；
  多个不一致金额则转审核；
- 含预估/约算标记、范围、外币或币种待定、无法解析、归一后非整数元等
  情形一律返回 ``review``，由审核员复核后手工确认整数金额。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import re
from typing import Any

# 问题码同时作为接口里的 issues，前端据此展示复核原因。
ISSUE_ESTIMATE = "ESTIMATE_MARKER"        # 标注预估/约算
ISSUE_RANGE = "AMOUNT_RANGE"              # 含金额范围
ISSUE_CURRENCY = "CURRENCY_UNCLEAR"       # 币种不清/非人民币/单位含糊
ISSUE_UNPARSEABLE = "UNPARSEABLE_AMOUNT"  # 无法识别金额
ISSUE_FRACTION = "NON_INTEGER_YUAN"       # 归一后不是整数元
ISSUE_MULTIPLE = "MULTIPLE_AMOUNTS"       # 同文多个不一致金额
ISSUE_NEGATIVE = "NEGATIVE_AMOUNT"        # 负数金额
ISSUE_MISSING = "MISSING_AMOUNT"          # 金额为空

ISSUE_LABELS: dict[str, str] = {
    ISSUE_ESTIMATE: "含预估/约算文字，不能直接作为结算金额",
    ISSUE_RANGE: "含金额范围，需审核确定具体结算值",
    ISSUE_CURRENCY: "币种不清或非人民币口径，需审核确认币种与换算",
    ISSUE_UNPARSEABLE: "无法识别金额原文，需人工核对",
    ISSUE_FRACTION: "按万元换算后含角分，需确认整数元口径",
    ISSUE_MULTIPLE: "同一条原文存在多个不一致金额，需审核",
    ISSUE_NEGATIVE: "金额为负数，需审核",
    ISSUE_MISSING: "缺少金额内容",
}

# 预估类措辞（“估”字同时覆盖 预估/估算/估计/暂估）。
ESTIMATE_MARKERS = (
    "预估", "预计", "估算", "估计", "估", "约", "大概", "大约",
    "左右", "上下", "暂估", "暂定", "初步", "拟", "待核", "毛估",
)

# 明确表示币种尚未确定的措辞。
CURRENCY_UNCLEAR_MARKERS = (
    "币种不明", "币别不明", "币种不清", "币别不清", "币种待定", "币别待定",
    "币种待确认", "币别待确认", "币种未定", "币别未定", "货币不明",
    "币值不明", "币种未明", "币别未明", "币种待核",
)

# 外币符号/名称：在国内经费台账里出现时不能直接按人民币元支付。
# 裸 ``$`` 同时可能是美元或其他货币，按币种不清转审核。
FOREIGN_CURRENCY_RE = re.compile(
    r"(US\$|US\s* Dollars?|USD|美元|美金|EUR|欧元|EURO|€|"
    r"港币|港元|HKD|HK\$|日元|JPY|円|英镑|GBP|£|澳元|AUD|加元|CAD|新币|SGD|\$)",
    re.IGNORECASE,
)

# 口语化、单位含糊的写法，如 3w / 3W / 5k。
SLANG_UNIT_RE = re.compile(r"\d(?:\.\d+)?\s*[wWkK](?![a-zA-Z])")

# 金额范围：数字（可带万元/元单位）+ 连接符 + 数字。
RANGE_RE = re.compile(
    r"(?P<a>[0-9０-９]+(?:[.,][0-9]+)?|[零〇一二两三四五六七八九十百千万]+)"
    r"\s*(?:万元|万圆|万|元整|元|圆|块)?\s*"
    r"(?P<sep>[-–—~～至到])\s*"
    r"(?P<b>[0-9０-９]+(?:[.,][0-9]+)?|[零〇一二两三四五六七八九十百千万]+)"
    r"\s*(?:万元|万圆|万|元整|元|圆|块)?"
)

# 阿拉伯数字金额 + 可选单位（长单位放在前面，避免被短单位抢先匹配）。
ARABIC_AMOUNT_RE = re.compile(
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s*(?P<unit>万元整|万元|万圆|万|人民币元|人民币|元整|元|圆|块|RMB|CNY)?"
)

CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
CN_SMALL_UNITS = {"十": 10, "百": 100, "千": 1000}
CN_BIG_UNITS = {"万": 10_000, "亿": 100_000_000}


def chinese_numeral_to_int(text: str) -> int | None:
    """把 ``三万`` / ``叁万`` / ``三千二百`` 之类中文数字转成整数。"""
    if not text:
        return None
    total = 0
    section = 0
    digit: int | None = None
    for ch in text:
        if ch in CN_DIGITS or ch in {"叁": 3, "肆": 4, "伍": 5, "陆": 6,
                                    "柒": 7, "捌": 8, "玖": 9, "拾": 10,
                                    "佰": 100, "仟": 1000, "萬": 10_000}:
            if ch in {"叁": 3, "肆": 4, "伍": 5, "陆": 6, "柒": 7,
                      "捌": 8, "玖": 9}:
                digit = ch and {"叁": 3, "肆": 4, "伍": 5, "陆": 6,
                                "柒": 7, "捌": 8, "玖": 9}[ch]
            elif ch == "拾":
                section += (digit if digit is not None else 1) * 10
                digit = None
            elif ch == "佰":
                section += (digit if digit is not None else 1) * 100
                digit = None
            elif ch == "仟":
                section += (digit if digit is not None else 1) * 1000
                digit = None
            elif ch == "萬":
                section += digit or 0
                total += section * 10_000
                section = 0
                digit = None
            else:
                digit = CN_DIGITS[ch]
        elif ch in CN_SMALL_UNITS:
            section += (digit if digit is not None else 1) * CN_SMALL_UNITS[ch]
            digit = None
        elif ch in CN_BIG_UNITS:
            section += digit or 0
            total += section * CN_BIG_UNITS[ch]
            section = 0
            digit = None
        else:
            return None
    if digit is not None:
        section += digit
    total += section
    return total if total > 0 else None


@dataclass
class AmountExpression:
    """原文中识别出的一个金额写法及其换算结果。"""

    raw: str
    number_text: str
    unit: str | None
    yuan: Decimal
    amount_yuan: int | None  # 仅当换算后为整数元时才有值

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "number_text": self.number_text,
            "unit": self.unit or "元（默认）",
            "yuan": str(self.yuan),
            "amount_yuan": self.amount_yuan,
        }


@dataclass
class AmountDecision:
    """金额原文的归一化结论。

    ``status == "exact"`` 时 ``amount_yuan`` 一定是可直接核销的整数元；
    ``status == "review"`` 时 ``amount_yuan`` 为 None，只能进审核队列。
    """

    raw: str
    status: str
    amount_yuan: int | None = None
    normalized_text: str | None = None
    unit: str | None = None
    issues: list[str] = field(default_factory=list)
    issue_labels: list[str] = field(default_factory=list)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "status": self.status,
            "amount_yuan": self.amount_yuan,
            "normalized_text": self.normalized_text,
            "unit": self.unit,
            "issues": self.issues,
            "issue_labels": self.issue_labels,
            "candidates": self.candidates,
            "reason": self.reason,
            "payable": self.status == "exact" and self.amount_yuan is not None,
        }


def _to_decimal_number(number_text: str) -> Decimal | None:
    cleaned = number_text.replace(",", "").replace("，", "").strip()
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def _convert(number: Decimal, unit: str | None) -> Decimal:
    if unit in ("万元", "万圆", "万", "萬"):
        return number * Decimal(10_000)
    # 元 / 圆 / 块 / 人民币 / RMB / CNY 以及无单位的纯数字，本位币均为元。
    return number


def _build_expression(match: re.Match[str]) -> AmountExpression | None:
    number_text = match.group("num")
    unit = match.group("unit")
    number = _to_decimal_number(number_text)
    if number is None:
        return None
    yuan = _convert(number, unit)
    amount_yuan = int(yuan) if yuan == yuan.to_integral_value() else None
    return AmountExpression(
        raw=match.group(0).strip(),
        number_text=number_text,
        unit=unit,
        yuan=yuan,
        amount_yuan=amount_yuan,
    )


def extract_expressions(text: str) -> list[AmountExpression]:
    """提取原文里全部明确的数字金额写法（阿拉伯数字为主，中文数字兜底）。"""
    expressions: list[AmountExpression] = []
    for match in ARABIC_AMOUNT_RE.finditer(text):
        expr = _build_expression(match)
        if expr is not None:
            expressions.append(expr)

    # 阿拉伯数字未命中时，尝试整段中文数字（如“叁万元整”，含大写财务数字）。
    if not expressions:
        cn_pattern = (
            r"[零〇一二两三四五六七八九"
            r"叁肆伍陆柒捌玖拾佰仟萬万亿]+"
            r"(?:万元整|万元|万圆|万|元整|元|圆|块)?"
        )
        cn_match = re.search(cn_pattern, text)
        if cn_match:
            cn_text = cn_match.group(0)
            unit = None
            for suffix in ("万元整", "万元", "万圆", "万", "元整", "元", "圆", "块"):
                if cn_text.endswith(suffix):
                    unit = suffix
                    cn_num_text = cn_text[: -len(suffix)]
                    break
            else:
                cn_num_text = cn_text
            value = chinese_numeral_to_int(cn_num_text)
            if value is not None:
                yuan = _convert(Decimal(value), unit)
                expressions.append(
                    AmountExpression(
                        raw=cn_text,
                        number_text=cn_num_text,
                        unit=unit,
                        yuan=yuan,
                        amount_yuan=int(yuan),
                    )
                )
    return expressions


def _structured_decision(value: int | float | Decimal) -> AmountDecision:
    if isinstance(value, bool):
        value = int(value)
    number = Decimal(str(value))
    raw = str(value)
    if number < 0:
        return AmountDecision(
            raw=raw, status="review", issues=[ISSUE_NEGATIVE],
            issue_labels=[ISSUE_LABELS[ISSUE_NEGATIVE]],
            reason=ISSUE_LABELS[ISSUE_NEGATIVE],
        )
    if number != number.to_integral_value():
        return AmountDecision(
            raw=raw, status="review", issues=[ISSUE_FRACTION],
            issue_labels=[ISSUE_LABELS[ISSUE_FRACTION]],
            candidates=[{"yuan": str(number)}],
            reason=ISSUE_LABELS[ISSUE_FRACTION],
        )
    amount = int(number)
    return AmountDecision(
        raw=raw, status="exact", amount_yuan=amount, unit="元",
        normalized_text=f"{amount}元",
        reason="结构化金额字段，按整数元归一",
    )


def _is_date_or_code_range(match: re.Match[str]) -> bool:
    """识别 ``2026-09`` / ``2026-03`` 这类年月或编号片段，避免误判为金额范围。

    金额范围的右端点通常不会是带前导零的一两位数字，且真实范围一般带
    元/万元单位或两端都是完整金额。
    """
    a = match.group("a")
    b = match.group("b")
    sep = match.group("sep")
    if sep not in ("-", "–", "—"):
        return False
    if re.fullmatch(r"(19|20)\d{2}", a) and re.fullmatch(r"0?[1-9]|1[0-2]", b):
        return True
    # 形如 JJ-2026-03 中从 2026 开始的片段已被上面覆盖；再排除编号式
    # “4位数字-1~2位带前导零数字”。
    if re.fullmatch(r"\d{4}", a) and re.fullmatch(r"0\d", b):
        return True
    return False


def has_amount_range(text: str) -> bool:
    """原文是否包含真正的金额范围（排除日期/编号里的连字符）。"""
    return any(not _is_date_or_code_range(m) for m in RANGE_RE.finditer(text))


def parse_amount(value: Any) -> AmountDecision:
    """把任意金额原文/数值归一为 :class:`AmountDecision`。"""
    if value is None:
        return AmountDecision(
            raw="", status="review", issues=[ISSUE_MISSING],
            issue_labels=[ISSUE_LABELS[ISSUE_MISSING]],
            reason=ISSUE_LABELS[ISSUE_MISSING],
        )
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return _structured_decision(value)

    raw = str(value).strip()
    if not raw:
        return AmountDecision(
            raw=raw, status="review", issues=[ISSUE_MISSING],
            issue_labels=[ISSUE_LABELS[ISSUE_MISSING]],
            reason=ISSUE_LABELS[ISSUE_MISSING],
        )

    issues: list[str] = []
    if has_amount_range(raw):
        issues.append(ISSUE_RANGE)
    if any(marker in raw for marker in ESTIMATE_MARKERS):
        issues.append(ISSUE_ESTIMATE)
    if (
        FOREIGN_CURRENCY_RE.search(raw)
        or any(marker in raw for marker in CURRENCY_UNCLEAR_MARKERS)
        or SLANG_UNIT_RE.search(raw)
    ):
        issues.append(ISSUE_CURRENCY)

    expressions = extract_expressions(raw)
    candidates = [expr.to_dict() for expr in expressions]

    if not expressions:
        issues.append(ISSUE_UNPARSEABLE)
        return _review(raw, issues, candidates, reason_parts=None)

    # 换算后含非整数元（如 1.23456 万元 = 12345.6 元）。
    if any(expr.amount_yuan is None for expr in expressions):
        issues.append(ISSUE_FRACTION)

    integral_values = {expr.amount_yuan for expr in expressions if expr.amount_yuan is not None}
    # 范围文本的两个端点本来就不同，已由 AMOUNT_RANGE 覆盖，不再重复标记。
    if len(integral_values) > 1 and ISSUE_RANGE not in issues:
        issues.append(ISSUE_MULTIPLE)
    if any((expr.amount_yuan or 0) < 0 for expr in expressions):
        issues.append(ISSUE_NEGATIVE)

    if issues:
        return _review(raw, issues, candidates)

    amount = next(iter(integral_values)) if integral_values else None
    if amount is None:
        return _review(raw, issues + [ISSUE_UNPARSEABLE], candidates)

    primary_unit = expressions[0].unit or "元"
    return AmountDecision(
        raw=raw,
        status="exact",
        amount_yuan=amount,
        normalized_text=f"{amount}元",
        unit=primary_unit,
        candidates=candidates,
        reason=f"金额原文格式明确，按{primary_unit}口径归一为 {amount} 元（整数元）",
    )


def _review(
    raw: str,
    issues: list[str],
    candidates: list[dict[str, Any]],
    reason_parts: list[str] | None = None,
) -> AmountDecision:
    labels = [ISSUE_LABELS[code] for code in issues if code in ISSUE_LABELS]
    reason = "；".join(reason_parts or labels) or "金额需审核复核"
    return AmountDecision(
        raw=raw,
        status="review",
        amount_yuan=None,
        issues=issues,
        issue_labels=labels,
        candidates=candidates,
        reason=reason,
    )


def normalize_to_yuan_text(amount_yuan: int) -> str:
    """整数元的标准写法，用于回执与财务台账。"""
    return f"{int(amount_yuan)}元"


def amounts_equivalent(left: Any, right: Any) -> bool:
    """两个金额写法是否归一为同一整数元核销金额。"""
    a = parse_amount(left)
    b = parse_amount(right)
    return a.status == "exact" and b.status == "exact" and a.amount_yuan == b.amount_yuan
