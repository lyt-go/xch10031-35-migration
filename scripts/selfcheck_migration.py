#!/usr/bin/env python3
"""经费迁移/核销领域逻辑自检（不启动 HTTP，使用临时 SQLite）。

覆盖：
1. 元/万元/备注归一与审核分流；
2. 迁移可重跑且不产生扣账；
3. 3万元 与 30000元 同一旧凭条只出一张回执、一次扣账；
4. 8 线程并发重复提交同一新凭条，仍只有一张回执、一笔扣账；
5. 估算文字只进审核；审核确认后才可核销；
6. 客户端幂等键重放返回原响应。

运行：/workspace/backend/.venv/bin/python /workspace/scripts/selfcheck_migration.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from pathlib import Path

# 必须在导入 app 之前指定独立数据库，避免污染场景库。
TMP_DB = Path(tempfile.mkdtemp(prefix="fm-selfcheck-")) / "selfcheck.sqlite3"
os.environ["WORKBENCH_DB"] = str(TMP_DB)
sys.path.insert(0, "/workspace/backend")

from app.services.fund_amount import parse_amount, amounts_equivalent  # noqa: E402
from app.services.fund_migration import fund_migration_service as svc  # noqa: E402

FAILURES: list[str] = []
CHECKS: list[dict] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    CHECKS.append({"name": name, "passed": bool(condition), "detail": detail})
    print(f"[{'PASS' if condition else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not condition:
        FAILURES.append(name)


def main() -> int:
    # 1) 归一化矩阵
    cases = {
        "3万元": 30000, "30000元": 30000, "30,000元": 30000, "3万": 30000,
        "5万元": 50000, "12000元": 12000, "100000": 100000, "叁万元": 30000,
    }
    for text, expected in cases.items():
        d = parse_amount(text)
        check(f"归一 {text!r} == {expected}", d.status == "exact" and d.amount_yuan == expected,
              f"status={d.status} amount={d.amount_yuan} issues={d.issues}")
    check("3万元 与 30000元 等价", amounts_equivalent("3万元", "30000元"))

    for text, code in [
        ("预估2.8万元", "ESTIMATE_MARKER"),
        ("约3万元", "ESTIMATE_MARKER"),
        ("3万～5万元", "AMOUNT_RANGE"),
        ("30000元（币种待确认）", "CURRENCY_UNCLEAR"),
        ("$4,200", "CURRENCY_UNCLEAR"),
        ("1.23456万元", "NON_INTEGER_YUAN"),
    ]:
        d = parse_amount(text)
        check(f"审核分流 {text!r} 含 {code}", d.status == "review" and code in d.issues
              and d.amount_yuan is None, f"issues={d.issues}")

    # 2) 首次迁移
    m1 = svc.run_migration()
    check("首次迁移扫描21条", m1["counts"]["scanned"] == 21, json.dumps(m1["counts"], ensure_ascii=False))
    check("首次迁移明确18条", m1["counts"]["exact"] == 18)
    check("首次迁移转审核3条", m1["counts"]["review"] == 3)

    star = svc.get_record("BG-JJ-2026-03")
    check("北沟旧凭条归一30000", star and star["amount_yuan"] == 30000 and star["raw_amount_text"] == "3万元")
    check("旧号签收结果保留", star and star["signoff"]["result"] == "已签收"
          and star["signoff"]["old_signoff_no"] == "BG-QS-2026-09-03")

    # 迁移不产生任何回执/扣账
    check("迁移后无回执", len(svc.list_receipts()) == 0)
    check("迁移后无扣账", len(svc.list_ledger()) == 0)

    # 3) 北沟 3万元 首次核销（模拟恢复页提交，先不重发）
    r1 = svc.submit_writeoff({
        "voucher_no": "BG-JJ-2026-03", "amount_text": "3万元",
        "stage_no": "RH-2026-09", "fund_entry_id": 4, "rehab_id": 3,
        "submitter": "审核员·北沟", "source_page": "rehab_plan",
    })
    check("首次核销出回执", r1["ok"] and r1["state"] == "receipt_issued" and not r1["replayed"],
          r1["message"])
    receipt_no = r1["receipt"]["receipt_no"]
    check("回执金额30000且保留旧原文", r1["receipt"]["amount_yuan"] == 30000
          and r1["receipt"]["raw_amount_text"] == "3万元"
          and r1["receipt"]["normalized_text"] == "30000元", receipt_no)

    # 4) 同一请求重发（同原文）与切换整数元后的 30000元
    r2 = svc.submit_writeoff({"voucher_no": "BG-JJ-2026-03", "amount_text": "3万元",
                              "stage_no": "RH-2026-09", "fund_entry_id": 4})
    r3 = svc.submit_writeoff({"voucher_no": "BG-JJ-2026-03", "amount_text": "30000元",
                              "stage_no": "RH-2026-09", "fund_entry_id": 4})
    check("同请求重发返回原回执", r2["state"] == "already_written_off" and r2["replayed"]
          and r2["receipt"]["receipt_no"] == receipt_no)
    check("30000元跨格式重发返回同一回执", r3["state"] == "already_written_off"
          and r3["receipt"]["receipt_no"] == receipt_no)

    receipts_star = svc.list_receipts(voucher_no="BG-JJ-2026-03")
    ledger_star = svc.list_ledger(voucher_no="BG-JJ-2026-03")
    check("北沟凭条回执仅1张", len(receipts_star) == 1, f"count={len(receipts_star)}")
    check("北沟凭条扣账仅1笔30000", len(ledger_star) == 1
          and ledger_star[0]["amount_yuan"] == 30000
          and ledger_star[0]["balance_after_yuan"] == 70000,
          json.dumps(ledger_star, ensure_ascii=False))

    # 经费条目回写
    from app.store import store
    fund4 = next(r for r in store.rows("fund_expend") if r["id"] == 4)
    check("经费条目4累计支出30000/余额70000",
          fund4.get("spent_amount_yuan") == 30000 and fund4.get("balance_amount_yuan") == 70000,
          f"已支出={fund4.get('已支出')}")

    # 5) 估算旧款试办 → 审核，不生成回执
    rv = svc.submit_writeoff({
        "voucher_no": "BG-JJ-2026-07", "amount_text": "预估2.8万元（北沟临时清运）",
        "stage_no": "RH-2026-09", "fund_entry_id": 4})
    check("估算款转审核无回执", rv["state"] == "pending_review" and rv["payable"] is False
          and rv["receipt"] is None and rv["review"] is not None
          and "ESTIMATE_MARKER" in rv["review"]["issues"])
    pending = svc.list_reviews("pending")
    check("待审核队列含3条迁移审核+1条试办合并", len(pending) >= 3,
          f"pending={[(r['voucher_no'], r['raw_text']) for r in pending]}")
    check("估算款未产生扣账", len(svc.list_ledger(voucher_no="BG-JJ-2026-07")) == 0)

    # 6) 审核确认估算金额后可核销
    review_id = next(r["id"] for r in pending if r["voucher_no"] == "BG-JJ-2026-07")
    resolved = svc.resolve_review(review_id, {"action": "confirm",
                                              "confirmed_amount_yuan": 28000,
                                              "resolver": "审核员·周审"})
    check("审核确认28000", resolved["ok"] and resolved["review"]["status"] == "resolved"
          and resolved["review"]["resolved_amount_yuan"] == 28000)
    rw = svc.submit_writeoff({"voucher_no": "BG-JJ-2026-07", "amount_text": "预估2.8万元",
                              "stage_no": "RH-2026-09", "fund_entry_id": 4})
    # 注意：提交原文仍含预估字样，解析仍会分流；审核后的正确路径是按确认整数金额提交。
    check("含预估原文再次提交不覆盖复核结论", rw["state"] == "review_resolved"
          and rw.get("confirmed_amount_yuan") == 28000, rw.get("message", ""))
    rw2 = svc.submit_writeoff({"voucher_no": "BG-JJ-2026-07", "amount_text": "28000元",
                               "stage_no": "RH-2026-09", "fund_entry_id": 4})
    check("按复核确认整数金额核销成功", rw2["state"] == "receipt_issued"
          and rw2["receipt"]["amount_yuan"] == 28000, rw2["message"])
    check("北沟条目二次扣账后余额42000",
          svc.list_ledger(voucher_no="BG-JJ-2026-07")[0]["balance_after_yuan"] == 42000)

    # 7) 并发竞赛：同一新凭条 8 线程同时首次提交
    race_voucher = "RACE-TEST-01"
    barrier = threading.Barrier(8)
    results: list[dict] = []
    errors: list[Exception] = []

    def race() -> None:
        barrier.wait()
        try:
            results.append(svc.submit_writeoff({
                "voucher_no": race_voucher, "amount_text": "1.2万元",
                "stage_no": "RH-2026-09", "fund_entry_id": 1}))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=race) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check("并发提交无异常", not errors, str(errors[:1]))
    race_receipts = svc.list_receipts(voucher_no=race_voucher)
    race_ledger = svc.list_ledger(voucher_no=race_voucher)
    receipt_nos = {r["receipt_no"] for r in race_receipts}
    states = sorted(r["state"] for r in results)
    check("并发8提交仅1张回执", len(race_receipts) == 1, f"receipts={len(race_receipts)} nos={receipt_nos}")
    check("并发8提交仅1笔扣账12000", len(race_ledger) == 1 and race_ledger[0]["amount_yuan"] == 12000)
    check("并发响应同回执号", len(receipt_nos) == 1 and all(
        r["receipt"] and r["receipt"]["receipt_no"] in receipt_nos for r in results),
        f"states={states}")

    # 8) 客户端幂等键重放
    idem_body = {"voucher_no": "IDEM-TEST-01", "amount_text": "6600元",
                 "stage_no": "RH-2026-09", "idempotency_key": "client-key-001"}
    i1 = svc.submit_writeoff(idem_body)
    i2 = svc.submit_writeoff(dict(idem_body))
    check("客户端幂等键首次出回执", i1["state"] == "receipt_issued")
    check("客户端幂等键重发返回同一响应", i2.get("replayed") is True
          and i2["receipt"]["receipt_no"] == i1["receipt"]["receipt_no"])
    check("幂等凭条仅1笔扣账", len(svc.list_ledger(voucher_no="IDEM-TEST-01")) == 1)

    # 9) 迁移重跑：记录数稳定、回执/扣账不增加、已核销结论不被冲回
    before_receipts = len(svc.list_receipts())
    before_ledger = len(svc.list_ledger())
    m2 = svc.run_migration()
    m3 = svc.run_migration(note="再次重跑")
    check("重跑迁移扫描数不变", m2["counts"]["scanned"] == 21 and m3["counts"]["scanned"] == 21)
    check("重跑迁移不新增回执", len(svc.list_receipts()) == before_receipts)
    check("重跑迁移不新增扣账", len(svc.list_ledger()) == before_ledger)
    star_after_rerun = svc.get_record("BG-JJ-2026-03")
    check("重跑后北沟已核销记录仍为30000/written_off",
          star_after_rerun["state"] == "written_off" and star_after_rerun["amount_yuan"] == 30000
          and star_after_rerun["receipt_no"] == receipt_no,
          f"state={star_after_rerun['state']} amount={star_after_rerun['amount_yuan']}")
    bg07_after = svc.get_record("BG-JJ-2026-07")
    check("重跑后审核确认并核销的28000不被预估原文冲回",
          bg07_after["state"] == "written_off" and bg07_after["amount_yuan"] == 28000
          and bg07_after["parse_status"] == "exact",
          f"state={bg07_after['state']} amount={bg07_after['amount_yuan']} parse={bg07_after['parse_status']}")
    pending_after = svc.list_reviews("pending")
    pending_vouchers = sorted(r["voucher_no"] for r in pending_after if r["voucher_no"])
    check("重跑不产生台账文本污染的新审核项", pending_vouchers == ["RH-JJ-2026-08", "RH-JJ-2026-09"],
          f"pending={pending_vouchers}")

    # 10) 阶段历史汇总
    hist = svc.history("RH-2026-09")
    kinds = {t["kind"] for t in hist["timeline"]}
    check("阶段历史含迁移/回执/扣账/审核",
          {"migration_batch", "receipt", "ledger_deduction", "review"} <= kinds,
          f"kinds={sorted(kinds)} summary={hist['summary']}")
    check("阶段扣账总额=30000+28000+12000+6600=76600",
          hist["summary"]["deducted_total_yuan"] == 76600,
          f"total={hist['summary']['deducted_total_yuan']}")

    out = Path("/workspace/verification/selfcheck-report.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"db": str(TMP_DB), "checks": CHECKS,
                               "failures": FAILURES}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n自检 {len(CHECKS) - len(FAILURES)}/{len(CHECKS)} 通过；报告：{out}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
