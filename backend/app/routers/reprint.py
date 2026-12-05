"""打码中断恢复 API：恢复原任务、重启刷新、出纸核实、责任领取、数量变更、放行清单。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services.harvest import HarvestService
from app.services.reprint import ReprintService

router = APIRouter(prefix="/api/reprint", tags=["打码中断恢复"])

reprint_svc = ReprintService()
harvest_svc = HarvestService()


class RecoveryPayload(BaseModel):
    product_batch: str = Field(description="产品批次，如 H52")
    applicant: str = ""
    reason: str = "设备响应中断"
    box_count: int | None = Field(default=None, description="可选：申请箱数")


class CredentialPayload(BaseModel):
    credential_no: str


class VerifyPayload(BaseModel):
    credential_no: str
    box_serial: str
    printed: bool
    check_cert: str = ""
    verifier: str = ""


class ClaimPayload(BaseModel):
    credential_no: str
    verifier: str


class AdjustPayload(BaseModel):
    credential_no: str
    new_remaining: int


class ReleaseConfirmPayload(BaseModel):
    box_count: int | None = None


def _result(entry: dict[str, Any] | None, message: str) -> ActionResult:
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/recover", response_model=ActionResult)
def recover_interrupted(payload: RecoveryPayload) -> ActionResult:
    """按产品批次恢复中断打码：返回补打凭据号；重复恢复沿用原码、不占新码。"""
    entry, message = reprint_svc.open_recovery(
        payload.product_batch.strip(),
        applicant=payload.applicant,
        reason=payload.reason,
        box_count=payload.box_count,
    )
    return _result(entry, message)


@router.post("/refresh", response_model=ActionResult)
def refresh_recovery(payload: CredentialPayload) -> ActionResult:
    """系统重启后刷新原补打申请，出纸结论重新同步到收获待放行清单。"""
    entry, message = reprint_svc.refresh_recovery(payload.credential_no.strip())
    return _result(entry, message)


@router.post("/verify", response_model=ActionResult)
def verify_box(payload: VerifyPayload) -> ActionResult:
    """核实单个箱子的出纸结果（迟到的出纸确认同样走这里）。"""
    entry, message = reprint_svc.verify_box(
        payload.credential_no.strip(),
        payload.box_serial.strip(),
        payload.printed,
        check_cert=payload.check_cert,
        verifier=payload.verifier,
    )
    return _result(entry, message)


@router.post("/claim", response_model=ActionResult)
def claim_verification(payload: ClaimPayload) -> ActionResult:
    """接班人领取待核箱的核对责任。"""
    entry, message = reprint_svc.claim_verification(
        payload.credential_no.strip(), payload.verifier.strip()
    )
    return _result(entry, message)


@router.post("/adjust", response_model=ActionResult)
def adjust_remaining(payload: AdjustPayload) -> ActionResult:
    """处置剩余数量变更：只收缩未核实箱，已出纸标签锁定原批次不改配。"""
    entry, message = reprint_svc.adjust_remaining(
        payload.credential_no.strip(), payload.new_remaining
    )
    return _result(entry, message)


@router.get("/trace-code/{trace_code}")
def trace_code_origin(trace_code: str) -> dict[str, Any]:
    """溯源码反查最初对应批次与占用次数，证明重复恢复没有新占码。"""
    return reprint_svc.trace_code_origin(trace_code)


@router.get("/release-list")
def release_list(product_batch: str = "") -> dict[str, Any]:
    """收获待放行清单：按补打凭据号列出可发箱与待核箱。"""
    items = reprint_svc.release_list(product_batch.strip())
    return {"ok": True, "items": items}


@router.post("/harvest/{harvest_id}/confirm-release", response_model=ActionResult)
def confirm_harvest_release(
    harvest_id: int, payload: ReleaseConfirmPayload
) -> ActionResult:
    """收获员在原有提交收获批次动作上，按凭据确认可发箱数。"""
    entry, message = harvest_svc.confirm_release(harvest_id, payload.box_count)
    return _result(entry, message)
