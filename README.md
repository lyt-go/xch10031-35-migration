# 林火防控指挥调度系统

瞭望员、巡护队员和指挥长共同管理森林火险监测预警和扑救调度，记录火情信息和队伍部署，核验火险等级后发布禁火令并启动扑救响应。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 瞭望塔登记 | `watchtower_reg` | 塔台档案 | 塔台编号、所在林区、经纬坐标 |
| 火险等级 | `fire_risk` | 等级评估 | 评估区域、气象因素、植被干燥度 |
| 巡护队伍 | `patrol_team` | 队伍档案 | 队伍编号、所属林区、队伍人数 |
| 值守记录 | `duty_watch` | 值班日志 | 值班人员、值守塔台、班次时段 |
| 火情报告 | `fire_report` | 火情档案 | 发现时间、火点位置、火势描述 |
| 扑救调度 | `dispatch_order` | 调度指令 | 关联火情、调度队伍、调度人数 |
| 隔离带开设 | `fireline_build` | 开设记录 | 关联火情、开设位置、隔离带宽度 |
| 装备使用 | `equipment_use` | 装备档案 | 装备名称、装备类型、存放地点 |
| 航空巡护 | `aerial_patrol` | 飞行任务 | 任务编号、巡护区域、飞行路线 |
| 禁火令发布 | `fireban_issue` | 禁火令 | 令号、发布区域、禁止行为 |
| 培训演练 | `training_exercise` | 演练记录 | 演练名称、演练类型、参与单位 |
| 气象站监测 | `weather_station` | 气象数据 | 监测站点、气温、风速 |
| 过火评估 | `burn_area` | 评估档案 | 关联火情、过火面积、林木损失 |
| 灾后恢复 | `rehab_plan` | 恢复方案 | 关联火情、恢复区域、恢复措施 |
| 宣传行动 | `propaganda_camp` | 宣传活动 | 活动主题、宣传方式、覆盖村组 |
| 违规记录 | `violate_record` | 查处档案 | 违规行为、违规地点、违规人员 |
| 志愿者队伍 | `volunteer_team` | 志愿档案 | 队伍名称、负责人、队伍人数 |
| 经费支出 | `fund_expend` | 经费台账 | 支出项目、资金来源、预算金额 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 经费存量迁移与恢复结算核销（专项）

经费支出存量中「元 / 万元 / 备注」并存的实际支出，以及灾后恢复阶段已签发、
带旧号和签收结果的结算凭条，统一迁移到整数元口径，供财务在恢复阶段确认付款时
按同一口径追查核销金额依据。

- 归一引擎 `app/services/fund_amount.py`：`3万元` 与 `30000元` 归一为同一
  整数 `30000`；原文（`raw_amount_text`）与旧号、旧签收结果始终保留。
  含预估/约算（预估、约、暂定…）、币种不清或外币、金额范围（`3万～5万元`）、
  无法解析、换算后非整数元等文字一律判为 `review`，只进审核队列，
  不生成可支付金额；审核员在 `POST /api/fund-migration/reviews/{id}/resolve`
  确认整数元后才可核销。
- 领域服务 `app/services/fund_migration.py` + 仓库 `fund_migration_store.py`：
  迁移按稳定 `source_key` 可重跑且不写回执/扣账；核销入口
  `POST /api/fund-migration/writeoff` 对同一旧凭条只出一张回执、一笔扣账
  （进程锁 + `fm_receipts.voucher_no` / `fm_ledger.idem_key` 唯一约束 +
  客户端幂等键），重复提交返回原回执；扣账回写 `fund_expend` 经费条目
  （`spent_amount_yuan` / `balance_amount_yuan` / `payment_records`）。
- 按阶段号（示例 `RH-2026-09`）通过 `GET /api/fund-migration/history`
  查看迁移批次、迁移记录、审核、回执与财务扣账时间线；兼容别名挂在
  `/api/rehab_plan/*` 与 `/api/fund_expend/migration/*`。
- 前端在「灾后恢复」页（`/rehab_plan`）嵌入恢复核销控制台
  （`FundMigrationPanel.vue`，提交/迁移/审核/回执/历史），在「经费支出」页
  （`/fund_expend`）嵌入财务视角的迁移与扣账历史。
- 端到端核对脚本与证据见 `verification/README.md`：
  `scripts/selfcheck_migration.py`（51 项逻辑/并发自检）与
  `scripts/run_recovery_scenario.py`（北沟 3 万元挂起首提→重发→估算试办
  的 44 项场景断言，含直读 SQLite 核对）。
