# 北沟 3 万元旧凭条迁移核销场景核对报告

- 生成时间：2026-12-05T20:31:52
- 服务：http://127.0.0.1:8000
- 阶段号：`RH-2026-09`
- 北沟旧凭条：`BG-JJ-2026-03`（旧号 `北沟旧凭条第3号`）
- 最终核销回执：`HX-RH202609-0001`
- 断言：**44/44 通过**

## 核对项

- ✅ 健康检查 /api/health — `{"ok": true, "app": "林火防控指挥调度系统", "modules": 18}`
- ✅ 3万元归一为30000元 — `{"raw": "3万元", "status": "exact", "amount_yuan": 30000, "normalized_text": "30000元", "unit": "万元", "issues": [], "issue_labels": [], "candidates": [{"raw": "3万元", "number_text": "3", "unit": "万元", "yuan": "30000", "amount_yuan": 30000}], "reason": "金额原文格式明确，按万元口径归一为 30000 元（整数元）", "payable": true}`
- ✅ 30000元归一为30000 — `{"raw": "30000元", "status": "exact", "amount_yuan": 30000, "normalized_text": "30000元", "unit": "元", "issues": [], "issue_labels": [], "candidates": [{"raw": "30000元", "number_text": "30000", "unit": "元", "yuan": "30000", "amount_yuan": 30000}], "reason": "金额原文格式明确，按元口径归一为 30000 元（整数元）", "payable": `
- ✅ 30,000元归一为30000 — `{"raw": "30,000元", "status": "exact", "amount_yuan": 30000, "normalized_text": "30000元", "unit": "元", "issues": [], "issue_labels": [], "candidates": [{"raw": "30,000元", "number_text": "30,000", "unit": "元", "yuan": "30000", "amount_yuan": 30000}], "reason": "金额原文格式明确，按元口径归一为 30000 元（整数元）", "payable`
- ✅ 两种写法口径相等
- ✅ 首次迁移扫描21条存量 — `{"scanned": 21, "exact": 18, "review": 3, "inserted": 21, "updated": 0, "review_items": 3}`
- ✅ 首次迁移18条格式明确 — `{"scanned": 21, "exact": 18, "review": 3, "inserted": 21, "updated": 0, "review_items": 3}`
- ✅ 首次迁移3条转审核 — `{"scanned": 21, "exact": 18, "review": 3, "inserted": 21, "updated": 0, "review_items": 3}`
- ✅ 迁移中北沟3万元=30000且原文保留 — `{"source_key": "legacy_voucher:BG-JJ-2026-03", "kind": "voucher", "voucher_no": "BG-JJ-2026-03", "old_no": "北沟旧凭条第3号", "title": "北沟火场迹地补植与围栏恢复结算款", "raw_amount_text": "3万元", "amount_yuan": 30000, "parse_status": "exact", "issues": [], "issue_labels": [], "state": "migrated"}`
- ✅ 迁移后回执/扣账均为0（迁移不扣账） — `{"records_total": 21, "records_exact": 18, "records_review": 3, "review_pending": 3, "receipts_total": 0, "ledger_events": 0, "deducted_total_yuan": 0, "batches_total": 1, "stages": [{"stage_no": "RH-2026-09", "record_count": 21, "review_count": 3, "receipt_count": 0, "receipt_total_yuan": 0, "deduc`
- ✅ 切换重跑扫描数不变 — `{"scanned": 21, "exact": 18, "review": 3, "inserted": 0, "updated": 21, "review_items": 3}`
- ✅ 切换重跑不产生回执
- ✅ P1 首次核销出具回执 — `"核销成功：旧凭条 BG-JJ-2026-03 原文「3万元」归一为 30000元，已出具恢复核销回执 HX-RH202609-0001，财务端扣账 30000元（仅一次）"`
- ✅ P1 回执金额=30000且旧原文3万元保留 — `{"receipt_no": "HX-RH202609-0001", "amount_yuan": 30000, "raw_amount_text": "3万元", "normalized_text": "30000元"}`
- ✅ P2 同一请求重发返回原结果（幂等重放） — `{"state": "receipt_issued", "replayed": true, "reason": null, "receipt_no": "HX-RH202609-0001"}`
- ✅ P2b 无幂等键的同笔重复提交走凭条去重返回原回执 — `{"state": "already_written_off", "message": "旧凭条 BG-JJ-2026-03 已核销，返回原核销回执 HX-RH202609-0001（30000元），未重复扣账"}`
- ✅ P3 估算款只进审核、不出回执、不可支付 — `{"state": "pending_review", "issues": ["ESTIMATE_MARKER"], "review_id": 1}`
- ✅ P4 30000元跨格式重发返回同一回执 — `"旧凭条 BG-JJ-2026-03 已核销，返回原核销回执 HX-RH202609-0001（30000元），未重复扣账"`
- ✅ 旧号提交兼容并返回同一回执 — `{"message": "旧凭条 BG-JJ-2026-03 已核销，返回原核销回执 HX-RH202609-0001（30000元），未重复扣账", "voucher_no": "BG-JJ-2026-03"}`
- ✅ 并发重复提交均返回同一回执号 — `["already_written_off", "already_written_off"]`
- ✅ 客户端幂等键重发返回原响应
- ✅ 核销后重跑扫描数仍为21 — `{"scanned": 21, "exact": 18, "review": 3, "inserted": 0, "updated": 21, "review_items": 3}`
- ✅ 待审核记录含北沟估算旧款 — `[["BG-JJ-2026-07", ["ESTIMATE_MARKER"], "预估2.8万元"], ["RH-JJ-2026-08", ["AMOUNT_RANGE"], "3万～5万元"], ["RH-JJ-2026-09", ["CURRENCY_UNCLEAR"], "30000元（币种待确认）"]]`
- ✅ 待审核队列恰好为三类歧义旧款（估算/范围/币种），无迁移污染 — `["BG-JJ-2026-07", "RH-JJ-2026-08", "RH-JJ-2026-09"]`
- ✅ 估算审核记录无可支付金额
- ✅ 北沟凭条最终回执恰好1张 — `[["HX-RH202609-0001", 30000]]`
- ✅ 最终回执金额30000/原文3万元/标准30000元 — `{"receipt_no": "HX-RH202609-0001", "voucher_no": "BG-JJ-2026-03", "source_key": "legacy_voucher:BG-JJ-2026-03", "stage_no": "RH-2026-09", "fund_entry_id": 4, "rehab_id": 3, "amount_yuan": 30000, "raw_amount_text": "3万元", "normalized_text": "30000元", "submitter": "审核员（北沟驻点）", "source_page": "rehab_pl`
- ✅ 恢复页凭条详情保留旧号签收结果 — `{"old_no": "北沟旧凭条第3号", "signoff": {"result": "已签收", "signed": true, "signed_by": "北沟村恢复验收组（陈护滩）", "signed_at": "2026-09-12", "old_signoff_no": "BG-QS-2026-09-03", "note": "旧号签收结果已随纸质凭条归档，迁移后按旧号可核对"}, "state": "written_off"}`
- ✅ 按旧号可查到同一凭条与回执
- ✅ 财务端北沟凭条扣账恰好1笔 — `{"items": [{"id": 1, "idem_key": "deduct:BG-JJ-2026-03:30000", "receipt_no": "HX-RH202609-0001", "voucher_no": "BG-JJ-2026-03", "fund_entry_id": 4, "stage_no": "RH-2026-09", "amount_yuan": 30000, "event_type": "writeoff_deduct", "balance_after_yuan": 70000, "note": "恢复结算核销 HX-RH202609-0001 一次扣账", "c`
- ✅ 扣账金额=30000且扣后余额=70000（预算100000） — `{"id": 1, "idem_key": "deduct:BG-JJ-2026-03:30000", "receipt_no": "HX-RH202609-0001", "voucher_no": "BG-JJ-2026-03", "fund_entry_id": 4, "stage_no": "RH-2026-09", "amount_yuan": 30000, "event_type": "writeoff_deduct", "balance_after_yuan": 70000, "note": "恢复结算核销 HX-RH202609-0001 一次扣账", "created_at":`
- ✅ 原经费条目#4回写累计支出30000/余额70000 — `{"已支出": "30000元", "余额": "70000元", "spent": 30000, "balance": 70000, "payment_records": [{"voucher_no": "BG-JJ-2026-03", "receipt_no": "HX-RH202609-0001", "stage_no": "RH-2026-09", "amount_yuan": 30000, "deducted_at": "2026-12-05 20:31:51"}]}`
- ✅ 经费条目付款明细含唯一回执 — `[{"voucher_no": "BG-JJ-2026-03", "receipt_no": "HX-RH202609-0001", "stage_no": "RH-2026-09", "amount_yuan": 30000, "deducted_at": "2026-12-05 20:31:51"}]`
- ✅ 阶段历史含迁移批次/迁移记录/审核/回执/扣账 — `["ledger_deduction", "migration_batch", "migration_record", "receipt", "review"]`
- ✅ 阶段历史回执=1、扣账事件=1、扣账总额=30000（本场景仅北沟一笔） — `{"migration_batches": 3, "migration_records": 21, "review_pending": 3, "receipts": 1, "deduction_events": 1, "deducted_total_yuan": 30000, "receipt_total_yuan": 30000}`
- ✅ 阶段时间线能追到北沟回执与扣账
- ✅ 恢复模块别名列出6张旧凭条 — `6`
- ✅ 经费模块别名阶段历史一致
- ✅ 经费模块别名扣账查询一致
- ✅ 总览：回执1/扣账流水1/扣账总额30000/待审3 — `{"records_total": 21, "records_exact": 18, "records_review": 3, "review_pending": 3, "receipts_total": 1, "ledger_events": 1, "deducted_total_yuan": 30000, "batches_total": 3, "stages": [{"stage_no": "RH-2026-09", "record_count": 21, "review_count": 3, "receipt_count": 1, "receipt_total_yuan": 30000`
- ✅ DB直查：fm_receipts 北沟仅1张30000 — `{"db_path": "/workspace/backend/runtime/workbench.sqlite3", "receipt_count": 1, "receipt_total": 30000, "ledger_count": 1, "ledger_total": 30000, "review_status": {"pending": 3}, "fund4_spent": 30000, "fund4_balance": 70000, "fund4_payment_records": [{"voucher_no": "BG-JJ-2026-03", "receipt_no": "HX`
- ✅ DB直查：fm_ledger 北沟仅1笔30000 — `{"db_path": "/workspace/backend/runtime/workbench.sqlite3", "receipt_count": 1, "receipt_total": 30000, "ledger_count": 1, "ledger_total": 30000, "review_status": {"pending": 3}, "fund4_spent": 30000, "fund4_balance": 70000, "fund4_payment_records": [{"voucher_no": "BG-JJ-2026-03", "receipt_no": "HX`
- ✅ DB直查：fund_expend#4 落账30000/余额70000 — `{"db_path": "/workspace/backend/runtime/workbench.sqlite3", "receipt_count": 1, "receipt_total": 30000, "ledger_count": 1, "ledger_total": 30000, "review_status": {"pending": 3}, "fund4_spent": 30000, "fund4_balance": 70000, "fund4_payment_records": [{"voucher_no": "BG-JJ-2026-03", "receipt_no": "HX`
- ✅ DB直查：待审核3条均pending（估算/范围/币种） — `{"pending": 3}`

## 关键结论

1. `3万元` 与 `30000元` 归一为同一核销金额 **30000 元**，旧原文始终保留在凭条与经费条目。
2. 挂起的首请求与随后的同请求重发、整数元跨格式重发、旧号重发、并发双发均返回**同一张原回执**。
3. 含「预估」文字的北沟旧款只进入**待审核复核队列**，不生成回执、不产生扣账。
4. 财务端对北沟凭条**仅一次扣账 30000 元**，经费条目 #4 余额 100000→70000；迁移多次重跑不重复扣账。
5. 按阶段号 `RH-2026-09` 可查迁移批次、迁移记录、审核、回执与扣账的完整时间线。