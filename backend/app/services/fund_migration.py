"""经费存量迁移与恢复结算核销领域服务。

职责边界（路由层不做业务判断）：

- 执行存量迁移：把旧结算凭条与经费/恢复台账里元、万元、备注并存的金额
  归一为整数元口径；格式明确的落为可核销记录，预估/币种不清/范围等
  落为审核队列，只供审核复核。迁移按稳定 source_key upsert，可重跑，
  且迁移本身永远不写回执、不扣账。
- 受理恢复页凭条核销提交：同一旧号 + 归一后相同金额只产生一张核销回执、
  一笔财务扣账；已核销旧凭条重复提交返回原回执；并发重复由进程锁 +
  SQLite 唯一约束双重兜底。
- 提供按阶段号的迁移与付款历史、审核队列、回执与扣账台账查询。
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import threading
import uuid
from typing import Any

from app.services import fund_amount as amount_lib
from app.services.fund_migration_data import (
    STAGE_NO,
    STAGE_LABEL,
    build_migration_candidates,
)
from app.services.fund_migration_store import (
    MigrationRepository,
    dumps,
    loads,
)
from app.store import store


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value).replace(",", "").strip()))
    except (TypeError, ValueError):
        return None


class FundMigrationService:
    MODULE = "fund_migration"

    def __init__(self) -> None:
        self.db = MigrationRepository(store.path)
        self._key_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._key_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._key_locks[key] = lock
            return lock

    # ------------------------------------------------------------------
    # 金额解析（供接口预览与自检）
    # ------------------------------------------------------------------
    def parse_amount_text(self, value: Any) -> dict[str, Any]:
        return amount_lib.parse_amount(value).to_dict()

    # ------------------------------------------------------------------
    # 存量迁移（可重复执行，不产生扣账）
    # ------------------------------------------------------------------
    def run_migration(
        self,
        stage_no: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        stage = (stage_no or STAGE_NO).strip()
        started = now_text()
        batch_no = f"MIG-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"

        fund_rows = store.rows("fund_expend")
        rehab_rows = store.rows("rehab_plan")
        candidates = build_migration_candidates(fund_rows, rehab_rows, stage)

        counts = {"scanned": len(candidates), "exact": 0, "review": 0,
                  "inserted": 0, "updated": 0, "review_items": 0}
        items: list[dict[str, Any]] = []

        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO fm_batches(batch_no, stage_no, kind, status, started_at, summary_json) "
                "VALUES (?,?,?,?,?,?)",
                (batch_no, stage, "migrate", "running", started, "{}"),
            )

            for cand in candidates:
                decision = amount_lib.parse_amount(cand.get("raw_amount_text"))
                raw = str(cand.get("raw_amount_text") or "")
                source_key = cand["source_key"]
                existing = self._find_record_conn(conn, source_key=source_key,
                                                  voucher_no=cand.get("voucher_no"))

                record_payload = {
                    "source_key": source_key,
                    "kind": cand.get("kind", "voucher"),
                    "voucher_no": cand.get("voucher_no"),
                    "old_no": cand.get("old_no"),
                    "stage_no": cand.get("stage_no") or stage,
                    "stage_label": cand.get("stage_label") or STAGE_LABEL,
                    "region": cand.get("region"),
                    "title": cand.get("title"),
                    "fund_entry_id": cand.get("fund_entry_id"),
                    "rehab_id": cand.get("rehab_id"),
                    "raw_amount_text": raw,
                    "amount_yuan": decision.amount_yuan,
                    "parse_status": decision.status,
                    "issues_json": dumps(decision.issues),
                    "candidates_json": dumps(decision.candidates),
                    "signoff_json": dumps(cand.get("signoff")) if cand.get("signoff") else None,
                    "migrated_batch_no": batch_no,
                    "updated_at": now_text(),
                }

                if existing is None:
                    state = "pending_review" if decision.status == "review" else "migrated"
                    conn.execute(
                        "INSERT INTO fm_records(source_key, kind, voucher_no, old_no, stage_no, "
                        "stage_label, region, title, fund_entry_id, rehab_id, raw_amount_text, "
                        "amount_yuan, parse_status, issues_json, candidates_json, signoff_json, "
                        "state, receipt_no, review_id, migrated_batch_no, created_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            record_payload["source_key"], record_payload["kind"],
                            record_payload["voucher_no"], record_payload["old_no"],
                            record_payload["stage_no"], record_payload["stage_label"],
                            record_payload["region"], record_payload["title"],
                            record_payload["fund_entry_id"], record_payload["rehab_id"],
                            record_payload["raw_amount_text"], record_payload["amount_yuan"],
                            record_payload["parse_status"], record_payload["issues_json"],
                            record_payload["candidates_json"], record_payload["signoff_json"],
                            state, None, None, batch_no, started, record_payload["updated_at"],
                        ),
                    )
                    counts["inserted"] += 1
                else:
                    # 重跑按稳定 source_key  upsert，但绝不能把下游已经成立的
                    # 核销/复核结论冲回：
                    # - 已核销（有回执）：金额以回执为准，整行归一化结果保持；
                    # - 已审核确认：金额以复核确认的整数元为准；
                    # - 其余记录：用本次重新解析的结果刷新。
                    counts["updated"] += 1
                    final_state = existing["state"]
                    if existing["state"] == "written_off":
                        conn.execute(
                            "UPDATE fm_records SET migrated_batch_no=?, updated_at=? "
                            "WHERE source_key=?",
                            (batch_no, record_payload["updated_at"], source_key),
                        )
                    else:
                        resolved_amount = None
                        if existing.get("review_id"):
                            rv_row = conn.execute(
                                "SELECT status, resolved_amount_yuan FROM fm_reviews WHERE id=?",
                                (existing["review_id"],),
                            ).fetchone()
                            if rv_row and rv_row["status"] == "resolved" \
                                    and rv_row["resolved_amount_yuan"] is not None:
                                resolved_amount = int(rv_row["resolved_amount_yuan"])

                        if resolved_amount is not None:
                            norm_status, norm_amount, issues_json = "exact", resolved_amount, "[]"
                            final_state = "migrated"
                        else:
                            norm_status = decision.status
                            norm_amount = decision.amount_yuan
                            issues_json = record_payload["issues_json"]
                            if decision.status == "review":
                                final_state = "pending_review"
                            elif existing["state"] in ("migrated", "pending_review"):
                                final_state = existing["state"]
                            else:
                                final_state = "migrated"

                        conn.execute(
                            "UPDATE fm_records SET kind=?, voucher_no=COALESCE(?, voucher_no), "
                            "old_no=COALESCE(?, old_no), stage_no=?, stage_label=?, region=?, title=?, "
                            "fund_entry_id=?, rehab_id=?, raw_amount_text=?, amount_yuan=?, "
                            "parse_status=?, issues_json=?, candidates_json=?, "
                            "signoff_json=COALESCE(?, signoff_json), state=?, receipt_no=?, "
                            "review_id=?, migrated_batch_no=?, updated_at=? WHERE source_key=?",
                            (
                                record_payload["kind"], record_payload["voucher_no"],
                                record_payload["old_no"], record_payload["stage_no"],
                                record_payload["stage_label"], record_payload["region"],
                                record_payload["title"], record_payload["fund_entry_id"],
                                record_payload["rehab_id"], record_payload["raw_amount_text"],
                                norm_amount, norm_status, issues_json,
                                record_payload["candidates_json"],
                                record_payload["signoff_json"], final_state,
                                existing["receipt_no"], existing["review_id"],
                                batch_no, record_payload["updated_at"], source_key,
                            ),
                        )

                if decision.status == "exact":
                    counts["exact"] += 1
                else:
                    counts["review"] += 1
                    review = self._upsert_review_conn(
                        conn,
                        review_key=f"migration:{source_key}",
                        source_key=source_key,
                        voucher_no=cand.get("voucher_no"),
                        stage_no=record_payload["stage_no"],
                        title=cand.get("title"),
                        raw_text=raw,
                        decision=decision,
                    )
                    counts["review_items"] += 1
                    if review is not None:
                        conn.execute(
                            "UPDATE fm_records SET review_id=? WHERE source_key=?",
                            (review["id"], source_key),
                        )

                # 报告里的状态以库内最终状态为准（已核销/已确认不被重跑改写）。
                final_row = conn.execute(
                    "SELECT state, amount_yuan, parse_status FROM fm_records WHERE source_key=?",
                    (source_key,),
                ).fetchone()
                items.append({
                    "source_key": source_key,
                    "kind": cand.get("kind", "voucher"),
                    "voucher_no": cand.get("voucher_no"),
                    "old_no": cand.get("old_no"),
                    "title": cand.get("title"),
                    "raw_amount_text": raw,
                    "amount_yuan": final_row["amount_yuan"] if final_row else decision.amount_yuan,
                    "parse_status": final_row["parse_status"] if final_row else decision.status,
                    "issues": decision.issues,
                    "issue_labels": decision.issue_labels,
                    "state": final_row["state"] if final_row else (
                        "pending_review" if decision.status == "review" else "migrated"),
                })

            summary = {
                "note": note or "存量金额元/万元/备注归一迁移",
                "counts": counts,
                "items": items,
            }
            conn.execute(
                "UPDATE fm_batches SET status='done', finished_at=?, summary_json=? WHERE batch_no=?",
                (now_text(), dumps(summary), batch_no),
            )
            conn.execute(
                "INSERT INTO fm_events(stage_no, event_type, ref_type, ref_key, amount_yuan, "
                "message, payload_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (stage, "migration_run", "batch", batch_no, None,
                 f"存量迁移完成：扫描{counts['scanned']}条，明确{counts['exact']}条，"
                 f"转审核{counts['review']}条", dumps(counts), now_text()),
            )

        return {
            "ok": True,
            "batch_no": batch_no,
            "stage_no": stage,
            "stage_label": STAGE_LABEL,
            "started_at": started,
            "finished_at": now_text(),
            "counts": counts,
            "items": items,
            "message": (
                f"迁移完成：共扫描 {counts['scanned']} 条存量金额，"
                f"格式明确归一 {counts['exact']} 条，{counts['review']} 条转审核复核；"
                "迁移不产生扣账，重跑不重复记账"
            ),
        }

    # ------------------------------------------------------------------
    # 恢复页凭条核销提交（核心幂等入口）
    # ------------------------------------------------------------------
    def submit_writeoff(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = dict(payload or {})
        voucher_no = self._first_nonempty(
            data, ("voucher_no", "old_voucher_no", "old_no", "voucherNo",
                   "凭条号", "旧凭条号", "旧号", "凭证号")
        )
        amount_raw = self._first_nonempty(
            data, ("amount_text", "amount_raw", "raw_amount_text", "amount",
                   "raw_amount", "金额原文", "金额", "old_amount")
        )
        stage_no = str(self._first_nonempty(
            data, ("stage_no", "stage", "阶段号", "stageCode")) or STAGE_NO).strip()
        fund_entry_id = _int_or_none(self._first_nonempty(
            data, ("fund_entry_id", "fund_id", "entry_id", "经费条目id", "原经费条目")))
        rehab_id = _int_or_none(self._first_nonempty(
            data, ("rehab_id", "rehab_plan_id", "恢复方案id")))
        submitter = str(self._first_nonempty(data, ("submitter", "operator", "审核员", "经办人")) or "审核员")
        source_page = str(self._first_nonempty(data, ("source_page", "page", "来源页")) or "rehab_plan")
        client_idem = self._first_nonempty(data, ("idempotency_key", "idem_key", "request_id", "请求号"))

        if amount_raw is None or not str(amount_raw).strip():
            return {
                "ok": False,
                "state": "invalid",
                "message": "缺少金额原文（amount_text），无法按统一口径核销",
                "receipt": None,
                "review": None,
                "voucher": None,
            }

        decision = amount_lib.parse_amount(amount_raw)
        # 兼容旧号：提交里给的可能是旧凭条号（old_no）或迁移后的新号，
        # 统一解析到迁移台账的规范 voucher_no，保证回执/幂等/扣账同一身份。
        submitted_identifier = voucher_no
        canonical_no = self.resolve_voucher_no(voucher_no) if voucher_no else None
        identity_no = canonical_no or voucher_no
        lock_key = identity_no or f"nosuch:{fund_entry_id}:{hashlib.sha1(str(amount_raw).encode()).hexdigest()[:12]}"
        with self._lock_for(lock_key):
            # 客户端幂等键：同一请求重发直接返回首次响应。
            if client_idem:
                cached = self._get_idem(client_idem)
                if cached is not None:
                    cached["replayed"] = True
                    cached["idempotent_replay"] = "client_key"
                    return cached

            if decision.status == "review":
                return self._route_to_review(
                    data=data, voucher_no=identity_no, submitted_identifier=submitted_identifier,
                    amount_raw=str(amount_raw),
                    stage_no=stage_no, fund_entry_id=fund_entry_id, rehab_id=rehab_id,
                    submitter=submitter, source_page=source_page, decision=decision,
                    client_idem=client_idem,
                )

            return self._issue_writeoff(
                voucher_no=identity_no, submitted_identifier=submitted_identifier,
                amount_raw=str(amount_raw), decision=decision,
                stage_no=stage_no, fund_entry_id=fund_entry_id, rehab_id=rehab_id,
                submitter=submitter, source_page=source_page, client_idem=client_idem,
            )

    def resolve_voucher_no(self, identifier: str | None) -> str | None:
        """把旧号/新号/source_key 解析为迁移台账中的规范 voucher_no。"""
        if not identifier:
            return None
        record = self.get_record(identifier)
        if record and record.get("voucher_no"):
            return str(record["voucher_no"])
        return None

    def _issue_writeoff(
        self, *, voucher_no: str | None, submitted_identifier: str | None,
        amount_raw: str,
        decision: amount_lib.AmountDecision, stage_no: str,
        fund_entry_id: int | None, rehab_id: int | None,
        submitter: str, source_page: str, client_idem: str | None,
    ) -> dict[str, Any]:
        amount = int(decision.amount_yuan)  # exact 保证非 None
        idem_key = client_idem or (
            f"writeoff:{voucher_no}" if voucher_no
            else f"writeoff:fund{fund_entry_id}:{amount}:{hashlib.sha1(amount_raw.encode()).hexdigest()[:12]}"
        )
        try:
            with self.db.transaction() as conn:
                # 1) 已核销旧凭条：返回原回执（同一旧号只允许一张回执）。
                existing_receipt = None
                if voucher_no:
                    existing_receipt = self._find_receipt_conn(conn, voucher_no=voucher_no)
                if existing_receipt is None and client_idem:
                    existing_receipt = self._find_receipt_conn(conn, idem_key=client_idem)
                if existing_receipt is not None:
                    voucher = self._find_record_conn(conn, voucher_no=voucher_no)
                    response = self._writeoff_response(
                        receipt=existing_receipt, voucher=voucher, replayed=True,
                        replay_reason="voucher_already_written_off",
                        message=(f"旧凭条 {voucher_no} 已核销，返回原核销回执 "
                                 f"{existing_receipt['receipt_no']}（{existing_receipt['normalized_text']}），"
                                 "未重复扣账"),
                    )
                    if client_idem:
                        self._save_idem_conn(conn, client_idem, response)
                    return response

                # 2) 登记/更新迁移记录（保留旧原文与旧号签收信息）。
                record = self._upsert_voucher_record_conn(
                    conn, voucher_no=voucher_no, amount_raw=amount_raw, decision=decision,
                    stage_no=stage_no, fund_entry_id=fund_entry_id, rehab_id=rehab_id,
                )

                # 3) 生成回执号并插入回执（voucher_no 唯一约束兜底）。
                seq = self.db.next_receipt_seq(conn, stage_no)
                receipt_no = self.db.receipt_no_for(stage_no, seq)
                normalized_text = amount_lib.normalize_to_yuan_text(amount)
                created_at = now_text()
                receipt_payload = {
                    "receipt_no": receipt_no,
                    "voucher_no": voucher_no or record["source_key"],
                    "submitted_identifier": submitted_identifier,
                    "source_key": record["source_key"],
                    "stage_no": stage_no,
                    "fund_entry_id": fund_entry_id or record.get("fund_entry_id"),
                    "rehab_id": rehab_id or record.get("rehab_id"),
                    "amount_yuan": amount,
                    "raw_amount_text": record["raw_amount_text"],
                    "submission_amount_text": amount_raw,
                    "normalized_text": normalized_text,
                    "submitter": submitter,
                    "source_page": source_page,
                    "idempotency_key": idem_key,
                    "created_at": created_at,
                }
                conn.execute(
                    "INSERT INTO fm_receipts(receipt_no, voucher_no, source_key, stage_no, "
                    "fund_entry_id, rehab_id, amount_yuan, raw_amount_text, normalized_text, "
                    "submitter, source_page, idempotency_key, created_at, payload_json) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        receipt_no, receipt_payload["voucher_no"], record["source_key"], stage_no,
                        receipt_payload["fund_entry_id"], receipt_payload["rehab_id"], amount,
                        record["raw_amount_text"], normalized_text, submitter, source_page,
                        idem_key, created_at, dumps(receipt_payload),
                    ),
                )

                # 4) 财务端一次扣账：写扣账流水并回写原经费条目。
                balance_after = self._apply_fund_deduction_conn(
                    conn, fund_entry_id=receipt_payload["fund_entry_id"], amount=amount,
                    voucher_no=receipt_payload["voucher_no"], receipt_no=receipt_no,
                    stage_no=stage_no, at=created_at,
                )
                ledger_idem = f"deduct:{receipt_payload['voucher_no']}:{amount}"
                conn.execute(
                    "INSERT INTO fm_ledger(idem_key, receipt_no, voucher_no, fund_entry_id, "
                    "stage_no, amount_yuan, event_type, balance_after_yuan, note, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        ledger_idem, receipt_no, receipt_payload["voucher_no"],
                        receipt_payload["fund_entry_id"], stage_no, amount,
                        "writeoff_deduct", balance_after,
                        f"恢复结算核销 {receipt_no} 一次扣账", created_at,
                    ),
                )

                # 5) 记录状态与事件。
                conn.execute(
                    "UPDATE fm_records SET state='written_off', receipt_no=?, updated_at=? "
                    "WHERE source_key=?",
                    (receipt_no, created_at, record["source_key"]),
                )
                conn.execute(
                    "INSERT INTO fm_events(stage_no, event_type, ref_type, ref_key, amount_yuan, "
                    "message, payload_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (stage_no, "writeoff_receipt", "receipt", receipt_no, amount,
                     f"旧凭条 {receipt_payload['voucher_no']} 核销 {normalized_text}，"
                     f"回执 {receipt_no}，财务扣账一次",
                     dumps({"receipt_no": receipt_no, "voucher_no": receipt_payload["voucher_no"],
                            "amount_yuan": amount}), created_at),
                )

                receipt = self._find_receipt_conn(conn, receipt_no=receipt_no)
                voucher = self._find_record_conn(conn, source_key=record["source_key"])
                response = self._writeoff_response(
                    receipt=receipt, voucher=voucher, replayed=False,
                    replay_reason=None,
                    message=(f"核销成功：旧凭条 {receipt_payload['voucher_no']} 原文"
                             f"「{record['raw_amount_text']}」归一为 {normalized_text}，"
                             f"已出具恢复核销回执 {receipt_no}，财务端扣账 {normalized_text}（仅一次）"),
                )
                if client_idem:
                    self._save_idem_conn(conn, client_idem, response)
                return response
        except Exception as exc:  # 并发竞争下唯一约束冲突 → 回读原结果
            if _is_integrity_conflict(exc):
                existing = None
                if voucher_no:
                    existing = self.db.fetch_one(
                        "SELECT * FROM fm_receipts WHERE voucher_no=?", (voucher_no,))
                if existing is None and client_idem:
                    existing = self.db.fetch_one(
                        "SELECT * FROM fm_receipts WHERE idempotency_key=?", (client_idem,))
                if existing is not None:
                    voucher = self.db.fetch_one(
                        "SELECT * FROM fm_records WHERE voucher_no=?",
                        (existing["voucher_no"],))
                    return self._writeoff_response(
                        receipt=existing, voucher=voucher, replayed=True,
                        replay_reason="concurrent_duplicate",
                        message=(f"同一笔核销的并发重复提交已合并：返回原回执 "
                                 f"{existing['receipt_no']}，未重复扣账"),
                    )
            raise

    def _route_to_review(
        self, *, data: dict[str, Any], voucher_no: str | None,
        submitted_identifier: str | None = None,
        amount_raw: str,
        decision: amount_lib.AmountDecision, stage_no: str,
        fund_entry_id: int | None, rehab_id: int | None,
        submitter: str, source_page: str, client_idem: str | None,
    ) -> dict[str, Any]:
        review_key = f"submission:{voucher_no or 'unknown'}:{hashlib.sha1(amount_raw.encode()).hexdigest()[:10]}"
        try:
            with self.db.transaction() as conn:
                record = None
                if voucher_no:
                    record = self._find_record_conn(conn, voucher_no=voucher_no)
                if record is None and voucher_no:
                    # 迁移台账里没有（审核员直接拿着旧凭条来办）：先登记为待审核记录。
                    record = self._upsert_voucher_record_conn(
                        conn, voucher_no=voucher_no, amount_raw=amount_raw, decision=decision,
                        stage_no=stage_no, fund_entry_id=fund_entry_id, rehab_id=rehab_id)
                    review_key = f"migration:{record['source_key']}" if record.get("source_key","").startswith("legacy_voucher:") else review_key
                elif record is not None:
                    review_key = f"migration:{record['source_key']}"

                review = self._upsert_review_conn(
                    conn, review_key=review_key,
                    source_key=record["source_key"] if record else None,
                    voucher_no=voucher_no, stage_no=stage_no,
                    title=record["title"] if record else data.get("title"),
                    raw_text=amount_raw, decision=decision,
                )
                # 该旧款已经审核员确认过整数金额：歧义原文的重复试办不得覆盖
                # 复核结论，也不能凭歧义原文直接付款，引导按确认金额提交。
                if review is not None and review.get("status") == "resolved" \
                        and review.get("resolved_amount_yuan") is not None:
                    resolved_text = amount_lib.normalize_to_yuan_text(
                        int(review["resolved_amount_yuan"]))
                    return {
                        "ok": True,
                        "state": "review_resolved",
                        "needs_review": False,
                        "payable": False,
                        "replayed": False,
                        "message": (f"该旧款的歧义金额已经审核复核确认为 {resolved_text}；"
                                    f"请使用确认后的整数元金额提交核销，本次歧义原文不生成支付金额"),
                        "review": review,
                        "voucher": record,
                        "receipt": None,
                        "confirmed_amount_yuan": int(review["resolved_amount_yuan"]),
                    }
                if record is not None and review is not None:
                    conn.execute(
                        "UPDATE fm_records SET review_id=?, parse_status='review', "
                        "amount_yuan=NULL, issues_json=?, state='pending_review', updated_at=? "
                        "WHERE source_key=?",
                        (review["id"], dumps(decision.issues), now_text(), record["source_key"]),
                    )
                    record = self._find_record_conn(conn, source_key=record["source_key"])

                conn.execute(
                    "INSERT INTO fm_events(stage_no, event_type, ref_type, ref_key, amount_yuan, "
                    "message, payload_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (stage_no, "review_routed", "review", str(review["id"] if review else review_key),
                     None, f"金额原文「{amount_raw}」需审核：{decision.reason}",
                     dumps({"issues": decision.issues, "voucher_no": voucher_no}), now_text()),
                )

                response = {
                    "ok": True,
                    "state": "pending_review",
                    "needs_review": True,
                    "payable": False,
                    "replayed": False,
                    "message": (f"金额原文「{amount_raw}」{decision.reason}；"
                                "已列入审核复核队列，不能直接生成可支付金额"),
                    "review": review,
                    "voucher": record,
                    "receipt": None,
                }
                if client_idem:
                    self._save_idem_conn(conn, client_idem, response)
                return response
        except Exception as exc:
            if _is_integrity_conflict(exc):
                review = self.db.fetch_one(
                    "SELECT * FROM fm_reviews WHERE review_key=?", (review_key,))
                return {
                    "ok": True, "state": "pending_review", "needs_review": True,
                    "payable": False, "replayed": True,
                    "message": "同一含歧义金额的旧款重复试办，已返回既有审核记录",
                    "review": review, "voucher": None, "receipt": None,
                }
            raise

    # ------------------------------------------------------------------
    # 审核复核
    # ------------------------------------------------------------------
    def list_reviews(self, status: str | None = "pending") -> list[dict[str, Any]]:
        sql = "SELECT * FROM fm_reviews"
        params: tuple[Any, ...] = ()
        if status and status != "all":
            sql += " WHERE status=?"
            params = (status,)
        sql += " ORDER BY id ASC"
        rows = self.db.fetch_all(sql, params)
        return [self._review_dict(r) for r in rows]

    def resolve_review(self, review_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "confirm").strip()
        resolver = str(payload.get("resolver") or payload.get("reviewer") or "审核员")
        note = payload.get("note")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM fm_reviews WHERE id=?", (review_id,)).fetchone()
            if row is None:
                return {"ok": False, "message": f"审核记录 {review_id} 不存在"}
            review = self._review_dict(dict(row))
            if review["status"] != "pending":
                return {"ok": True, "replayed": True, "review": review,
                        "message": f"审核记录 {review_id} 已处理（{review['status']}），返回原结论"}

            if action in ("reject", "驳回", "拒绝"):
                conn.execute(
                    "UPDATE fm_reviews SET status='rejected', resolver=?, note=?, resolved_at=?, "
                    "updated_at=? WHERE id=?",
                    (resolver, note, now_text(), now_text(), review_id),
                )
                if review.get("source_key"):
                    conn.execute(
                        "UPDATE fm_records SET state='review_rejected', updated_at=? WHERE source_key=?",
                        (now_text(), review["source_key"]),
                    )
                conn.execute(
                    "INSERT INTO fm_events(stage_no, event_type, ref_type, ref_key, message, "
                    "payload_json, created_at) VALUES (?,?,?,?,?,?,?)",
                    (review.get("stage_no"), "review_rejected", "review", str(review_id),
                     f"审核员 {resolver} 驳回：{review['raw_text']}", dumps({"note": note}), now_text()),
                )
                return {"ok": True, "review": self._review_dict(
                    dict(conn.execute("SELECT * FROM fm_reviews WHERE id=?", (review_id,)).fetchone())),
                    "message": "已驳回该审核记录，不生成可支付金额"}

            # confirm：审核员给出明确整数元（或一段格式明确的确认金额原文）。
            confirmed = _int_or_none(payload.get("confirmed_amount_yuan") or payload.get("amount_yuan"))
            amount_text = payload.get("amount_text") or payload.get("confirmed_amount_text")
            if confirmed is None and amount_text:
                decision = amount_lib.parse_amount(amount_text)
                if decision.status == "exact":
                    confirmed = decision.amount_yuan
            if confirmed is None or confirmed < 0:
                return {"ok": False,
                        "message": "确认复核通过必须给出明确的整数元金额（confirmed_amount_yuan）"}

            resolved_text = amount_lib.normalize_to_yuan_text(confirmed)
            ts = now_text()
            conn.execute(
                "UPDATE fm_reviews SET status='resolved', resolver=?, resolved_amount_yuan=?, "
                "resolved_text=?, note=?, resolved_at=?, updated_at=? WHERE id=?",
                (resolver, confirmed, resolved_text, note, ts, ts, review_id),
            )
            if review.get("source_key"):
                conn.execute(
                    "UPDATE fm_records SET parse_status='exact', amount_yuan=?, issues_json='[]', "
                    "state='migrated', updated_at=? WHERE source_key=?",
                    (confirmed, ts, review["source_key"]),
                )
            conn.execute(
                "INSERT INTO fm_events(stage_no, event_type, ref_type, ref_key, amount_yuan, "
                "message, payload_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (review.get("stage_no"), "review_resolved", "review", str(review_id), confirmed,
                 f"审核员 {resolver} 复核确认 {review['raw_text']} → {resolved_text}",
                 dumps({"confirmed_amount_yuan": confirmed}), ts),
            )
            updated = self._review_dict(
                dict(conn.execute("SELECT * FROM fm_reviews WHERE id=?", (review_id,)).fetchone()))
            return {"ok": True, "review": updated,
                    "message": f"复核通过：金额确认为 {resolved_text}，该凭条现在可提交核销"}

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def list_records(self, stage_no: str | None = None, status: str | None = None,
                     keyword: str | None = None, kind: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM fm_records WHERE 1=1"
        params: list[Any] = []
        if stage_no:
            sql += " AND stage_no=?"
            params.append(stage_no)
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        if status and status != "all":
            if status == "review":
                sql += " AND parse_status='review'"
            else:
                sql += " AND state=?"
                params.append(status)
        if keyword:
            sql += " AND (voucher_no LIKE ? OR old_no LIKE ? OR title LIKE ? OR raw_amount_text LIKE ?)"
            like = f"%{keyword}%"
            params.extend([like, like, like, like])
        sql += " ORDER BY updated_at DESC, source_key"
        return [self._record_dict(r) for r in self.db.fetch_all(sql, tuple(params))]

    def get_record(self, voucher_no: str) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            "SELECT * FROM fm_records WHERE voucher_no=? OR old_no=? OR source_key=?",
            (voucher_no, voucher_no, f"legacy_voucher:{voucher_no}"),
        )
        return self._record_dict(row) if row else None

    def list_receipts(self, voucher_no: str | None = None, stage_no: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM fm_receipts WHERE 1=1"
        params: list[Any] = []
        if voucher_no:
            sql += " AND voucher_no=?"
            params.append(voucher_no)
        if stage_no:
            sql += " AND stage_no=?"
            params.append(stage_no)
        sql += " ORDER BY created_at ASC, receipt_no ASC"
        return [self._receipt_dict(r) for r in self.db.fetch_all(sql, tuple(params))]

    def list_ledger(self, fund_entry_id: int | None = None, stage_no: str | None = None,
                    voucher_no: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM fm_ledger WHERE 1=1"
        params: list[Any] = []
        if fund_entry_id is not None:
            sql += " AND fund_entry_id=?"
            params.append(fund_entry_id)
        if stage_no:
            sql += " AND stage_no=?"
            params.append(stage_no)
        if voucher_no:
            sql += " AND voucher_no=?"
            params.append(voucher_no)
        sql += " ORDER BY id ASC"
        return [dict(r) for r in self.db.fetch_all(sql, tuple(params))]

    def stages(self) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT stage_no, COUNT(*) AS record_count, "
            "SUM(CASE WHEN parse_status='review' THEN 1 ELSE 0 END) AS review_count "
            "FROM fm_records GROUP BY stage_no ORDER BY stage_no"
        )
        result = []
        for row in rows:
            receipts = self.db.fetch_one(
                "SELECT COUNT(*) AS c, COALESCE(SUM(amount_yuan),0) AS total "
                "FROM fm_receipts WHERE stage_no=?", (row["stage_no"],))
            ledger = self.db.fetch_one(
                "SELECT COUNT(*) AS c, COALESCE(SUM(amount_yuan),0) AS total "
                "FROM fm_ledger WHERE stage_no=?", (row["stage_no"],))
            result.append({
                "stage_no": row["stage_no"],
                "record_count": row["record_count"],
                "review_count": row["review_count"],
                "receipt_count": receipts["c"] if receipts else 0,
                "receipt_total_yuan": int(receipts["total"]) if receipts else 0,
                "deduction_count": ledger["c"] if ledger else 0,
                "deducted_total_yuan": int(ledger["total"]) if ledger else 0,
            })
        return result

    def overview(self) -> dict[str, Any]:
        def scalar(sql: str, params: tuple[Any, ...] = ()) -> int:
            row = self.db.fetch_one(sql, params)
            return int(next(iter(row.values()))) if row else 0

        return {
            "records_total": scalar("SELECT COUNT(*) AS c FROM fm_records"),
            "records_exact": scalar("SELECT COUNT(*) AS c FROM fm_records WHERE parse_status='exact'"),
            "records_review": scalar("SELECT COUNT(*) AS c FROM fm_records WHERE parse_status='review'"),
            "review_pending": scalar("SELECT COUNT(*) AS c FROM fm_reviews WHERE status='pending'"),
            "receipts_total": scalar("SELECT COUNT(*) AS c FROM fm_receipts"),
            "ledger_events": scalar("SELECT COUNT(*) AS c FROM fm_ledger"),
            "deducted_total_yuan": scalar("SELECT COALESCE(SUM(amount_yuan),0) AS c FROM fm_ledger"),
            "batches_total": scalar("SELECT COUNT(*) AS c FROM fm_batches"),
            "stages": self.stages(),
        }

    def history(self, stage_no: str | None = None) -> dict[str, Any]:
        """按阶段号组装迁移与付款时间线（经费支出追查同一口径依据）。"""
        stage = stage_no or STAGE_NO
        timeline: list[dict[str, Any]] = []

        for batch in self.db.fetch_all(
            "SELECT * FROM fm_batches WHERE stage_no=? ORDER BY started_at ASC", (stage,)):
            summary = loads(batch.get("summary_json"), {}) or {}
            timeline.append({
                "time": batch["started_at"], "kind": "migration_batch",
                "title": f"存量迁移批次 {batch['batch_no']}",
                "ref": batch["batch_no"],
                "detail": summary.get("counts", {}),
                "message": f"迁移扫描 {summary.get('counts', {}).get('scanned', 0)} 条",
            })

        for record in self.db.fetch_all(
            "SELECT * FROM fm_records WHERE stage_no=? ORDER BY created_at ASC, source_key", (stage,)):
            timeline.append({
                "time": record["created_at"], "kind": "migration_record",
                "title": f"迁移凭条/台账项 {record.get('voucher_no') or record['source_key']}",
                "ref": record["source_key"],
                "amount_yuan": record["amount_yuan"],
                "raw_text": record["raw_amount_text"],
                "parse_status": record["parse_status"],
                "state": record["state"],
                "message": f"原文「{record['raw_amount_text']}」→ "
                           f"{record['amount_yuan'] if record['amount_yuan'] is not None else '待审核'}元",
            })

        for review in self.db.fetch_all(
            "SELECT * FROM fm_reviews WHERE stage_no=? ORDER BY created_at ASC", (stage,)):
            timeline.append({
                "time": review["created_at"], "kind": "review",
                "title": f"审核复核 {review['review_key']}",
                "ref": str(review["id"]),
                "amount_yuan": review["candidate_yuan"],
                "raw_text": review["raw_text"],
                "review_status": review["status"],
                "message": review["reason"],
            })

        for receipt in self.db.fetch_all(
            "SELECT * FROM fm_receipts WHERE stage_no=? ORDER BY created_at ASC", (stage,)):
            timeline.append({
                "time": receipt["created_at"], "kind": "receipt",
                "title": f"恢复核销回执 {receipt['receipt_no']}",
                "ref": receipt["receipt_no"],
                "voucher_no": receipt["voucher_no"],
                "amount_yuan": receipt["amount_yuan"],
                "raw_text": receipt["raw_amount_text"],
                "normalized_text": receipt["normalized_text"],
                "message": f"{receipt['voucher_no']} 核销 {receipt['normalized_text']}",
            })

        for entry in self.db.fetch_all(
            "SELECT * FROM fm_ledger WHERE stage_no=? ORDER BY created_at ASC, id ASC", (stage,)):
            timeline.append({
                "time": entry["created_at"], "kind": "ledger_deduction",
                "title": f"财务扣账 {entry['receipt_no']}",
                "ref": str(entry["id"]),
                "voucher_no": entry["voucher_no"],
                "fund_entry_id": entry["fund_entry_id"],
                "amount_yuan": entry["amount_yuan"],
                "balance_after_yuan": entry["balance_after_yuan"],
                "message": f"经费条目 {entry['fund_entry_id']} 一次扣账 {entry['amount_yuan']} 元，"
                           f"扣后余额 {entry['balance_after_yuan']} 元",
            })

        timeline.sort(key=lambda item: (item.get("time") or "", item.get("ref") or ""))

        receipts = self.list_receipts(stage_no=stage)
        ledger = self.list_ledger(stage_no=stage)
        reviews = self.list_reviews()
        pending = [r for r in reviews if r["status"] == "pending" and r.get("stage_no") == stage]
        return {
            "stage_no": stage,
            "stage_label": STAGE_LABEL,
            "timeline": timeline,
            "summary": {
                "migration_batches": sum(1 for t in timeline if t["kind"] == "migration_batch"),
                "migration_records": sum(1 for t in timeline if t["kind"] == "migration_record"),
                "review_pending": len(pending),
                "receipts": len(receipts),
                "deduction_events": len(ledger),
                "deducted_total_yuan": sum(int(e["amount_yuan"]) for e in ledger),
                "receipt_total_yuan": sum(int(r["amount_yuan"]) for r in receipts),
            },
        }

    # ------------------------------------------------------------------
    # 内部：连接内读写
    # ------------------------------------------------------------------
    @staticmethod
    def _first_nonempty(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
        for key in keys:
            if key in data and data[key] not in (None, ""):
                value = data[key]
                if isinstance(value, str) and not value.strip():
                    continue
                return value
        return None

    def _find_record_conn(self, conn: sqlite3.Connection, *, source_key: str | None = None,
                          voucher_no: str | None = None) -> dict[str, Any] | None:
        if source_key:
            row = conn.execute("SELECT * FROM fm_records WHERE source_key=?", (source_key,)).fetchone()
            if row:
                return self._record_dict(dict(row))
        if voucher_no:
            row = conn.execute(
                "SELECT * FROM fm_records WHERE voucher_no=? OR old_no=? "
                "ORDER BY rowid DESC LIMIT 1",
                (voucher_no, voucher_no),
            ).fetchone()
            if row:
                return self._record_dict(dict(row))
        return None

    def _find_receipt_conn(self, conn: sqlite3.Connection, *, voucher_no: str | None = None,
                           receipt_no: str | None = None,
                           idem_key: str | None = None) -> dict[str, Any] | None:
        if receipt_no:
            row = conn.execute("SELECT * FROM fm_receipts WHERE receipt_no=?", (receipt_no,)).fetchone()
            return dict(row) if row else None
        if voucher_no:
            row = conn.execute("SELECT * FROM fm_receipts WHERE voucher_no=?", (voucher_no,)).fetchone()
            return dict(row) if row else None
        if idem_key:
            row = conn.execute(
                "SELECT * FROM fm_receipts WHERE idempotency_key=?", (idem_key,)).fetchone()
            return dict(row) if row else None
        return None

    def _upsert_voucher_record_conn(
        self, conn: sqlite3.Connection, *, voucher_no: str | None, amount_raw: str,
        decision: amount_lib.AmountDecision, stage_no: str,
        fund_entry_id: int | None, rehab_id: int | None,
    ) -> dict[str, Any]:
        existing = self._find_record_conn(conn, voucher_no=voucher_no) if voucher_no else None
        ts = now_text()
        if existing is not None:
            # 旧原文以首次迁移/首次提交为准，不被切换格式后的写法覆盖。
            conn.execute(
                "UPDATE fm_records SET stage_no=COALESCE(?, stage_no), "
                "fund_entry_id=COALESCE(?, fund_entry_id), rehab_id=COALESCE(?, rehab_id), "
                "parse_status=?, amount_yuan=CASE WHEN ?='exact' THEN ? ELSE amount_yuan END, "
                "issues_json=?, candidates_json=?, updated_at=? WHERE source_key=?",
                (stage_no, fund_entry_id, rehab_id, decision.status, decision.status,
                 decision.amount_yuan, dumps(decision.issues), dumps(decision.candidates),
                 ts, existing["source_key"]),
            )
            return self._find_record_conn(conn, source_key=existing["source_key"])  # type: ignore[return-value]

        source_key = f"legacy_voucher:{voucher_no}" if voucher_no else (
            f"submission:fund{fund_entry_id}:{hashlib.sha1(amount_raw.encode()).hexdigest()[:12]}")
        state = "pending_review" if decision.status == "review" else "migrated"
        conn.execute(
            "INSERT INTO fm_records(source_key, kind, voucher_no, old_no, stage_no, stage_label, "
            "title, fund_entry_id, rehab_id, raw_amount_text, amount_yuan, parse_status, "
            "issues_json, candidates_json, signoff_json, state, receipt_no, review_id, "
            "migrated_batch_no, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (source_key, "voucher", voucher_no, None, stage_no, STAGE_LABEL,
             f"恢复结算凭条 {voucher_no or ''}", fund_entry_id, rehab_id, amount_raw,
             decision.amount_yuan, decision.status, dumps(decision.issues),
             dumps(decision.candidates), None, state, None, None, None, ts, ts),
        )
        return self._find_record_conn(conn, source_key=source_key)  # type: ignore[return-value]

    def _upsert_review_conn(
        self, conn: sqlite3.Connection, *, review_key: str, source_key: str | None,
        voucher_no: str | None, stage_no: str, title: str | None, raw_text: str,
        decision: amount_lib.AmountDecision,
    ) -> dict[str, Any] | None:
        existing = conn.execute(
            "SELECT * FROM fm_reviews WHERE review_key=? OR (voucher_no IS NOT NULL AND voucher_no=? "
            "AND raw_text=?)",
            (review_key, voucher_no, raw_text),
        ).fetchone()
        ts = now_text()
        candidate = decision.amount_yuan
        if candidate is None and decision.candidates:
            for cand in decision.candidates:
                if cand.get("amount_yuan") is not None:
                    candidate = int(cand["amount_yuan"])
                    break
        if existing is not None:
            # 已被审核处理过的记录不被重复试办覆盖。
            if existing["status"] != "pending":
                return self._review_dict(dict(existing))
            conn.execute(
                "UPDATE fm_reviews SET issues_json=?, reason=?, candidate_yuan=COALESCE(?, candidate_yuan), "
                "updated_at=? WHERE id=?",
                (dumps(decision.issues), decision.reason, candidate, ts, existing["id"]),
            )
            row = conn.execute("SELECT * FROM fm_reviews WHERE id=?", (existing["id"],)).fetchone()
            return self._review_dict(dict(row))
        cur = conn.execute(
            "INSERT INTO fm_reviews(review_key, source_key, voucher_no, stage_no, title, raw_text, "
            "candidate_yuan, issues_json, reason, status, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (review_key, source_key, voucher_no, stage_no, title, raw_text, candidate,
             dumps(decision.issues), decision.reason, "pending", ts, ts),
        )
        row = conn.execute("SELECT * FROM fm_reviews WHERE id=?", (cur.lastrowid,)).fetchone()
        return self._review_dict(dict(row))

    def _apply_fund_deduction_conn(
        self, conn: sqlite3.Connection, *, fund_entry_id: int | None, amount: int,
        voucher_no: str, receipt_no: str, stage_no: str, at: str,
    ) -> int | None:
        """把扣账回写原经费条目（结构化累计字段 + 可读文本），返回扣后余额。"""
        if fund_entry_id is None:
            return None
        row = conn.execute(
            "SELECT records FROM modules WHERE name='fund_expend'"
        ).fetchone()
        if row is None:
            return None
        rows = loads(row["records"], []) or []
        entry = next((r for r in rows if int(r.get("id", -1)) == int(fund_entry_id)), None)
        if entry is None:
            return None

        budget = _int_or_none(entry.get("预算金额")) or 0
        spent = _int_or_none(entry.get("spent_amount_yuan"))
        if spent is None:
            # 兼容旧台账：从“已支出”原文里取第一个明确金额作为已支基数。
            spent_decision = amount_lib.parse_amount(entry.get("已支出"))
            spent = spent_decision.amount_yuan or 0
        spent += amount
        balance = budget - spent if budget else None

        payments = entry.setdefault("payment_records", [])
        payments.append({
            "voucher_no": voucher_no,
            "receipt_no": receipt_no,
            "stage_no": stage_no,
            "amount_yuan": amount,
            "deducted_at": at,
        })
        entry["spent_amount_yuan"] = spent
        if balance is not None:
            entry["balance_amount_yuan"] = balance
        # 单元格保持规范的整数元写法，便于迁移重跑按同一口径重读；
        # 每张凭条的核销明细保存在 payment_records 与 fm_ledger 中可追查。
        entry["已支出"] = f"{spent}元"
        entry["余额"] = f"{balance}元" if balance is not None else entry.get("余额", "")
        entry["last_migration_stage"] = stage_no
        conn.execute(
            "UPDATE modules SET records=? WHERE name='fund_expend'",
            (dumps(rows),),
        )
        return balance

    def _save_idem_conn(self, conn: sqlite3.Connection, key: str, response: dict[str, Any]) -> None:
        conn.execute(
            "INSERT OR REPLACE INTO fm_idem(key, response_json, created_at) VALUES (?,?,?)",
            (key, dumps(response), now_text()),
        )

    def _get_idem(self, key: str) -> dict[str, Any] | None:
        row = self.db.fetch_one("SELECT response_json FROM fm_idem WHERE key=?", (key,))
        if not row:
            return None
        return loads(row["response_json"])

    @staticmethod
    def _writeoff_response(*, receipt: dict[str, Any] | None, voucher: dict[str, Any] | None,
                           replayed: bool, replay_reason: str | None, message: str) -> dict[str, Any]:
        return {
            "ok": True,
            "state": "already_written_off" if replayed else "receipt_issued",
            "replayed": replayed,
            "replay_reason": replay_reason,
            "message": message,
            "receipt": FundMigrationService._receipt_dict(receipt) if receipt else None,
            "voucher": FundMigrationService._record_dict(voucher) if voucher else None,
            "review": None,
            "payable": True,
        }

    @staticmethod
    def _record_dict(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        if "issues_json" in row:
            result["issues"] = loads(row.get("issues_json"), []) or []
            result["candidates"] = loads(row.get("candidates_json"), []) or []
            result["signoff"] = loads(row.get("signoff_json"), None)
        else:
            result.setdefault("issues", [])
            result.setdefault("candidates", [])
            result.setdefault("signoff", None)
        return result

    @staticmethod
    def _review_dict(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        if "issues_json" in row:
            issues = loads(row.get("issues_json"), []) or []
        else:
            issues = row.get("issues") or []
        result["issues"] = issues
        result["issue_labels"] = [amount_lib.ISSUE_LABELS.get(code, code) for code in issues]
        return result

    @staticmethod
    def _receipt_dict(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        if "payload_json" in row:
            result["payload"] = loads(row.get("payload_json"), {}) or {}
        else:
            result.setdefault("payload", {})
        return result


def _is_integrity_conflict(exc: Exception) -> bool:
    message = str(exc).lower()
    return "integrityerror" in type(exc).__name__.lower() or "unique constraint" in message


# 单例：路由与自检脚本共用同一服务（进程内锁因此生效）。
fund_migration_service = FundMigrationService()
