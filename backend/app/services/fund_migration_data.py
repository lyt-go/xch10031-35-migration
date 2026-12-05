"""经费存量迁移的数据源。

两类存量进入同一套归一化口径：

1. ``LEGACY_SETTLEMENT_VOUCHERS``：灾后恢复阶段已经签发的结算凭条
   （旧号、旧金额写法、旧签收结果随凭条归档），含北沟那张 3 万元旧凭条；
2. 通用台账里的金额字段：``fund_expend`` 的预算金额/已支出/余额，
   以及 ``rehab_plan`` 的投入资金（元与万元并存）。

本文件只提供数据与候选构造，不做任何写库或扣账。
"""
from __future__ import annotations

from typing import Any

# 本次迁移对应的灾后恢复阶段号：经费支出可据该阶段号查迁移与付款历史。
STAGE_NO = "RH-2026-09"
STAGE_LABEL = "2026年9月灾后恢复结算阶段"

# 已发恢复结算凭条台账（旧号兼容、签收结果归档）。
# parse 状态由 fund_amount 实时判定；这里保留原始口径，绝不覆盖旧原文。
LEGACY_SETTLEMENT_VOUCHERS: list[dict[str, Any]] = [
    {
        "source_key": "legacy_voucher:BG-JJ-2026-03",
        "kind": "voucher",
        "voucher_no": "BG-JJ-2026-03",
        "old_no": "北沟旧凭条第3号",
        "stage_no": STAGE_NO,
        "stage_label": STAGE_LABEL,
        "region": "北沟",
        "title": "北沟火场迹地补植与围栏恢复结算款",
        "raw_amount_text": "3万元",
        "fund_entry_id": 4,
        "rehab_id": 3,
        "issued_at": "2026-09-12",
        "issuer": "北沟恢复验收组",
        "remark": "北沟交给审核员的旧凭条；旧额按万元书写，正切换为整数元口径",
        "signoff": {
            "result": "已签收",
            "signed": True,
            "signed_by": "北沟村恢复验收组（陈护滩）",
            "signed_at": "2026-09-12",
            "old_signoff_no": "BG-QS-2026-09-03",
            "note": "旧号签收结果已随纸质凭条归档，迁移后按旧号可核对",
        },
    },
    {
        "source_key": "legacy_voucher:RH-JJ-2026-01",
        "kind": "voucher",
        "voucher_no": "RH-JJ-2026-01",
        "old_no": "恢复结算凭条01号",
        "stage_no": STAGE_NO,
        "stage_label": STAGE_LABEL,
        "region": "松岭东坡",
        "title": "松岭东坡迹地造林恢复首期结算",
        "raw_amount_text": "5万元",
        "fund_entry_id": 2,
        "rehab_id": 2,
        "issued_at": "2026-09-10",
        "issuer": "松岭林区恢复办",
        "remark": "与 rehab_plan#2 投入资金30万元方案对应的首期凭条",
        "signoff": {
            "result": "已签收",
            "signed": True,
            "signed_by": "松岭东坡村委会",
            "signed_at": "2026-09-11",
            "old_signoff_no": "SL-QS-2026-09-01",
            "note": "签收结果兼容旧号",
        },
    },
    {
        "source_key": "legacy_voucher:RH-JJ-2026-02",
        "kind": "voucher",
        "voucher_no": "RH-JJ-2026-02",
        "old_no": "恢复结算凭条02号",
        "stage_no": STAGE_NO,
        "stage_label": STAGE_LABEL,
        "region": "河滩林区边缘",
        "title": "河滩补植灌木与防火线加固结算",
        "raw_amount_text": "12000元",
        "fund_entry_id": 1,
        "rehab_id": 1,
        "issued_at": "2026-09-09",
        "issuer": "河滩管护站",
        "remark": "整数元写法的旧凭条，与万元写法同口径",
        "signoff": {
            "result": "已签收",
            "signed": True,
            "signed_by": "河滩林区管护站",
            "signed_at": "2026-09-09",
            "old_signoff_no": "HT-QS-2026-09-02",
            "note": "签收结果兼容旧号",
        },
    },
    {
        "source_key": "legacy_voucher:BG-JJ-2026-07",
        "kind": "voucher",
        "voucher_no": "BG-JJ-2026-07",
        "old_no": "北沟旧凭条第7号",
        "stage_no": STAGE_NO,
        "stage_label": STAGE_LABEL,
        "region": "北沟",
        "title": "北沟临时清运与苗木转运旧款",
        "raw_amount_text": "预估2.8万元",
        "fund_entry_id": 4,
        "rehab_id": 3,
        "issued_at": "2026-09-15",
        "issuer": "北沟恢复验收组",
        "remark": "金额带预估字样，只能列审核复核，不能直接生成可支付金额",
        "signoff": {
            "result": "待签收",
            "signed": False,
            "signed_by": None,
            "signed_at": None,
            "old_signoff_no": "BG-QS-2026-09-07",
            "note": "估算金额未定，签收暂挂",
        },
    },
    {
        "source_key": "legacy_voucher:RH-JJ-2026-08",
        "kind": "voucher",
        "voucher_no": "RH-JJ-2026-08",
        "old_no": "恢复结算凭条08号",
        "stage_no": STAGE_NO,
        "stage_label": STAGE_LABEL,
        "region": "北山林区中部",
        "title": "北山迹地清理工程量区间结算",
        "raw_amount_text": "3万～5万元",
        "fund_entry_id": 3,
        "rehab_id": 3,
        "issued_at": "2026-09-16",
        "issuer": "北山工程指挥部",
        "remark": "原文是范围金额，需按实际验收工程量核定",
        "signoff": {
            "result": "待签收",
            "signed": False,
            "signed_by": None,
            "signed_at": None,
            "old_signoff_no": "BS-QS-2026-09-08",
            "note": "范围金额未核定",
        },
    },
    {
        "source_key": "legacy_voucher:RH-JJ-2026-09",
        "kind": "voucher",
        "voucher_no": "RH-JJ-2026-09",
        "old_no": "恢复结算凭条09号",
        "stage_no": STAGE_NO,
        "stage_label": STAGE_LABEL,
        "region": "松岭林区",
        "title": "境外苗木代购旧款",
        "raw_amount_text": "30000元（币种待确认）",
        "fund_entry_id": 2,
        "rehab_id": 2,
        "issued_at": "2026-09-17",
        "issuer": "松岭林区恢复办",
        "remark": "数字明确但币种口径待确认，需审核后才能付款",
        "signoff": {
            "result": "待签收",
            "signed": False,
            "signed_by": None,
            "signed_at": None,
            "old_signoff_no": "SL-QS-2026-09-09",
            "note": "币种待财务确认",
        },
    },
]

# 经费台账中参与存量迁移的金额字段（字段名 -> 取值口径）。
FUND_AMOUNT_FIELDS = ("预算金额", "已支出", "余额")
REHAB_AMOUNT_FIELDS = ("投入资金",)


def _plain_number(value: Any) -> str:
    """结构化数值字段渲染成不带 .0 的原文，交给统一解析器判定。"""
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return repr(value)
    return str(value)


def build_migration_candidates(
    fund_rows: list[dict[str, Any]],
    rehab_rows: list[dict[str, Any]],
    stage_no: str = STAGE_NO,
    stage_label: str = STAGE_LABEL,
) -> list[dict[str, Any]]:
    """把旧凭条与台账金额字段汇总成迁移候选列表。

    每个候选都有稳定的 ``source_key``，迁移重跑按它 upsert，
    不会产生重复迁移记录。
    """
    candidates: list[dict[str, Any]] = []

    for voucher in LEGACY_SETTLEMENT_VOUCHERS:
        item = dict(voucher)
        item["stage_no"] = voucher.get("stage_no") or stage_no
        item["stage_label"] = voucher.get("stage_label") or stage_label
        candidates.append(item)

    for row in fund_rows:
        entry_id = row.get("id")
        for field in FUND_AMOUNT_FIELDS:
            if field not in row or row.get(field) in (None, ""):
                continue
            raw = row[field]
            candidates.append(
                {
                    "source_key": f"fund_expend:{entry_id}:{field}",
                    "kind": "fund_field",
                    "voucher_no": None,
                    "old_no": None,
                    "stage_no": stage_no,
                    "stage_label": stage_label,
                    "region": None,
                    "title": f"{row.get('支出项目', '')}｜{field}",
                    "raw_amount_text": _plain_number(raw) if isinstance(raw, (int, float)) else str(raw),
                    "fund_entry_id": entry_id,
                    "rehab_id": None,
                    "signoff": None,
                    "remark": f"经费台账字段「{field}」存量迁移，原文保留在该经费条目",
                }
            )

    fund_ref_by_rehab: dict[int, int | None] = {}
    for row in fund_rows:
        refs = row.get("_cross_refs", {}) or {}
        rehab_refs = refs.get("rehab_plan") or []
        for rehab_id in rehab_refs:
            fund_ref_by_rehab[rehab_id] = row.get("id")

    for row in rehab_rows:
        rehab_id = row.get("id")
        for field in REHAB_AMOUNT_FIELDS:
            if field not in row or not str(row.get(field) or "").strip():
                continue
            candidates.append(
                {
                    "source_key": f"rehab_plan:{rehab_id}:{field}",
                    "kind": "rehab_field",
                    "voucher_no": None,
                    "old_no": None,
                    "stage_no": stage_no,
                    "stage_label": stage_label,
                    "region": row.get("恢复区域"),
                    "title": f"{row.get('恢复措施', '')}｜{field}",
                    "raw_amount_text": str(row[field]),
                    "fund_entry_id": fund_ref_by_rehab.get(rehab_id),
                    "rehab_id": rehab_id,
                    "signoff": None,
                    "remark": "灾后恢复方案投入资金存量迁移",
                }
            )

    return candidates
