"""测试恢复重建复开/复工手续：东段先验、西段复开、抢险通行、补证流转与历史验收保护。

数据流：损失补报 → 起复工依据联（送达损失评估）→ 申请复开 → 补充取证（返回原方案）
→ 确认复工；已证实受影响不能签发通行，仍待复核须写明通行依据。
"""
from __future__ import annotations

import unittest

from app.services.reopen import (
    CONSTRUCTION_RESUMED,
    CONSTRUCTION_SUSPENDED,
    MATERIAL_CONFIRMED_AFFECTED,
    MATERIAL_PENDING_REVIEW,
    REWORK_EVIDENCE_SUPPLEMENTED,
    REWORK_REOPEN_APPLIED,
    REWORK_RESUMPTION_CONFIRMED,
    reopen_service,
)
from app.store import store

DAMAGE_ID = 2  # 种子损失记录：厦门市集美区 基础设施 道路桥梁损毁


def _item(name: str, scope: str, batch: str) -> dict:
    return reopen_service.register_item(restore_id=2, name=name, scope=scope, batch=batch)


class TestBridgeReopenScenario(unittest.TestCase):
    """验收场景：先验东段，再对西段复开，分别尝试只走东段与经过西段的通行，
    同时办补证，核对没有跳过补证，回到历史验收仍是原范围和原签认人。"""

    def test_full_scenario(self):
        svc = reopen_service
        batch = "场景批次-01"
        # 先验东段
        east = _item("场景1-桥面东段", "东段K0+000~K1+200", batch)
        west = _item("场景1-桥面西段", "西段K1+200~K2+400", batch)
        acceptance, msg = svc.accept_item(
            east["id"], scope="东段K0+000~K1+200", signatories="张三、李四", accepted_date="2026-10-20")
        self.assertIsNotNone(acceptance, msg)
        acceptance_count = len(store.rows("acceptance"))

        # 西段在通行前补报同批材料的新隐患（落到具体工程项和损失记录）
        slip, msg = svc.submit_loss_report(
            report_no="RPT-S1-001", item_id=west["id"], damage_id=DAMAGE_ID,
            hazard="同批预应力钢束锈蚀隐患", batch=batch)
        self.assertIsNotNone(slip, msg)
        self.assertTrue(slip["已送达损失评估"])
        # 同批材料分开记录：西段已证实受影响，东段仍待复核；西段停工
        self.assertEqual(west["材料复核状态"], MATERIAL_CONFIRMED_AFFECTED)
        self.assertEqual(east["材料复核状态"], MATERIAL_PENDING_REVIEW)
        self.assertEqual(west["施工状态"], CONSTRUCTION_SUSPENDED)

        # 再对西段复开；东段尚未证实受影响，不进入复开手续
        item, msg = svc.apply_reopen(
            west["id"], report_id=slip["report_id"],
            construction_scope=["西段K1+200~K2+400"], reason="新隐患返工")
        self.assertIsNotNone(item, msg)
        self.assertEqual(west["返工状态"], REWORK_REOPEN_APPLIED)
        rejected, msg = svc.apply_reopen(
            east["id"], report_id=slip["report_id"],
            construction_scope=["东段K0+000~K1+200"], reason="试探")
        self.assertIsNone(rejected)
        self.assertIn("尚未证实受影响", msg)

        # 值班员接到只走东段的抢险通行申请：已有验收与等待复核冲突，
        # 东段尚未证明受影响 → 批准，但许可上写明这次实际通行凭的依据
        permit, msg = svc.issue_passage([east["id"]], reason="抢险物资运输", issuer="值班员王五")
        self.assertIsNotNone(permit, msg)
        basis = permit["依据说明"][0]
        self.assertEqual(basis["acceptance_id"], acceptance["id"])
        self.assertIn("原验收凭据", basis["依据说明"])
        self.assertIn("尚未证明受影响", basis["依据说明"])

        # 经过西段的通行：西段已证实受影响 → 不能继续签发通行
        denied, msg = svc.issue_passage([east["id"], west["id"]], reason="抢险物资运输", issuer="值班员王五")
        self.assertIsNone(denied)
        self.assertIn("已证实受影响", msg)

        # 核对没有跳过补证：未补证直接确认复工 → 不允许跳级批准返工
        skipped, msg = svc.confirm_resumption(west["id"])
        self.assertIsNone(skipped)
        self.assertIn("跳级", msg)
        self.assertEqual(west["返工状态"], REWORK_REOPEN_APPLIED)

        # 同时办补证：同一损失补报的重复提交只起一份复工依据联
        report_count = len(store.rows("loss_report"))
        slip_again, msg = svc.submit_loss_report(
            report_no="RPT-S1-001", item_id=west["id"], damage_id=DAMAGE_ID,
            hazard="同批预应力钢束锈蚀隐患", batch=batch)
        self.assertEqual(slip_again["id"], slip["id"])
        self.assertEqual(len(store.rows("loss_report")), report_count)
        self.assertIn("只起一份", msg)

        # 损失评估凭复工依据联办理补充取证，有效补证返回原方案
        supplemented, msg = svc.supplement_evidence(
            slip["id"], content="钻芯检测报告：西段钢束锈蚀属实",
            covers=["西段K1+200~K2+400"], investigator="检测中心赵工")
        self.assertIsNotNone(supplemented, msg)
        self.assertEqual(west["返工状态"], REWORK_EVIDENCE_SUPPLEMENTED)
        self.assertEqual(len(west["原方案补证"]), 1)

        # 补证齐全后确认复工，施工状态推进为复工
        confirmed, msg = svc.confirm_resumption(west["id"])
        self.assertIsNotNone(confirmed, msg)
        self.assertEqual(west["返工状态"], REWORK_RESUMPTION_CONFIRMED)
        self.assertEqual(west["施工状态"], CONSTRUCTION_RESUMED)

        # 已证实受影响的西段确认复工后仍不能签发通行
        denied, msg = svc.issue_passage([west["id"]], reason="复查通行", issuer="值班员王五")
        self.assertIsNone(denied)
        self.assertIn("已证实受影响", msg)

        # 回到历史验收仍是原范围和原签认人，验收凭据未被修改、未新增
        acc_now = svc.get_acceptance(east["id"])
        self.assertEqual(acc_now["验收范围"], "东段K0+000~K1+200")
        self.assertEqual(acc_now["签认人"], "张三、李四")
        self.assertEqual(len(store.rows("acceptance")), acceptance_count)

        # 施工班：现在可以从哪一段返工 → 只有西段
        names = [row["工程项名称"] for row in svc.reworkable_items()]
        self.assertIn("场景1-桥面西段", names)
        self.assertNotIn("场景1-桥面东段", names)

        # 值班员交接班：东段可通行（凭原验收凭据），西段禁止通行
        handover = svc.handover()
        conclusions = {row["item_id"]: row["通行结论"] for row in handover["工程项"]}
        self.assertIn("可签发通行", conclusions[east["id"]])
        self.assertIn("仍待复核", conclusions[east["id"]])
        self.assertIn("禁止签发通行", conclusions[west["id"]])


class TestReopenRules(unittest.TestCase):
    """复开/复工手续的硬性规则。"""

    def test_evidence_requires_received_slip(self):
        """损失评估未收到复工依据联，不能办理补充取证。"""
        slip, msg = reopen_service.supplement_evidence(
            999999, content="钻芯报告", covers=["某段"], investigator="赵工")
        self.assertIsNone(slip)
        self.assertIn("复工依据联", msg)

    def test_evidence_requires_reopen_first(self):
        """未申请复开不能补充取证：返工状态按复开申请、损失补证、确认复工流转。"""
        batch = "规则批次-顺序"
        item = _item("规则-顺序桥段", "顺序段", batch)
        slip, msg = reopen_service.submit_loss_report(
            report_no="RPT-ORDER-1", item_id=item["id"], damage_id=DAMAGE_ID,
            hazard="钢束隐患", batch=batch)
        self.assertIsNotNone(slip, msg)
        result, msg = reopen_service.supplement_evidence(
            slip["id"], content="钻芯报告", covers=["顺序段"], investigator="赵工")
        self.assertIsNone(result)
        self.assertIn("复开", msg)
        self.assertEqual(item["返工状态"], "未启动")

    def test_confirm_requires_evidence_coverage(self):
        """复工前用复工依据联核对：补充证据未覆盖施工范围则不能确认复工。"""
        batch = "规则批次-覆盖"
        item = _item("规则-覆盖桥段", "甲段、乙段", batch)
        slip, _ = reopen_service.submit_loss_report(
            report_no="RPT-COVER-1", item_id=item["id"], damage_id=DAMAGE_ID,
            hazard="钢束隐患", batch=batch)
        reopen_service.apply_reopen(
            item["id"], report_id=slip["report_id"],
            construction_scope=["甲段", "乙段"], reason="返工")
        reopen_service.supplement_evidence(
            slip["id"], content="甲段钻芯报告", covers=["甲段"], investigator="赵工")
        denied, msg = reopen_service.confirm_resumption(item["id"])
        self.assertIsNone(denied)
        self.assertIn("未覆盖施工范围", msg)
        self.assertIn("乙段", msg)
        # 补齐乙段证据后才能确认复工
        reopen_service.supplement_evidence(
            slip["id"], content="乙段钻芯报告", covers=["乙段"], investigator="赵工")
        confirmed, msg = reopen_service.confirm_resumption(item["id"])
        self.assertIsNotNone(confirmed, msg)

    def test_acceptance_is_immutable(self):
        """历史验收保留当时范围和签认人，不允许改写。"""
        item = _item("规则-验收桥段", "验收段", "规则批次-验收")
        record, msg = reopen_service.accept_item(
            item["id"], scope="验收段原范围", signatories="张三、李四", accepted_date="2026-10-20")
        self.assertIsNotNone(record, msg)
        again, msg = reopen_service.accept_item(
            item["id"], scope="改写范围", signatories="别人", accepted_date="2026-11-01")
        self.assertIsNone(again)
        self.assertIn("不允许改写", msg)
        current = reopen_service.get_acceptance(item["id"])
        self.assertEqual(current["验收范围"], "验收段原范围")
        self.assertEqual(current["签认人"], "张三、李四")

    def test_report_lands_on_item_and_damage(self):
        """补报必须落到具体工程项和损失记录，且材料批次与工程项用料一致。"""
        item = _item("规则-补报桥段", "补报段", "规则批次-补报")
        slip, msg = reopen_service.submit_loss_report(
            report_no="RPT-BAD-1", item_id=999999, damage_id=DAMAGE_ID,
            hazard="隐患", batch="规则批次-补报")
        self.assertIsNone(slip)
        self.assertIn("工程项", msg)
        slip, msg = reopen_service.submit_loss_report(
            report_no="RPT-BAD-2", item_id=item["id"], damage_id=999999,
            hazard="隐患", batch="规则批次-补报")
        self.assertIsNone(slip)
        self.assertIn("损失记录", msg)
        slip, msg = reopen_service.submit_loss_report(
            report_no="RPT-BAD-3", item_id=item["id"], damage_id=DAMAGE_ID,
            hazard="隐患", batch="别的批次")
        self.assertIsNone(slip)
        self.assertIn("材料批次", msg)

    def test_same_batch_split_without_touching_acceptance(self):
        """同批材料分开记录已证实受影响与仍待复核，且不修改原验收凭据。"""
        batch = "规则批次-同批"
        affected = _item("规则-同批甲段", "甲段", batch)
        pending = _item("规则-同批乙段", "乙段", batch)
        reopen_service.accept_item(
            pending["id"], scope="乙段原范围", signatories="张三、李四", accepted_date="2026-10-20")
        reopen_service.submit_loss_report(
            report_no="RPT-BATCH-1", item_id=affected["id"], damage_id=DAMAGE_ID,
            hazard="钢束隐患", batch=batch)
        self.assertEqual(affected["材料复核状态"], MATERIAL_CONFIRMED_AFFECTED)
        self.assertEqual(pending["材料复核状态"], MATERIAL_PENDING_REVIEW)
        acceptance = reopen_service.get_acceptance(pending["id"])
        self.assertEqual(acceptance["验收范围"], "乙段原范围")
        self.assertEqual(acceptance["签认人"], "张三、李四")

    def test_passage_requires_acceptance(self):
        """没有验收凭据的工程项，通行无依据。"""
        item = _item("规则-无验收段", "无验收段", "规则批次-无验收")
        permit, msg = reopen_service.issue_passage([item["id"]], reason="抢险", issuer="值班员")
        self.assertIsNone(permit)
        self.assertIn("没有验收凭据", msg)


if __name__ == "__main__":
    unittest.main()
