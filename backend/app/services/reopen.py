"""恢复重建复开/复工手续：已验工程项发现新隐患后的返工状态机与抢险通行签发。

业务背景：
- 恢复重建此前没有"已验工程项发现新隐患后"的复开手续，本模块新增申请复开和复工办理；
  复工前用复工依据联核对损失评估补充的证据与施工范围。
- 返工状态按 复开申请 → 损失补证 → 确认复工 流转，没有补证就不允许跳级批准返工。
- 补报落到具体工程项和损失记录；历史验收保留当时范围和签认人，不修改原验收凭据。
- 处置涉及同批材料时，分开记录"已证实受影响"的工程项与"仍待复核"的范围。
- 同一损失补报的重复提交只起一份复工依据联。
- 损失评估收到复工依据联才能办理对应工程项的补充取证；
  有效补证返回原方案后，恢复重建才可推进施工和通行状态。
- 已证实受影响的工程项不能继续签发通行；尚未证明受影响的工程项，
  签发通行时必须能说明这次实际通行凭的什么依据。

角色分工：恢复重建（申请复开、确认复工）、损失评估（补充取证）、
值班员（抢险通行签发、交接班）、施工班（可返工段落查询）。
状态流转只允许在本服务里改，路由层不做业务判断。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.store import store

# 同批材料处置状态：分开记录，不修改原验收凭据
MATERIAL_NOT_INVOLVED = "未涉及同批材料"
MATERIAL_PENDING_REVIEW = "仍待复核"
MATERIAL_CONFIRMED_AFFECTED = "已证实受影响"

# 返工状态流转：复开申请 → 损失补证 → 确认复工
REWORK_NONE = "未启动"
REWORK_REOPEN_APPLIED = "复开申请"
REWORK_EVIDENCE_SUPPLEMENTED = "损失补证"
REWORK_RESUMPTION_CONFIRMED = "确认复工"

# 施工状态
CONSTRUCTION_NORMAL = "正常"
CONSTRUCTION_SUSPENDED = "停工待复开"
CONSTRUCTION_RESUMED = "复工"


def _next_id(module: str) -> int:
    rows = store.rows(module)
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _today() -> str:
    return date.today().isoformat()


class ReopenService:
    """复开/复工手续领域服务：所有返工状态流转都收口在这里。"""

    ITEM_TABLE = "restore_item"
    ACCEPTANCE_TABLE = "acceptance"
    REPORT_TABLE = "loss_report"
    SLIP_TABLE = "basis_slip"
    PERMIT_TABLE = "passage_permit"

    # ---- 台账查询 ----
    def list_items(self) -> list[dict[str, Any]]:
        return list(store.rows(self.ITEM_TABLE))

    def list_slips(self) -> list[dict[str, Any]]:
        return list(store.rows(self.SLIP_TABLE))

    def get_item(self, item_id: int) -> dict[str, Any] | None:
        return store.find(self.ITEM_TABLE, item_id)

    def get_acceptance(self, item_id: int) -> dict[str, Any] | None:
        """工程项的验收凭据。历史验收只此一份，保留当时范围和签认人。"""
        for row in store.rows(self.ACCEPTANCE_TABLE):
            if row.get("item_id") == item_id:
                return row
        return None

    def _slip_for_report(self, report_id: int) -> dict[str, Any] | None:
        for row in store.rows(self.SLIP_TABLE):
            if row.get("report_id") == report_id:
                return row
        return None

    # ---- 工程项登记与验收 ----
    def register_item(self, *, restore_id: int, name: str, scope: str, batch: str) -> dict[str, Any]:
        item = {
            "id": _next_id(self.ITEM_TABLE),
            "restore_id": restore_id,
            "工程项名称": name,
            "施工范围": scope,
            "材料批次": batch,
            "材料复核状态": MATERIAL_NOT_INVOLVED,
            "返工状态": REWORK_NONE,
            "施工状态": CONSTRUCTION_NORMAL,
            "原方案补证": [],
        }
        store.rows(self.ITEM_TABLE).append(item)
        return item

    def accept_item(
        self, item_id: int, *, scope: str, signatories: str, accepted_date: str
    ) -> tuple[dict[str, Any] | None, str]:
        """工程项验收。验收凭据一经写入不修改，历史验收保留当时范围和签认人。"""
        item = self.get_item(item_id)
        if item is None:
            return None, f"工程项 {item_id} 不存在"
        if self.get_acceptance(item_id) is not None:
            return None, "历史验收凭据不允许改写，保留当时范围和签认人"
        record = {
            "id": _next_id(self.ACCEPTANCE_TABLE),
            "item_id": item_id,
            "验收范围": scope,
            "签认人": signatories,
            "验收日期": accepted_date,
        }
        store.rows(self.ACCEPTANCE_TABLE).append(record)
        return record, f"{item['工程项名称']}已验收，验收凭据#{record['id']}"

    # ---- 损失补报：落到具体工程项和损失记录，起复工依据联 ----
    def submit_loss_report(
        self, *, report_no: str, item_id: int, damage_id: int, hazard: str, batch: str
    ) -> tuple[dict[str, Any] | None, str]:
        """登记损失补报并起复工依据联（送达损失评估）。

        同一损失补报的重复提交只起一份复工依据联；
        同批材料分开记录"已证实受影响"的工程项与"仍待复核"的范围，不修改原验收凭据。
        """
        for report in store.rows(self.REPORT_TABLE):
            if report.get("报告编号") == report_no:
                slip = self._slip_for_report(report["id"])
                return slip, f"损失补报{report_no}已提交过，沿用复工依据联#{slip['id']}（同一补报只起一份）"
        item = self.get_item(item_id)
        if item is None:
            return None, f"工程项 {item_id} 不存在，补报须落到具体工程项"
        if store.find("damage", damage_id) is None:
            return None, f"损失记录 {damage_id} 不存在，补报须落到具体损失记录"
        if batch != item.get("材料批次"):
            return None, f"补报材料批次{batch}与工程项用料{item.get('材料批次')}不一致"

        report = {
            "id": _next_id(self.REPORT_TABLE),
            "报告编号": report_no,
            "item_id": item_id,
            "damage_id": damage_id,
            "隐患内容": hazard,
            "材料批次": batch,
            "提交日期": _today(),
        }
        store.rows(self.REPORT_TABLE).append(report)

        # 同批材料处置：本项已证实受影响并停工；同批其余工程项仍待复核；原验收凭据不动
        item["材料复核状态"] = MATERIAL_CONFIRMED_AFFECTED
        item["施工状态"] = CONSTRUCTION_SUSPENDED
        for other in store.rows(self.ITEM_TABLE):
            if (
                other["id"] != item_id
                and other.get("材料批次") == batch
                and other.get("材料复核状态") == MATERIAL_NOT_INVOLVED
            ):
                other["材料复核状态"] = MATERIAL_PENDING_REVIEW

        slip = {
            "id": _next_id(self.SLIP_TABLE),
            "report_id": report["id"],
            "item_id": item_id,
            "damage_id": damage_id,
            "施工范围": [],
            "补充证据": [],
            "已送达损失评估": True,
            "起联日期": _today(),
        }
        store.rows(self.SLIP_TABLE).append(slip)
        return slip, f"已登记损失补报{report_no}，起复工依据联#{slip['id']}并送达损失评估"

    # ---- 申请复开（恢复重建） ----
    def apply_reopen(
        self, item_id: int, *, report_id: int, construction_scope: list[str], reason: str
    ) -> tuple[dict[str, Any] | None, str]:
        """申请复开：已验工程项发现新隐患后的复开手续入口，返工状态进入"复开申请"。"""
        item = self.get_item(item_id)
        if item is None:
            return None, f"工程项 {item_id} 不存在"
        if item["材料复核状态"] != MATERIAL_CONFIRMED_AFFECTED:
            return None, f"{item['工程项名称']}尚未证实受影响，不进入复开手续"
        if item["返工状态"] != REWORK_NONE:
            return None, f"返工状态已流转至「{item['返工状态']}」，不能重复申请复开"
        report = store.find(self.REPORT_TABLE, report_id)
        if report is None or report.get("item_id") != item_id:
            return None, "复开申请须关联本工程项的损失补报"
        scope = [str(part).strip() for part in construction_scope if str(part).strip()]
        if not scope:
            return None, "复开申请须明确施工范围"

        slip = self._slip_for_report(report_id)
        slip["施工范围"] = scope
        item["返工状态"] = REWORK_REOPEN_APPLIED
        item["复开申请"] = {"report_id": report_id, "申请理由": reason, "申请日期": _today()}
        return item, f"{item['工程项名称']}已申请复开，待损失评估凭复工依据联补充取证"

    # ---- 补充取证（损失评估） ----
    def supplement_evidence(
        self, slip_id: int, *, content: str, covers: list[str], investigator: str
    ) -> tuple[dict[str, Any] | None, str]:
        """损失评估办理补充取证：须先收到复工依据联，有效补证返回原方案。"""
        slip = store.find(self.SLIP_TABLE, slip_id)
        if slip is None or not slip.get("已送达损失评估"):
            return None, "损失评估未收到复工依据联，不能办理补充取证"
        item = self.get_item(slip["item_id"])
        if item["返工状态"] not in (REWORK_REOPEN_APPLIED, REWORK_EVIDENCE_SUPPLEMENTED):
            return None, f"返工状态为「{item['返工状态']}」，须先申请复开再办理补充取证"
        covers = [str(part).strip() for part in covers if str(part).strip()]
        if not covers:
            return None, "补充证据须标明覆盖的施工范围"

        evidence = {
            "证据内容": content,
            "覆盖范围": covers,
            "取证人": investigator,
            "取证日期": _today(),
        }
        slip["补充证据"].append(evidence)
        # 有效补证返回原方案后，恢复重建才可推进施工和通行状态
        item.setdefault("原方案补证", []).append(evidence)
        item["返工状态"] = REWORK_EVIDENCE_SUPPLEMENTED
        return slip, f"补充证据已登记并返回原方案，{item['工程项名称']}进入损失补证"

    # ---- 确认复工（恢复重建） ----
    def confirm_resumption(self, item_id: int) -> tuple[dict[str, Any] | None, str]:
        """确认复工：没有补证就不允许跳级批准返工；

        复工前用复工依据联核对损失评估补充的证据与施工范围。
        """
        item = self.get_item(item_id)
        if item is None:
            return None, f"工程项 {item_id} 不存在"
        if item["返工状态"] == REWORK_NONE:
            return None, f"{item['工程项名称']}未申请复开，不能确认复工"
        if item["返工状态"] == REWORK_REOPEN_APPLIED:
            return None, "没有补证就不允许跳级批准返工：请先完成损失补证"
        if item["返工状态"] == REWORK_RESUMPTION_CONFIRMED:
            return None, f"{item['工程项名称']}已确认复工，不能重复办理"

        application = item.get("复开申请") or {}
        slip = self._slip_for_report(application.get("report_id"))
        if slip is None:
            return None, "缺少复工依据联，不能确认复工"
        covered: set[str] = set()
        for evidence in slip["补充证据"]:
            covered |= set(evidence.get("覆盖范围", []))
        missing = [part for part in slip["施工范围"] if part not in covered]
        if missing:
            return None, f"复工依据联核对不通过：补充证据未覆盖施工范围（{'、'.join(missing)}）"

        item["返工状态"] = REWORK_RESUMPTION_CONFIRMED
        item["施工状态"] = CONSTRUCTION_RESUMED
        return item, f"{item['工程项名称']}依据联核对通过，已确认复工"

    # ---- 抢险通行签发（值班员） ----
    def issue_passage(
        self, item_ids: list[int], *, reason: str, issuer: str
    ) -> tuple[dict[str, Any] | None, str]:
        """抢险通行签发。

        已证实受影响的工程项不能继续签发通行；
        尚未证明受影响的工程项可以通行，但许可上必须写明这次实际通行凭的什么依据。
        """
        if not item_ids:
            return None, "通行路线不能为空"
        bases: list[dict[str, Any]] = []
        for item_id in item_ids:
            item = self.get_item(item_id)
            if item is None:
                return None, f"工程项 {item_id} 不存在"
            name = item["工程项名称"]
            if item["材料复核状态"] == MATERIAL_CONFIRMED_AFFECTED:
                return None, f"{name}已证实受影响，不能继续签发通行"
            acceptance = self.get_acceptance(item_id)
            if acceptance is None:
                return None, f"{name}没有验收凭据，通行无依据"
            note = (
                f"凭原验收凭据#{acceptance['id']}"
                f"（验收范围：{acceptance['验收范围']}，签认人：{acceptance['签认人']}）"
            )
            if item["材料复核状态"] == MATERIAL_PENDING_REVIEW:
                note += f"；同批材料{item['材料批次']}隐患仍待复核，本工程项尚未证明受影响"
            bases.append({
                "item_id": item_id,
                "工程项名称": name,
                "依据类型": "原验收凭据",
                "acceptance_id": acceptance["id"],
                "依据说明": note,
            })

        permit = {
            "id": _next_id(self.PERMIT_TABLE),
            "路线工程项": list(item_ids),
            "通行事由": reason,
            "签发人": issuer,
            "签发日期": _today(),
            "依据说明": bases,
        }
        store.rows(self.PERMIT_TABLE).append(permit)
        return permit, f"已签发抢险通行许可#{permit['id']}，途经{len(item_ids)}个工程项"

    # ---- 施工班 / 值班员查询 ----
    def reworkable_items(self) -> list[dict[str, Any]]:
        """施工班视角：现在可以从哪一段返工（已证实受影响的工程项及其返工状态）。"""
        return [
            {
                "item_id": item["id"],
                "工程项名称": item["工程项名称"],
                "施工范围": item["施工范围"],
                "返工状态": item["返工状态"],
                "施工状态": item["施工状态"],
            }
            for item in store.rows(self.ITEM_TABLE)
            if item.get("材料复核状态") == MATERIAL_CONFIRMED_AFFECTED
        ]

    def handover(self) -> dict[str, Any]:
        """值班员交接班：各工程项能否通行、凭何依据、返工流转到哪一步。"""
        items: list[dict[str, Any]] = []
        for item in store.rows(self.ITEM_TABLE):
            acceptance = self.get_acceptance(item["id"])
            if item["材料复核状态"] == MATERIAL_CONFIRMED_AFFECTED:
                passage = "禁止签发通行（已证实受影响）"
            elif acceptance is None:
                passage = "无验收凭据，不能签发通行"
            elif item["材料复核状态"] == MATERIAL_PENDING_REVIEW:
                passage = f"可签发通行（凭原验收凭据#{acceptance['id']}，须注明同批材料仍待复核）"
            else:
                passage = f"可签发通行（凭原验收凭据#{acceptance['id']}）"
            items.append({
                "item_id": item["id"],
                "工程项名称": item["工程项名称"],
                "材料复核状态": item["材料复核状态"],
                "返工状态": item["返工状态"],
                "施工状态": item["施工状态"],
                "验收凭据": acceptance,
                "通行结论": passage,
            })
        return {
            "交接日期": _today(),
            "工程项": items,
            "复工依据联": len(store.rows(self.SLIP_TABLE)),
            "已签发通行许可": len(store.rows(self.PERMIT_TABLE)),
        }


reopen_service = ReopenService()
