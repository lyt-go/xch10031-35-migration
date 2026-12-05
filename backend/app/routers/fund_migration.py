"""经费存量迁移与恢复结算核销接口。

路由层只做参数搬运与 HTTP 契约，所有归一化、审核分流、幂等核销和扣账
规则都在 ``app.services.fund_migration`` 中。

主入口前缀 ``/api/fund-migration``；另挂一组与既有模块路径风格一致的
兼容别名（``/api/fund_expend/...``、``/api/rehab_plan/...``），方便财务
从经费支出页、审核员从灾后恢复页用同一套口径追查。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.services.fund_migration import fund_migration_service as service

router = APIRouter(prefix="/api/fund-migration", tags=["经费迁移与恢复核销"])
alias_router = APIRouter(tags=["经费迁移兼容入口"])


class _FlexiblePayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    def as_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=False)


class MigrationRunPayload(_FlexiblePayload):
    stage_no: str | None = Field(default=None)
    note: str | None = Field(default=None)


class ParsePayload(_FlexiblePayload):
    amount_text: Any = Field(default=None)
    value: Any = Field(default=None)


class WriteoffPayload(_FlexiblePayload):
    voucher_no: str | None = Field(default=None)
    amount_text: Any = Field(default=None)
    stage_no: str | None = Field(default=None)


class ReviewResolvePayload(_FlexiblePayload):
    action: str = Field(default="confirm")
    confirmed_amount_yuan: int | None = Field(default=None)
    amount_text: str | None = Field(default=None)
    resolver: str | None = Field(default=None)
    note: str | None = Field(default=None)


@router.get("/overview")
def migration_overview() -> dict[str, Any]:
    return service.overview()


@router.post("/parse")
def parse_amount(payload: ParsePayload) -> dict[str, Any]:
    data = payload.as_dict()
    value: Any = None
    for key in ("amount_text", "amount", "raw_amount_text", "raw_amount",
                "amount_raw", "value", "text", "raw", "金额原文", "金额"):
        candidate = data.get(key)
        if candidate not in (None, ""):
            value = candidate
            break
    return service.parse_amount_text(value)


@router.post("/migrate")
def run_migration(payload: MigrationRunPayload) -> dict[str, Any]:
    return service.run_migration(stage_no=payload.stage_no, note=payload.note)


@router.get("/records")
def list_records(stage_no: str | None = None, status: str | None = None,
                 keyword: str | None = None, kind: str | None = None) -> dict[str, Any]:
    items = service.list_records(stage_no=stage_no, status=status, keyword=keyword, kind=kind)
    return {"items": items, "total": len(items)}


@router.get("/vouchers")
def list_vouchers(stage_no: str | None = None, status: str | None = None,
                  keyword: str | None = None) -> dict[str, Any]:
    items = service.list_records(stage_no=stage_no, status=status, keyword=keyword, kind="voucher")
    return {"items": items, "total": len(items)}


@router.get("/vouchers/{voucher_no}")
def get_voucher(voucher_no: str) -> dict[str, Any]:
    record = service.get_record(voucher_no)
    if record is None:
        return {"ok": False, "message": f"旧凭条 {voucher_no} 未在迁移台账中找到",
                "voucher": None, "receipts": []}
    # 回执按迁移后的规范 voucher_no 落库；用旧号查询时先解析到规范号再取回执。
    canonical = str(record.get("voucher_no") or voucher_no)
    receipts = service.list_receipts(voucher_no=canonical)
    if not receipts and canonical != voucher_no:
        receipts = service.list_receipts(voucher_no=voucher_no)
    return {"ok": True, "voucher": record, "receipts": receipts}


@router.get("/reviews")
def list_reviews(status: str | None = "pending") -> dict[str, Any]:
    items = service.list_reviews(status=status)
    return {"items": items, "total": len(items), "pending": sum(1 for r in items if r["status"] == "pending")}


@router.post("/reviews/{review_id}/resolve")
def resolve_review(review_id: int, payload: ReviewResolvePayload) -> dict[str, Any]:
    return service.resolve_review(review_id, payload.as_dict())


@router.post("/writeoff")
def writeoff(payload: WriteoffPayload) -> dict[str, Any]:
    return service.submit_writeoff(payload.as_dict())


@router.get("/receipts")
def list_receipts(voucher_no: str | None = None, stage_no: str | None = None) -> dict[str, Any]:
    items = service.list_receipts(voucher_no=voucher_no, stage_no=stage_no)
    return {"items": items, "total": len(items)}


@router.get("/ledger")
def list_ledger(fund_entry_id: int | None = None, stage_no: str | None = None,
                voucher_no: str | None = None) -> dict[str, Any]:
    items = service.list_ledger(fund_entry_id=fund_entry_id, stage_no=stage_no,
                                voucher_no=voucher_no)
    total = sum(int(item["amount_yuan"]) for item in items)
    return {"items": items, "total": len(items), "deducted_total_yuan": total}


@router.get("/history")
def migration_history(stage_no: str | None = None) -> dict[str, Any]:
    return service.history(stage_no=stage_no)


@router.get("/stages")
def list_stages() -> dict[str, Any]:
    items = service.stages()
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------------------
# 兼容别名：同一服务、同一口径，按既有模块路径暴露。
# ---------------------------------------------------------------------------
@alias_router.post("/api/fund_expend/migration/run")
def fund_expend_migration_run(payload: MigrationRunPayload) -> dict[str, Any]:
    return service.run_migration(stage_no=payload.stage_no, note=payload.note)


@alias_router.get("/api/fund_expend/migration/history")
def fund_expend_history(stage_no: str | None = None) -> dict[str, Any]:
    return service.history(stage_no=stage_no)


@alias_router.get("/api/fund_expend/migration/reviews")
def fund_expend_reviews(status: str | None = "pending") -> dict[str, Any]:
    items = service.list_reviews(status=status)
    return {"items": items, "total": len(items)}


@alias_router.post("/api/fund_expend/writeoff")
def fund_expend_writeoff(payload: WriteoffPayload) -> dict[str, Any]:
    return service.submit_writeoff(payload.as_dict())


@alias_router.get("/api/fund_expend/writeoffs")
def fund_expend_receipts(voucher_no: str | None = None,
                         stage_no: str | None = None) -> dict[str, Any]:
    items = service.list_receipts(voucher_no=voucher_no, stage_no=stage_no)
    return {"items": items, "total": len(items)}


@alias_router.get("/api/fund_expend/ledger")
def fund_expend_ledger(fund_entry_id: int | None = None, stage_no: str | None = None,
                       voucher_no: str | None = None) -> dict[str, Any]:
    items = service.list_ledger(fund_entry_id=fund_entry_id, stage_no=stage_no,
                               voucher_no=voucher_no)
    return {"items": items, "total": len(items),
            "deducted_total_yuan": sum(int(i["amount_yuan"]) for i in items)}


@alias_router.post("/api/rehab_plan/writeoff")
def rehab_writeoff(payload: WriteoffPayload) -> dict[str, Any]:
    return service.submit_writeoff(payload.as_dict())


@alias_router.get("/api/rehab_plan/settlement-vouchers")
def rehab_settlement_vouchers(stage_no: str | None = None) -> dict[str, Any]:
    items = service.list_records(stage_no=stage_no, kind="voucher")
    return {"items": items, "total": len(items)}
