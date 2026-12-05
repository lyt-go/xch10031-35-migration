# 经费存量迁移 × 灾后恢复核销 — 核对证据

本目录保存本次任务的自动化演练产物与日志。业务实现位于：

- 后端归一化引擎：`/workspace/backend/app/services/fund_amount.py`
- 存量凭条数据：`/workspace/backend/app/services/fund_migration_data.py`
- 迁移/核销领域服务（幂等、审核分流、一次扣账）：`/workspace/backend/app/services/fund_migration.py`
- 持久化仓库（SQLite 新表 + 唯一约束）：`/workspace/backend/app/services/fund_migration_store.py`
- HTTP 接口与兼容别名：`/workspace/backend/app/routers/fund_migration.py`
- 前端恢复页/经费页控制台：`/workspace/frontend/src/views/FundMigrationPanel.vue`
- 前端 API 封装：`/workspace/frontend/src/api/fund-migration.ts`
- 端到端场景脚本：`/workspace/scripts/run_recovery_scenario.py`
- 领域逻辑/并发自检：`/workspace/scripts/selfcheck_migration.py`

## 演练结果（本次实际执行）

| 验证 | 命令 | 结果 | 产物 |
| --- | --- | --- | --- |
| 领域逻辑 + 8 线程并发重复提交 | `backend/.venv/bin/python scripts/selfcheck_migration.py` | **51/51 通过** | `selfcheck-report.json` |
| 北沟 3 万元完整场景（HTTP + 直连 SQLite） | `backend/.venv/bin/python scripts/run_recovery_scenario.py` | **44/44 通过**，退出码 0 | `scenario-report.json`、`scenario-report.md`、`scenario-run.log` |
| 前端类型检查 + 生产构建 | `cd frontend && npm run build` | 通过（vue-tsc 无错误，vite 构建成功） | `frontend/dist/` |
| 后端服务 | `uvicorn app.main:app --host 127.0.0.1 --port 8000` | 运行中，`/api/health` 正常 | `backend.log` |
| 前端 dev server | `cd frontend && npm run dev` | 运行中 http://127.0.0.1:5173 ，`/api` 代理到 8000 | `frontend.log` |

## 场景编排与核对结论（对应任务要求）

阶段号 `RH-2026-09`（2026 年 9 月灾后恢复结算阶段），北沟旧凭条
`BG-JJ-2026-03`（旧号「北沟旧凭条第3号」，旧原文「3万元」，旧签收号
`BG-QS-2026-09-03`，签收结果「已签收」），关联原经费条目 `fund_expend#4`
（北沟林区灾后恢复结算款，预算 100000 元）与恢复方案 `rehab_plan#3`。

1. **挂起首请求**：用恢复页控制台同款请求体 `{voucher_no:"BG-JJ-2026-03",
   amount_text:"3万元"}` 经原始 HTTP 连接发出 P1 并保持响应不读回约 0.8s。
2. **切换口径重跑迁移**：重跑 `POST /api/fund-migration/migrate`（整数元口径），
   21 条存量（6 张已发结算凭条 + 15 个台账金额字段）扫描数不变，迁移不产生回执/扣账。
3. **同一请求重发 + 估算旧款并发试办**：
   - P2 与 P1 完全同体（含同一 `request_id` 幂等键）→ 命中客户端幂等缓存，
     原样返回 P1 的首次回执 `HX-RH202609-0001`；
   - P2b 不带幂等键的同笔「3万元」再提交 → 凭条级去重，返回原回执；
   - P3 `BG-JJ-2026-07`「预估2.8万元（北沟临时清运）」→ 仅进入待审核队列
     （review #1，问题码 `ESTIMATE_MARKER`），无回执、无扣账、`payable=false`。
4. **口径归一与旧号兼容**：
   - `3万元`、`30000元`、`30,000元` 经 `/parse` 均归一为 `30000`；
   - P4 以 `30000元` 重发同一凭条、P-old 仅用旧号「北沟旧凭条第3号」提交，
     均返回同一张回执 `HX-RH202609-0001`；
   - 并发屏障双发同一核销、客户端幂等键重放，均返回同一回执号。
5. **核销后再次重跑迁移**：扫描仍 21 条；已核销记录的 30000 元与回执关联
   不被重跑冲回；不新增回执、不新增扣账。
6. **三方核对（API + 直读 SQLite）**：
   - 待审核记录恰好 3 条 pending：`BG-JJ-2026-07`（预估）、
     `RH-JJ-2026-08`「3万～5万元」（范围）、`RH-JJ-2026-09`
     「30000元（币种待确认）」（币种不清）；
   - 最终恢复核销回执 `fm_receipts` 中北沟凭条**仅 1 张**：
     `HX-RH202609-0001`，金额 30000，旧原文「3万元」，标准写法「30000元」；
   - 财务端 `fm_ledger` 中北沟凭条**仅 1 笔扣账 30000 元**
     （`idem_key=deduct:BG-JJ-2026-03:30000`），经费条目 #4
     `spent_amount_yuan=30000`、`balance_amount_yuan=70000`，
     `payment_records` 仅 1 条且指向同一回执；
   - 阶段历史 `GET /api/fund-migration/history?stage_no=RH-2026-09`
     含 3 个迁移批次、21 条迁移记录、审核、回执、扣账五类时间线，
     汇总 `receipts=1 / deduction_events=1 / deducted_total_yuan=30000`。

## 复现步骤（干净库）

```bash
# 1) 后端（依赖已在 backend/.venv 安装；run.sh 会自检依赖）
rm -f /workspace/backend/runtime/workbench.sqlite3*
cd /workspace/backend && ./run.sh
# 健康检查：curl http://127.0.0.1:8000/api/health

# 2) 领域/并发自检（使用临时数据库，不影响服务）
/workspace/backend/.venv/bin/python /workspace/scripts/selfcheck_migration.py

# 3) 场景演练（对运行中的干净后端；产物写入 /workspace/verification）
/workspace/backend/.venv/bin/python /workspace/scripts/run_recovery_scenario.py

# 4) 前端（已 npm ci；构建校验可选）
cd /workspace/frontend && npm run dev
# 打开 http://127.0.0.1:5173/rehab_plan （恢复页控制台）
# 财务视角：http://127.0.0.1:5173/fund_expend
```

> 场景脚本断言的是「干净库首次演练」的终态；对已演练过的库重跑时，
> 首笔提交会按幂等规则直接返回原回执（这正是需求要求的行为），
> 此时按上面的命令清库重启即可复现 44/44。

## 接口一览（前缀 `/api/fund-migration`）

| 方法 路径 | 作用 |
| --- | --- |
| `POST /parse` | 金额原文归一预览，返回 `exact/amount_yuan` 或 `review/issues` |
| `POST /migrate` | 执行/重跑存量迁移（按 `source_key` upsert；不写回执、不扣账） |
| `GET /overview` | 迁移/审核/回执/扣账总览 |
| `GET /records` / `GET /vouchers` | 迁移台账 / 旧凭条清单（可按 stage/status/keyword/kind 过滤） |
| `GET /vouchers/{identifier}` | 按新号或旧号查凭条、旧签收结果与回执 |
| `GET /reviews?status=pending` | 待审核复核队列（预估/币种/范围等） |
| `POST /reviews/{id}/resolve` | 审核员确认整数元（`confirmed_amount_yuan`）或驳回 |
| `POST /writeoff` | 恢复页凭条核销提交（幂等核心入口） |
| `GET /receipts` | 最终恢复核销回执 |
| `GET /ledger` | 财务扣账流水（可按 fund_entry_id/stage/voucher 过滤） |
| `GET /history?stage_no=` | 按阶段号组装迁移与付款时间线 |
| `GET /stages` | 阶段号统计 |

兼容别名（同一服务、同一口径，注册顺序先于通用资源路由）：
`POST /api/rehab_plan/writeoff`、`GET /api/rehab_plan/settlement-vouchers`、
`POST /api/fund_expend/migration/run`、`GET /api/fund_expend/migration/history`、
`GET /api/fund_expend/migration/reviews`、`POST /api/fund_expend/writeoff`、
`GET /api/fund_expend/writeoffs`、`GET /api/fund_expend/ledger`。

## 幂等与不重复扣账的保证层次

1. 归一身份：`3万元` 与 `30000元` 解析为同一整数 30000；旧号先解析到规范 voucher_no。
2. 应用层：每凭条进程内 `threading.Lock` 串行化；客户端 `idempotency_key/request_id`
   命中 `fm_idem` 直接返回首次响应。
3. 存储层：`fm_receipts.voucher_no` 唯一、`fm_ledger.idem_key` 唯一、
   `fm_reviews.review_key` 唯一；写事务 `BEGIN IMMEDIATE`，竞争失败回读原结果。
4. 迁移层：只 upsert 迁移记录与审核项，结构上不接触回执/扣账；重跑时
   已核销记录以回执金额为准、已复核记录以确认金额为准，不被冲回。
