"""价格基线核对 / 比价领用的专用领域接口。

通用资源动作接口之外，提供语义化的核对面板数据源，方便页面与外部脚本
直接读取候选报价、价格依据单、样本资格与基线复核结论。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.routers.resource import require_service
from app.services import quote_support as qs
from app.store import store

router = APIRouter(prefix="/api", tags=["基线核对与比价领用"])


class BackfillPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class ClaimPayload(BaseModel):
    baseline_id: int | str | None = None


class IssuePayload(BaseModel):
    remark: str | None = None


@router.get("/price_baseline/{baseline_id}/review")
def get_review(baseline_id: int) -> dict[str, Any]:
    service = require_service("price_baseline")
    entry = service.get_entry(baseline_id)
    if entry is None:
        return {"ok": False, "message": "基线不存在"}
    review = qs.review_baseline(entry)
    return {
        "ok": True,
        "baseline": entry,
        "scope": review["scope"],
        "review": review,
        "basis": entry.get("confirmed_basis") or entry.get("basis"),
        "rounds": entry.get("rounds", []),
    }


@router.post("/price_baseline/{baseline_id}/review")
def post_review(baseline_id: int) -> dict[str, Any]:
    service = require_service("price_baseline")
    result = service.review(baseline_id)
    return result


@router.post("/price_baseline/{baseline_id}/recompute")
def post_recompute(baseline_id: int) -> dict[str, Any]:
    service = require_service("price_baseline")
    return service.recompute_baseline(baseline_id)


@router.get("/price_baseline/{baseline_id}/candidates")
@router.get("/price_baseline/{baseline_id}/verify")
@router.get("/price_baseline/{baseline_id}/check")
def get_candidates(baseline_id: int) -> dict[str, Any]:
    return get_review(baseline_id)


@router.post("/price_baseline/{baseline_id}/confirm")
@router.post("/price_baseline/{baseline_id}/activate")
def confirm_baseline(baseline_id: int, payload: IssuePayload | None = None) -> dict[str, Any]:
    service = require_service("price_baseline")
    return service.issue_baseline(baseline_id, payload.remark if payload else None)


@router.get("/price_baseline/{baseline_id}/basis")
def get_basis(baseline_id: int) -> dict[str, Any]:
    entry = store.find("price_baseline", baseline_id)
    if entry is None:
        return {"ok": False, "message": "基线不存在"}
    basis = entry.get("confirmed_basis") or entry.get("basis")
    return {
        "ok": basis is not None,
        "basis": basis,
        "rounds": entry.get("rounds", []),
        "confirmed": bool(entry.get("confirmed")),
    }


@router.post("/price_baseline/{baseline_id}/issue")
def issue_baseline(baseline_id: int, payload: IssuePayload | None = None) -> dict[str, Any]:
    service = require_service("price_baseline")
    return service.issue_baseline(baseline_id, payload.remark if payload else None)


@router.post("/price_baseline/{baseline_id}/backfill")
def backfill_sample(baseline_id: int, payload: BackfillPayload) -> dict[str, Any]:
    service = require_service("price_baseline")
    return service.backfill_sample(baseline_id, payload.values)


@router.get("/sample_store/{sample_id}/qualification")
def sample_qualification(sample_id: int, baseline_id: int | None = None) -> dict[str, Any]:
    sample = store.find("sample_store", sample_id)
    if sample is None:
        return {"ok": False, "message": "样本不存在"}
    scope: dict[str, str] = {"product": "", "spec": "", "site": ""}
    baseline = store.find("price_baseline", baseline_id) if baseline_id is not None else None
    if baseline is not None:
        scope = qs.scope_of(baseline)
    evaluation = qs.evaluate_sample(sample, scope)
    return {"ok": True, "qualification": evaluation, "consumed_by": sample.get("consumed_by", [])}


@router.get("/price_compare/{compare_id}/baseline-check")
def compare_baseline_check(compare_id: int) -> dict[str, Any]:
    service = require_service("price_compare")
    entry = service.get_entry(compare_id)
    if entry is None:
        return {"ok": False, "message": "比价批次不存在"}
    check = service.baseline_check(compare_id)
    return {"ok": check["usable"], "check": check, "entry": entry}


@router.post("/price_compare/{compare_id}/claim")
def compare_claim(compare_id: int, payload: ClaimPayload | None = None) -> dict[str, Any]:
    service = require_service("price_compare")
    baseline_id = payload.baseline_id if payload else None
    return service.claim_baseline(compare_id, baseline_id)


@router.post("/price_compare/{compare_id}/run")
def compare_run(compare_id: int) -> dict[str, Any]:
    service = require_service("price_compare")
    return service.run_compare(compare_id)


@router.post("/dev/seed-scenario")
def seed_scenario() -> dict[str, Any]:
    """一键载入题面 Z19 走查场景（幂等），方便人工/演示核对。"""
    from app.bootstrap import bootstrap, ZERO_PRODUCT

    already = any(b.get("商品标识") == ZERO_PRODUCT for b in store.rows("price_baseline"))
    bootstrap()
    return {"ok": True, "already_loaded": already, "message": "走查场景已就绪" if not already else "场景此前已载入"}
