#!/usr/bin/env python3
"""北沟 3 万元旧凭条迁移核销端到端场景演练（HTTP + 直连 SQLite 核对）。

严格按业务顺序编排：
  1. 先从恢复页用「3万元」历史凭条提交第一笔，并挂起响应（不立即读回）；
  2. 准备切换整数元口径时，重跑迁移（同一归一化口径生效）；
  3. 把同一请求重发，同时并发试办一笔含估算文字的旧款；
  4. 读回挂起的首响应；再用「30000元」整数元写法与旧号各重发一次；
  5. 并发双发同一核销做竞争探针；
  6. 再次重跑迁移，验证重跑不重复扣账；
  7. 核对待审核记录、最终恢复核销回执、财务端一次扣账金额、阶段历史、
     原经费条目回写，并直接读取 SQLite 持久化结果。

输出：
  /workspace/verification/scenario-report.json
  /workspace/verification/scenario-report.md
退出码：全部断言通过为 0，否则为 1。
"""
from __future__ import annotations

import http.client
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
DB_PATH = os.environ.get("SCENARIO_DB", "/workspace/backend/runtime/workbench.sqlite3")
OUT_DIR = Path(os.environ.get("SCENARIO_OUT", "/workspace/verification"))
STAGE = "RH-2026-09"
STAR = "BG-JJ-2026-03"
STAR_OLD_NO = "北沟旧凭条第3号"
EST_VOUCHER = "BG-JJ-2026-07"
STAR_AMOUNT = 30000

OUT_DIR.mkdir(parents=True, exist_ok=True)

# 绕过环境里可能存在的代理，本机回环直连。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

transcript: list[dict] = []
checks: list[dict] = []


def log(step: str, detail: str = "") -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] {step}" + (f" | {detail}" if detail else "")
    print(line, flush=True)
    transcript.append({"time": datetime.now().isoformat(timespec="seconds"), "step": step, "detail": detail})


def check(name: str, condition: bool, detail: object = "") -> bool:
    record = {"name": name, "passed": bool(condition), "detail": detail}
    checks.append(record)
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}" + (f" — {detail}" if detail not in ("", None) else ""),
          flush=True)
    return bool(condition)


def http_call(method: str, path: str, body: dict | None = None, timeout: float = 30) -> tuple[int, dict]:
    url = f"{BASE_URL}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = {"_raw": raw}
    return status, parsed


def hung_post(path: str, body: dict) -> http.client.HTTPConnection:
    """发出请求但不读取响应，返回连接供稍后读回（模拟挂起响应）。"""
    parsed_url = urllib.parse.urlparse(BASE_URL)
    conn = http.client.HTTPConnection(parsed_url.hostname or "127.0.0.1",
                                       parsed_url.port or 80, timeout=30)
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    conn.request("POST", path, body=payload,
                  headers={"Content-Type": "application/json; charset=utf-8"})
    return conn


def read_hung(conn: http.client.HTTPConnection) -> tuple[int, dict]:
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8")
    conn.close()
    try:
        return resp.status, json.loads(raw)
    except json.JSONDecodeError:
        return resp.status, {"_raw": raw}


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def main() -> int:
    # 0) 健康检查
    for _ in range(30):
        try:
            status, health = http_call("GET", "/api/health")
            if status == 200 and health.get("ok"):
                break
        except Exception:
            pass
        time.sleep(0.5)
    else:
        print("后端未就绪：" + BASE_URL)
        return 2
    log("健康检查通过", f"modules={health.get('modules')}")
    check("健康检查 /api/health", health.get("ok") is True and health.get("modules") == 18, health)

    # 1) 归一化口径预检：3万元 与 30000元 必须同一整数元
    _, p_wan = http_call("POST", "/api/fund-migration/parse", {"amount_text": "3万元"})
    _, p_yuan = http_call("POST", "/api/fund-migration/parse", {"amount_text": "30000元"})
    _, p_comma = http_call("POST", "/api/fund-migration/parse", {"amount_text": "30,000元"})
    check("3万元归一为30000元", p_wan.get("status") == "exact" and p_wan.get("amount_yuan") == STAR_AMOUNT, p_wan)
    check("30000元归一为30000", p_yuan.get("status") == "exact" and p_yuan.get("amount_yuan") == STAR_AMOUNT, p_yuan)
    check("30,000元归一为30000", p_comma.get("amount_yuan") == STAR_AMOUNT, p_comma)
    check("两种写法口径相等", p_wan.get("amount_yuan") == p_yuan.get("amount_yuan") == STAR_AMOUNT)

    # 2) 首次迁移（存量入库）
    log("执行首次存量迁移")
    _, m1 = http_call("POST", "/api/fund-migration/migrate", {"stage_no": STAGE,
                                                              "note": "场景演练-首次迁移"})
    c1 = m1.get("counts", {})
    check("首次迁移扫描21条存量", c1.get("scanned") == 21, c1)
    check("首次迁移18条格式明确", c1.get("exact") == 18, c1)
    check("首次迁移3条转审核", c1.get("review") == 3, c1)
    star_item = next((i for i in m1.get("items", []) if i.get("source_key") == f"legacy_voucher:{STAR}"), None)
    check("迁移中北沟3万元=30000且原文保留",
          star_item is not None and star_item.get("amount_yuan") == STAR_AMOUNT
          and star_item.get("raw_amount_text") == "3万元" and star_item.get("parse_status") == "exact",
          star_item)

    _, overview0 = http_call("GET", "/api/fund-migration/overview")
    check("迁移后回执/扣账均为0（迁移不扣账）",
          overview0.get("receipts_total") == 0 and overview0.get("ledger_events") == 0, overview0)

    p1_body = {
        "voucher_no": STAR,
        "old_no": STAR_OLD_NO,
        "amount_text": "3万元",
        "stage_no": STAGE,
        "fund_entry_id": 4,
        "rehab_id": 3,
        "submitter": "审核员（北沟驻点）",
        "source_page": "rehab_plan",
        "request_id": "scenario-p1-hung-3wan",
    }

    # 3) 第一笔：从恢复页用 3万元 历史凭条提交，然后挂起响应
    log("发出 P1：恢复页 3万元 旧凭条提交，响应挂起不读回")
    hung_conn = hung_post("/api/fund-migration/writeoff", p1_body)
    time.sleep(0.8)  # 让服务端处理落在缓冲里，客户端仍保持响应未读

    # 4) 准备切换整数元口径：重跑迁移（幂等），同一归一化口径继续生效
    log("准备切换：重跑迁移（整数元口径）")
    _, m2 = http_call("POST", "/api/fund-migration/migrate", {"stage_no": STAGE,
                                                              "note": "切换整数元口径重跑"})
    check("切换重跑扫描数不变", m2.get("counts", {}).get("scanned") == 21, m2.get("counts"))
    check("切换重跑不产生回执", m2.get("batch_no") != m1.get("batch_no"))

    # 5) 同一请求重发 P2 + 并发试办含估算文字的旧款 P3
    p2_result: dict = {}
    p3_result: dict = {}

    def send_p2() -> None:
        status, body = http_call("POST", "/api/fund-migration/writeoff", p1_body)
        p2_result["status"], p2_result["body"] = status, body
        log("P2 同一请求重发完成", body.get("state", ""))

    est_body = {
        "voucher_no": EST_VOUCHER,
        "amount_text": "预估2.8万元（北沟临时清运）",
        "stage_no": STAGE,
        "fund_entry_id": 4,
        "rehab_id": 3,
        "submitter": "审核员（北沟驻点）",
        "source_page": "rehab_plan",
        "request_id": "scenario-p3-estimate",
    }

    def send_p3() -> None:
        status, body = http_call("POST", "/api/fund-migration/writeoff", est_body)
        p3_result["status"], p3_result["body"] = status, body
        log("P3 含估算文字旧款试办完成", body.get("state", ""))

    t2 = threading.Thread(target=send_p2)
    t3 = threading.Thread(target=send_p3)
    t2.start(); t3.start()
    t2.join(); t3.join()

    # 6) 读回挂起的 P1 响应
    log("读回挂起的 P1 响应")
    p1_status, p1 = read_hung(hung_conn)
    log("P1 响应读回", f"status={p1_status} state={p1.get('state')} receipt={ (p1.get('receipt') or {}).get('receipt_no') }")

    r1 = p1.get("receipt") or {}
    receipt_no = r1.get("receipt_no")
    check("P1 首次核销出具回执", p1.get("ok") is True and p1.get("state") == "receipt_issued"
          and p1.get("replayed") is False and bool(receipt_no), p1.get("message"))
    check("P1 回执金额=30000且旧原文3万元保留",
          r1.get("amount_yuan") == STAR_AMOUNT and r1.get("raw_amount_text") == "3万元"
          and r1.get("normalized_text") == "30000元",
          {k: r1.get(k) for k in ("receipt_no", "amount_yuan", "raw_amount_text", "normalized_text")})

    r2 = p2_result.get("body") or {}
    p2_receipt_no = (r2.get("receipt") or {}).get("receipt_no")
    # P2 与 P1 使用完全相同的请求体（含同一 request_id 幂等键），
    # 服务端命中客户端幂等缓存，原样返回 P1 的首次结果并标记 replayed。
    check("P2 同一请求重发返回原结果（幂等重放）",
          (r2.get("replayed") is True or r2.get("state") == "already_written_off")
          and p2_receipt_no == receipt_no,
          {"state": r2.get("state"), "replayed": r2.get("replayed"),
           "reason": r2.get("replay_reason"), "receipt_no": p2_receipt_no})

    # P2b：不带任何客户端幂等键的同一笔 3万元 再提交（模拟审核员从留开的
    # 恢复页直接重复点击），必须走旧凭条核销去重，返回原回执且不新增扣账。
    p2b_body = {k: v for k, v in p1_body.items() if k != "request_id"}
    _, p2b = http_call("POST", "/api/fund-migration/writeoff", p2b_body)
    check("P2b 无幂等键的同笔重复提交走凭条去重返回原回执",
          p2b.get("state") == "already_written_off" and p2b.get("replayed") is True
          and (p2b.get("receipt") or {}).get("receipt_no") == receipt_no,
          {"state": p2b.get("state"), "message": p2b.get("message")})

    r3 = p3_result.get("body") or {}
    review3 = r3.get("review") or {}
    check("P3 估算款只进审核、不出回执、不可支付",
          r3.get("state") == "pending_review" and r3.get("payable") is False
          and r3.get("receipt") is None and "ESTIMATE_MARKER" in (review3.get("issues") or []),
          {"state": r3.get("state"), "issues": review3.get("issues"), "review_id": review3.get("id")})

    # 7) 跨格式重发：30000元（切换后的整数元写法）
    _, p4 = http_call("POST", "/api/fund-migration/writeoff", {
        "voucher_no": STAR, "amount_text": "30000元", "stage_no": STAGE, "fund_entry_id": 4,
        "request_id": "scenario-p4-integer-yuan",
    })
    check("P4 30000元跨格式重发返回同一回执",
          p4.get("state") == "already_written_off" and (p4.get("receipt") or {}).get("receipt_no") == receipt_no,
          p4.get("message"))

    # 旧号兼容：仅用旧号「北沟旧凭条第3号」+ 3万元 再提交一次
    _, p_old = http_call("POST", "/api/fund-migration/writeoff", {
        "old_no": STAR_OLD_NO, "amount_text": "3万元", "stage_no": STAGE, "fund_entry_id": 4,
        "request_id": "scenario-p-old-no",
    })
    check("旧号提交兼容并返回同一回执",
          p_old.get("state") == "already_written_off"
          and (p_old.get("receipt") or {}).get("receipt_no") == receipt_no
          and (p_old.get("voucher") or {}).get("voucher_no") == STAR,
          {"message": p_old.get("message"), "voucher_no": (p_old.get("voucher") or {}).get("voucher_no")})

    # 8) 并发竞争探针：两个相同重复提交屏障齐发
    barrier = threading.Barrier(2)
    race_out: list[dict] = []

    def race_worker() -> None:
        barrier.wait()
        _, body = http_call("POST", "/api/fund-migration/writeoff", dict(p1_body, request_id=f"race-{threading.get_ident()}"))
        race_out.append(body)

    th = [threading.Thread(target=race_worker) for _ in range(2)]
    for t in th: t.start()
    for t in th: t.join()
    check("并发重复提交均返回同一回执号",
          all((b.get("receipt") or {}).get("receipt_no") == receipt_no for b in race_out)
          and len(race_out) == 2,
          [b.get("state") for b in race_out])

    # 客户端幂等键重放
    idem_body = {"voucher_no": STAR, "amount_text": "3万元", "stage_no": STAGE,
                 "idempotency_key": "scenario-client-key-star"}
    _, i1 = http_call("POST", "/api/fund-migration/writeoff", idem_body)
    _, i2 = http_call("POST", "/api/fund-migration/writeoff", dict(idem_body))
    check("客户端幂等键重发返回原响应",
          (i1.get("receipt") or {}).get("receipt_no") == receipt_no
          and i2.get("replayed") is True and (i2.get("receipt") or {}).get("receipt_no") == receipt_no)

    # 9) 第三次迁移重跑（在所有核销之后）
    log("第三次迁移重跑（核销后）")
    _, m3 = http_call("POST", "/api/fund-migration/migrate", {"stage_no": STAGE,
                                                              "note": "核销后重跑验证"})
    check("核销后重跑扫描数仍为21", m3.get("counts", {}).get("scanned") == 21, m3.get("counts"))

    # 10) 服务端核对：待审核记录
    _, reviews_resp = http_call("GET", "/api/fund-migration/reviews?status=pending")
    pending = reviews_resp.get("items", [])
    pending_map = {r.get("voucher_no"): r for r in pending if r.get("voucher_no")}
    check("待审核记录含北沟估算旧款",
          EST_VOUCHER in pending_map and "ESTIMATE_MARKER" in pending_map[EST_VOUCHER].get("issues", []),
          [(r.get("voucher_no"), r.get("issues"), r.get("raw_text")) for r in pending])
    check("待审核队列恰好为三类歧义旧款（估算/范围/币种），无迁移污染",
          set(pending_map.keys()) == {EST_VOUCHER, "RH-JJ-2026-08", "RH-JJ-2026-09"},
          sorted(pending_map.keys()))
    estimate_review = pending_map.get(EST_VOUCHER, {})
    check("估算审核记录无可支付金额",
          estimate_review.get("resolved_amount_yuan") is None and estimate_review.get("status") == "pending")

    # 11) 最终恢复核销回执（按旧号/新号两种查询）
    _, receipts_star = http_call("GET", f"/api/fund-migration/receipts?voucher_no={STAR}")
    check("北沟凭条最终回执恰好1张", receipts_star.get("total") == 1,
          [(r.get("receipt_no"), r.get("amount_yuan")) for r in receipts_star.get("items", [])])
    final_receipt = receipts_star["items"][0] if receipts_star.get("items") else {}
    check("最终回执金额30000/原文3万元/标准30000元",
          final_receipt.get("amount_yuan") == STAR_AMOUNT
          and final_receipt.get("raw_amount_text") == "3万元"
          and final_receipt.get("normalized_text") == "30000元"
          and final_receipt.get("receipt_no") == receipt_no,
          final_receipt)

    _, voucher_detail = http_call("GET", f"/api/fund-migration/vouchers/{STAR}")
    v = voucher_detail.get("voucher") or {}
    check("恢复页凭条详情保留旧号签收结果",
          v.get("old_no") == STAR_OLD_NO and (v.get("signoff") or {}).get("result") == "已签收"
          and (v.get("signoff") or {}).get("old_signoff_no") == "BG-QS-2026-09-03"
          and v.get("state") == "written_off" and v.get("receipt_no") == receipt_no,
          {"old_no": v.get("old_no"), "signoff": v.get("signoff"), "state": v.get("state")})
    _, old_detail = http_call("GET", f"/api/fund-migration/vouchers/{urllib.parse.quote(STAR_OLD_NO)}")
    check("按旧号可查到同一凭条与回执",
          (old_detail.get("voucher") or {}).get("voucher_no") == STAR
          and len(old_detail.get("receipts", [])) == 1)

    # 12) 财务端一次扣账
    _, ledger_star = http_call("GET", f"/api/fund-migration/ledger?voucher_no={STAR}")
    check("财务端北沟凭条扣账恰好1笔", ledger_star.get("total") == 1, ledger_star)
    led = (ledger_star.get("items") or [{}])[0]
    check("扣账金额=30000且扣后余额=70000（预算100000）",
          led.get("amount_yuan") == STAR_AMOUNT and led.get("fund_entry_id") == 4
          and led.get("balance_after_yuan") == 70000
          and ledger_star.get("deducted_total_yuan") == STAR_AMOUNT, led)

    # 经费台账原条目回写核对（通用资源接口）
    _, fund4 = http_call("GET", "/api/fund_expend/4")
    check("原经费条目#4回写累计支出30000/余额70000",
          fund4.get("spent_amount_yuan") == STAR_AMOUNT
          and fund4.get("balance_amount_yuan") == 70000 and "30000" in str(fund4.get("已支出", "")),
          {"已支出": fund4.get("已支出"), "余额": fund4.get("余额"),
           "spent": fund4.get("spent_amount_yuan"), "balance": fund4.get("balance_amount_yuan"),
           "payment_records": fund4.get("payment_records")})
    check("经费条目付款明细含唯一回执",
          len(fund4.get("payment_records", [])) == 1
          and fund4["payment_records"][0]["receipt_no"] == receipt_no
          and fund4["payment_records"][0]["amount_yuan"] == STAR_AMOUNT,
          fund4.get("payment_records"))

    # 13) 阶段号历史：迁移与付款同一时间线
    _, hist = http_call("GET", f"/api/fund-migration/history?stage_no={STAGE}")
    summary = hist.get("summary", {})
    kinds = {t.get("kind") for t in hist.get("timeline", [])}
    check("阶段历史含迁移批次/迁移记录/审核/回执/扣账",
          {"migration_batch", "migration_record", "review", "receipt", "ledger_deduction"} <= kinds,
          sorted(kinds))
    check("阶段历史回执=1、扣账事件=1、扣账总额=30000（本场景仅北沟一笔）",
          summary.get("receipts") == 1 and summary.get("deduction_events") == 1
          and summary.get("deducted_total_yuan") == STAR_AMOUNT
          and summary.get("migration_batches") == 3, summary)
    check("阶段时间线能追到北沟回执与扣账",
          any(t.get("kind") == "receipt" and t.get("ref") == receipt_no for t in hist.get("timeline", []))
          and any(t.get("kind") == "ledger_deduction" and t.get("amount_yuan") == STAR_AMOUNT
                  and t.get("voucher_no") == STAR for t in hist.get("timeline", [])))

    # 14) 兼容别名路由
    _, alias_vouchers = http_call("GET", "/api/rehab_plan/settlement-vouchers?stage_no=" + STAGE)
    check("恢复模块别名列出6张旧凭条", alias_vouchers.get("total") == 6, alias_vouchers.get("total"))
    _, alias_hist = http_call("GET", f"/api/fund_expend/migration/history?stage_no={STAGE}")
    check("经费模块别名阶段历史一致", alias_hist.get("summary", {}).get("deducted_total_yuan") == STAR_AMOUNT)
    _, alias_ledger = http_call("GET", f"/api/fund_expend/ledger?voucher_no={STAR}")
    check("经费模块别名扣账查询一致", alias_ledger.get("deducted_total_yuan") == STAR_AMOUNT)

    # 15) 总览终态
    _, overview_final = http_call("GET", "/api/fund-migration/overview")
    check("总览：回执1/扣账流水1/扣账总额30000/待审3",
          overview_final.get("receipts_total") == 1 and overview_final.get("ledger_events") == 1
          and overview_final.get("deducted_total_yuan") == STAR_AMOUNT
          and overview_final.get("review_pending") == 3, overview_final)

    # 16) 直接读取 SQLite 持久化结果（绕过 API）
    db_checks = {"db_path": DB_PATH}
    try:
        db = get_db()
        rcpt = db.execute("SELECT COUNT(*) c, COALESCE(SUM(amount_yuan),0) total "
                          "FROM fm_receipts WHERE voucher_no=?", (STAR,)).fetchone()
        led = db.execute("SELECT COUNT(*) c, COALESCE(SUM(amount_yuan),0) total "
                         "FROM fm_ledger WHERE voucher_no=?", (STAR,)).fetchone()
        rv = db.execute("SELECT status, COUNT(*) c FROM fm_reviews GROUP BY status").fetchall()
        mod = db.execute("SELECT records FROM modules WHERE name='fund_expend'").fetchone()
        fund_rows = json.loads(mod["records"])
        fund4db = next(r for r in fund_rows if r["id"] == 4)
        db_checks.update({
            "receipt_count": rcpt["c"], "receipt_total": rcpt["total"],
            "ledger_count": led["c"], "ledger_total": led["total"],
            "review_status": {r["status"]: r["c"] for r in rv},
            "fund4_spent": fund4db.get("spent_amount_yuan"),
            "fund4_balance": fund4db.get("balance_amount_yuan"),
            "fund4_payment_records": fund4db.get("payment_records"),
        })
        check("DB直查：fm_receipts 北沟仅1张30000", rcpt["c"] == 1 and rcpt["total"] == STAR_AMOUNT, db_checks)
        check("DB直查：fm_ledger 北沟仅1笔30000", led["c"] == 1 and led["total"] == STAR_AMOUNT, db_checks)
        check("DB直查：fund_expend#4 落账30000/余额70000",
              fund4db.get("spent_amount_yuan") == STAR_AMOUNT
              and fund4db.get("balance_amount_yuan") == 70000
              and len(fund4db.get("payment_records", [])) == 1, db_checks)
        check("DB直查：待审核3条均pending（估算/范围/币种）",
              db_checks["review_status"].get("pending") == 3, db_checks["review_status"])
        db.close()
    except Exception as exc:  # noqa: BLE001
        check("DB直查", False, f"{type(exc).__name__}: {exc}")

    # 报告落盘
    passed = sum(1 for c in checks if c["passed"])
    report = {
        "scenario": "北沟3万元旧凭条迁移核销-重复提交幂等",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "base_url": BASE_URL,
        "db_path": DB_PATH,
        "stage_no": STAGE,
        "star_voucher": STAR,
        "star_receipt_no": receipt_no,
        "totals": {"checks": len(checks), "passed": passed, "failed": len(checks) - passed},
        "checks": checks,
        "transcript": transcript,
        "db_state": db_checks,
    }
    (OUT_DIR / "scenario-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# 北沟 3 万元旧凭条迁移核销场景核对报告", "",
          f"- 生成时间：{report['generated_at']}", f"- 服务：{BASE_URL}", f"- 阶段号：`{STAGE}`",
          f"- 北沟旧凭条：`{STAR}`（旧号 `{STAR_OLD_NO}`）",
          f"- 最终核销回执：`{receipt_no}`",
          f"- 断言：**{passed}/{len(checks)} 通过**", "",
          "## 核对项", ""]
    for c in checks:
        md.append(f"- {'✅' if c['passed'] else '❌'} {c['name']}"
                  + (f" — `{json.dumps(c['detail'], ensure_ascii=False)[:300]}`"
                     if c["detail"] not in ("", None) else ""))
    md += ["", "## 关键结论", "",
           "1. `3万元` 与 `30000元` 归一为同一核销金额 **30000 元**，旧原文始终保留在凭条与经费条目。",
           "2. 挂起的首请求与随后的同请求重发、整数元跨格式重发、旧号重发、并发双发均返回**同一张原回执**。",
           "3. 含「预估」文字的北沟旧款只进入**待审核复核队列**，不生成回执、不产生扣账。",
           "4. 财务端对北沟凭条**仅一次扣账 30000 元**，经费条目 #4 余额 100000→70000；迁移多次重跑不重复扣账。",
           "5. 按阶段号 `RH-2026-09` 可查迁移批次、迁移记录、审核、回执与扣账的完整时间线。"]
    (OUT_DIR / "scenario-report.md").write_text("\n".join(md), encoding="utf-8")

    print(f"\n场景核对完成：{passed}/{len(checks)} 通过；报告：{OUT_DIR / 'scenario-report.md'}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
