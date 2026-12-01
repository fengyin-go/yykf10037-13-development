"""复开/复工手续路由：损失补报、申请复开、补充取证、确认复工、抢险通行与交接班。

状态流转规则都在 app/services/reopen.py，本层只做参数传递。
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services.reopen import reopen_service

router = APIRouter(prefix="/api/reopen", tags=["复开复工手续"])


class ItemPayload(BaseModel):
    restore_id: int
    工程项名称: str
    施工范围: str
    材料批次: str


class AcceptancePayload(BaseModel):
    验收范围: str
    签认人: str
    验收日期: str


class LossReportPayload(BaseModel):
    报告编号: str
    item_id: int
    damage_id: int
    隐患内容: str
    材料批次: str


class ReopenPayload(BaseModel):
    report_id: int
    施工范围: list[str] = Field(default_factory=list)
    申请理由: str = ""


class EvidencePayload(BaseModel):
    证据内容: str
    覆盖范围: list[str] = Field(default_factory=list)
    取证人: str = ""


class PassagePayload(BaseModel):
    item_ids: list[int] = Field(default_factory=list)
    通行事由: str
    签发人: str = ""


@router.get("/items")
def list_items() -> dict:
    """工程项台账：材料复核状态、返工状态、施工状态。"""
    return {"items": reopen_service.list_items()}


@router.post("/items", response_model=ActionResult)
def register_item(payload: ItemPayload) -> ActionResult:
    item = reopen_service.register_item(
        restore_id=payload.restore_id,
        name=payload.工程项名称,
        scope=payload.施工范围,
        batch=payload.材料批次,
    )
    return ActionResult(ok=True, message=f"工程项「{item['工程项名称']}」已登记", entry=item)


@router.post("/items/{item_id}/acceptance", response_model=ActionResult)
def accept_item(item_id: int, payload: AcceptancePayload) -> ActionResult:
    """工程项验收：验收凭据一经写入不修改，保留当时范围和签认人。"""
    record, message = reopen_service.accept_item(
        item_id, scope=payload.验收范围, signatories=payload.签认人, accepted_date=payload.验收日期)
    return ActionResult(ok=record is not None, message=message, entry=record)


@router.post("/loss-reports", response_model=ActionResult)
def submit_loss_report(payload: LossReportPayload) -> ActionResult:
    """损失补报：落到具体工程项和损失记录；同一补报重复提交只起一份复工依据联。"""
    slip, message = reopen_service.submit_loss_report(
        report_no=payload.报告编号,
        item_id=payload.item_id,
        damage_id=payload.damage_id,
        hazard=payload.隐患内容,
        batch=payload.材料批次,
    )
    return ActionResult(ok=slip is not None, message=message, entry=slip)


@router.post("/items/{item_id}/reopen", response_model=ActionResult)
def apply_reopen(item_id: int, payload: ReopenPayload) -> ActionResult:
    """申请复开：返工状态进入"复开申请"。"""
    item, message = reopen_service.apply_reopen(
        item_id, report_id=payload.report_id,
        construction_scope=payload.施工范围, reason=payload.申请理由)
    return ActionResult(ok=item is not None, message=message, entry=item)


@router.get("/slips")
def list_slips() -> dict:
    """复工依据联台账：施工范围与损失评估补充的证据。"""
    return {"items": reopen_service.list_slips()}


@router.post("/slips/{slip_id}/evidence", response_model=ActionResult)
def supplement_evidence(slip_id: int, payload: EvidencePayload) -> ActionResult:
    """损失评估补充取证：须先收到复工依据联，有效补证返回原方案。"""
    slip, message = reopen_service.supplement_evidence(
        slip_id, content=payload.证据内容, covers=payload.覆盖范围, investigator=payload.取证人)
    return ActionResult(ok=slip is not None, message=message, entry=slip)


@router.post("/items/{item_id}/confirm-resumption", response_model=ActionResult)
def confirm_resumption(item_id: int) -> ActionResult:
    """确认复工：没有补证不允许跳级批准；复工前核对证据与施工范围。"""
    item, message = reopen_service.confirm_resumption(item_id)
    return ActionResult(ok=item is not None, message=message, entry=item)


@router.post("/passage", response_model=ActionResult)
def issue_passage(payload: PassagePayload) -> ActionResult:
    """抢险通行签发：已证实受影响的不签；尚未证明受影响的写明通行依据。"""
    permit, message = reopen_service.issue_passage(
        payload.item_ids, reason=payload.通行事由, issuer=payload.签发人)
    return ActionResult(ok=permit is not None, message=message, entry=permit)


@router.get("/reworkable")
def reworkable_items() -> dict:
    """施工班视角：现在可以从哪一段返工。"""
    return {"items": reopen_service.reworkable_items()}


@router.get("/handover")
def handover() -> dict:
    """值班员交接班：各工程项能否通行、凭何依据、返工流转到哪一步。"""
    return reopen_service.handover()
