"""打码中断恢复业务测试 — 覆盖 H52/T340 中断、补打凭据、待核责任与收获放行。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


class ReprintRecoveryTests(unittest.TestCase):
    """全部用例基于种子数据中的 H52 中断场景（12 箱，末箱 T340-012 出纸未知）。"""

    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.db_path = str(Path(cls.tempdir.name) / "workbench.sqlite3")
        from app.store import store
        cls._original_path = store.path
        store.rebind(cls.db_path)
        from app.main import app
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        from app.store import store
        store.rebind(str(cls._original_path))
        cls.tempdir.cleanup()

    # ---------------- 恢复中断打码：幂等、不占新码 ----------------

    def test_01_recover_returns_credential_and_keeps_t340(self):
        resp = self.client.post("/api/reprint/recover", json={
            "product_batch": "H52", "applicant": "陈海生",
        })
        data = resp.json()
        self.assertTrue(data["ok"], data["message"])
        entry = data["entry"]
        # 必须给出补打凭据号，且沿用原码 T340，不能另占新码
        self.assertEqual(entry["补打凭据号"], "RP-H52-001")
        self.assertEqual(entry["溯源码"], "T340")
        self.assertEqual(entry["产品批次"], "H52")
        self.assertIn("未新占溯源码", data["message"])

    def test_02_repeated_recovery_does_not_consume_new_code_or_volume(self):
        before = self.client.get("/api/reprint/trace-code/T340").json()
        resp = self.client.post("/api/reprint/recover", json={"product_batch": "H52"})
        data = resp.json()
        self.assertTrue(data["ok"])
        # 重复恢复仍是同一条申请、同一个凭据、同一个码
        self.assertEqual(data["entry"]["补打凭据号"], "RP-H52-001")
        self.assertEqual(data["entry"]["溯源码"], "T340")
        after = self.client.get("/api/reprint/trace-code/T340").json()
        self.assertEqual(before["占用次数"], after["占用次数"])
        # 累计印量保持 12，重复恢复不增加印量
        self.assertEqual(data["entry"]["累计印量"], 12)
        listings = self.client.get("/api/reprint_request").json()["items"]
        h52 = [r for r in listings if r["产品批次"] == "H52"]
        self.assertEqual(len(h52), 1)

    def test_03_new_batch_without_history_gets_new_code(self):
        resp = self.client.post("/api/reprint/recover", json={
            "product_batch": "H99", "box_count": 3,
        })
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["溯源码"], "T341")
        # 再恢复一次必须幂等，不得发放 T342
        again = self.client.post("/api/reprint/recover", json={"product_batch": "H99"}).json()
        self.assertEqual(again["entry"]["溯源码"], "T341")
        self.assertEqual(again["entry"]["补打凭据号"], data["entry"]["补打凭据号"])

    # ---------------- 待核状态与工作台标识 ----------------

    def test_04_unknown_box_marked_pending_not_releasable(self):
        entry = self._get_credential("RP-H52-001")
        last_box = next(b for b in entry["箱子明细"] if b["箱序号"] == "T340-012")
        self.assertEqual(last_box["出纸状态"], "待核")
        self.assertFalse(last_box["可发箱"])
        # 工作台必须把该申请标成待核，不能视作已打码放行
        self.assertEqual(entry["status"], "待核")
        self.assertTrue(entry["pending"])
        self.assertTrue(entry["abnormal"])
        self.assertEqual(entry["待核箱数"], 1)
        self.assertEqual(entry["已出纸箱数"], 11)

    def test_05_release_list_only_lists_eleven_boxes(self):
        resp = self.client.get("/api/reprint/release-list?product_batch=H52")
        items = resp.json()["items"]
        h52 = next(i for i in items if i["产品批次"] == "H52")
        self.assertEqual(h52["可发箱数"], 11)
        self.assertEqual(h52["待核箱数"], 1)
        self.assertEqual(len(h52["可发箱明细"]), 11)
        self.assertEqual(h52["待核箱明细"][0]["箱序号"], "T340-012")

    # ---------------- 收获放行：先确认 11 箱，不能确认 12/13 ----------------

    def test_06_harvest_confirms_only_eleven_boxes(self):
        resp = self.client.post("/api/reprint/harvest/6/confirm-release", json={})
        data = resp.json()
        self.assertTrue(data["ok"], data["message"])
        self.assertEqual(data["entry"]["已放行箱数"], 11)
        self.assertEqual(data["entry"]["待核箱数"], 1)
        self.assertEqual(data["entry"]["放行凭据号"], "RP-H52-001")
        # 还有待核箱，批次保持待确认，不能整体放行
        self.assertEqual(data["entry"]["status"], "待确认")

    def test_07_cannot_confirm_twelve_or_thirteen_boxes(self):
        # 再确认 2 箱会到 13 箱，超过可发上限，必须拒绝
        resp = self.client.post("/api/reprint/harvest/6/confirm-release", json={"box_count": 2})
        data = resp.json()
        self.assertFalse(data["ok"])
        self.assertIn("待核箱", data["message"])
        # 即使声称 1 箱（凑成 12）也不行：末箱出纸未核实
        resp = self.client.post("/api/reprint/harvest/6/confirm-release", json={"box_count": 1})
        self.assertFalse(resp.json()["ok"])
        # 已放行箱数没有被错误累加
        entry = self.client.get("/api/harvest/6").json()
        self.assertEqual(entry["已放行箱数"], 11)

    def test_07b_generic_action_blocked_while_pending_box(self):
        # 通用「提交收获批次」动作不得绕过逐箱放行，有待核箱时必须拦截
        resp = self.client.post("/api/harvest/6/actions", json={"action": "提交收获批次"})
        data = resp.json()
        self.assertFalse(data["ok"])
        self.assertIn("待核箱", data["message"])
        # 普通收获批次（未关联打码批次）不受影响，仍可走原流程
        other = self.client.post("/api/harvest/3/actions", json={"action": "提交确认"})
        self.assertTrue(other.json()["ok"])

    # ---------------- 重启刷新：结论重新同步收获待放行清单 ----------------

    def test_08_refresh_after_restart_syncs_conclusion(self):
        resp = self.client.post("/api/reprint/refresh", json={
            "credential_no": "RP-H52-001",
        })
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(data["entry"]["刷新次数"], 1)
        self.assertIn("收获待放行清单", data["message"])
        harvest = self.client.get("/api/harvest/6").json()
        self.assertEqual(harvest["可发箱数上限"], 11)
        self.assertEqual(harvest["待核箱数"], 1)
        self.assertEqual(harvest["放行凭据号"], "RP-H52-001")

    def test_09_refresh_unknown_credential_rejected(self):
        resp = self.client.post("/api/reprint/refresh", json={"credential_no": "RP-NOPE"})
        self.assertFalse(resp.json()["ok"])

    # ---------------- 接班人领取核对责任 ----------------

    def test_10_next_shift_claims_verification_duty(self):
        resp = self.client.post("/api/reprint/claim", json={
            "credential_no": "RP-H52-001", "verifier": "夜班接班人小刘",
        })
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["接班核对人"], "夜班接班人小刘")
        # 不填核对人不能领取
        bad = self.client.post("/api/reprint/claim", json={
            "credential_no": "RP-H52-001", "verifier": "",
        })
        self.assertFalse(bad.json()["ok"])

    # ---------------- 核实 T340 真的出纸：不新占码、不增印量 ----------------

    def test_11_verify_last_box_keeps_code_and_batch(self):
        resp = self.client.post("/api/reprint/verify", json={
            "credential_no": "RP-H52-001",
            "box_serial": "T340-012",
            "printed": True,
            "check_cert": "CHK-H52-12",
            "verifier": "夜班接班人小刘",
        })
        data = resp.json()
        self.assertTrue(data["ok"], data["message"])
        entry = data["entry"]
        self.assertEqual(entry["待核箱数"], 0)
        self.assertEqual(entry["已出纸箱数"], 12)
        # 印量不变：待核转已出纸不产生新码
        self.assertEqual(entry["累计印量"], 12)
        box = next(b for b in entry["箱子明细"] if b["箱序号"] == "T340-012")
        self.assertEqual(box["溯源码"], "T340")
        self.assertEqual(box["锁定批次"], "H52")
        self.assertEqual(box["查验凭据号"], "CHK-H52-12")

    def test_12_trace_code_origin_points_to_h52(self):
        origin = self.client.get("/api/reprint/trace-code/T340").json()
        self.assertTrue(origin["ok"])
        self.assertEqual(origin["最初产品批次"], "H52")
        for record in origin["补打记录"]:
            self.assertEqual(record["溯源码"], "T340")

    def test_13_repeated_verify_does_not_double_count(self):
        first = self.client.post("/api/reprint/verify", json={
            "credential_no": "RP-H52-001", "box_serial": "T340-012", "printed": True,
        }).json()
        self.assertTrue(first["ok"])
        self.assertEqual(first["entry"]["累计印量"], 12)
        self.assertEqual(first["entry"]["已出纸箱数"], 12)

    # ---------------- 核实后按原批次确认最后一箱，总数只能是 12 ----------------

    def test_14_harvest_confirms_final_box_totals_twelve(self):
        resp = self.client.post("/api/reprint/harvest/6/confirm-release", json={})
        data = resp.json()
        self.assertTrue(data["ok"], data["message"])
        self.assertEqual(data["entry"]["已放行箱数"], 12)
        self.assertEqual(data["entry"]["待核箱数"], 0)
        self.assertEqual(data["entry"]["status"], "已确认")

    def test_15_cannot_confirm_beyond_twelve_boxes(self):
        resp = self.client.post("/api/reprint/harvest/6/confirm-release", json={})
        data = resp.json()
        # 全部 12 箱已放行，再确认必须被拦下，绝不能出现 13 箱
        self.assertFalse(data["ok"])
        self.assertTrue(
            "不能超过实际箱数" in data["message"] or "均已放行" in data["message"]
        )
        entry = self.client.get("/api/harvest/6").json()
        self.assertEqual(entry["已放行箱数"], 12)

    # ---------------- 剩余数量变更：不能改配已出纸标签 ----------------

    def test_16_adjust_cannot_reassign_printed_labels(self):
        # H99 有 3 个待核箱；调大被拒绝，防止借调整占用新码
        too_big = self.client.post("/api/reprint/adjust", json={
            "credential_no": self._h99_credential(), "new_remaining": 5,
        })
        self.assertFalse(too_big.json()["ok"])
        # 收缩到 2 箱：只取消未核实箱
        ok = self.client.post("/api/reprint/adjust", json={
            "credential_no": self._h99_credential(), "new_remaining": 2,
        }).json()
        self.assertTrue(ok["ok"])
        # H52 已出纸的 12 个箱子批次锁定不变
        entry = self._get_credential("RP-H52-001")
        printed = [b for b in entry["箱子明细"] if b["出纸状态"] == "已出纸"]
        self.assertEqual(len(printed), 12)
        self.assertTrue(all(b["锁定批次"] == "H52" and b["溯源码"] == "T340"
                            for b in printed))

    def test_17_late_print_confirmation_conflicts_with_adjustment(self):
        """迟到的出纸确认与数量调整同窗：出纸事实优先，箱子仍回原批次原码。"""
        credential = self._h99_credential()
        # 先把剩余从 2 收缩到 1（取消一个待核箱）
        self.client.post("/api/reprint/adjust", json={
            "credential_no": credential, "new_remaining": 1,
        })
        canceled = next(
            b for b in self._get_credential(credential)["箱子明细"]
            if b["出纸状态"] == "已取消"
        )
        # 迟到的出纸确认到达：该箱确实出了纸，必须能核实回来，且不换码不换批次
        resp = self.client.post("/api/reprint/verify", json={
            "credential_no": credential,
            "box_serial": canceled["箱序号"],
            "printed": True,
        })
        data = resp.json()
        self.assertTrue(data["ok"], data["message"])
        box = next(b for b in data["entry"]["箱子明细"]
                   if b["箱序号"] == canceled["箱序号"])
        self.assertEqual(box["出纸状态"], "已出纸")
        self.assertEqual(box["溯源码"], "T341")
        self.assertEqual(box["锁定批次"], "H99")

    def test_18_verify_unknown_box_serial_rejected(self):
        resp = self.client.post("/api/reprint/verify", json={
            "credential_no": "RP-H52-001",
            "box_serial": "T999-001",
            "printed": True,
        })
        self.assertFalse(resp.json()["ok"])

    # ---------------- 通用资源路由与模块注册 ----------------

    def test_19_reprint_module_listable_and_filterable(self):
        resp = self.client.get("/api/reprint_request?产品批次=H52")
        data = resp.json()
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(data["total"], 1)
        self.assertTrue(all(r["产品批次"] == "H52" for r in data["items"]))

    def test_20_generic_create_routed_to_recovery(self):
        # 通用登记入口必须收敛到恢复逻辑：带批次即建恢复任务，且同样不绕过原码规则
        resp = self.client.post("/api/reprint_request", json={
            "values": {"产品批次": "H77", "申请人": "测试员"},
        })
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["entry"]["补打凭据号"].startswith("RP-H77-"))
        # 缺批次时拒绝，防止凭空造补打申请
        bad = self.client.post("/api/reprint_request", json={"values": {}})
        self.assertFalse(bad.json()["ok"])
        # 通用动作接口不得执行任何状态流转
        action = self.client.post("/api/reprint_request/1/actions", json={"action": "提交确认"})
        self.assertFalse(action.json()["ok"])

    # ---------------- 辅助 ----------------

    def _get_credential(self, credential_no: str) -> dict:
        rows = self.client.get("/api/reprint_request").json()["items"]
        return next(r for r in rows if r["补打凭据号"] == credential_no)

    def _h99_credential(self) -> str:
        rows = self.client.get("/api/reprint_request").json()["items"]
        return next(r["补打凭据号"] for r in rows if r["产品批次"] == "H99")


if __name__ == "__main__":
    unittest.main()
