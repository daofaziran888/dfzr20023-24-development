"""打码中断补打恢复领域服务。

业务约束（溯源链中断恢复）：
1. 按产品批次恢复中断打码，恢复的是原任务，必须沿用原溯源码，不另占新码、不增加印量；
2. 每次恢复生成/返回唯一补打凭据号，作为班组交接、重启刷新、收获放行的核对依据；
3. 出纸结果未知的箱子状态为「待核」，核实前不得视作已打码放行，接班人可领取核对责任；
4. 核实出纸后结论同步到收获待放行清单；收获员按凭据号逐箱确认，可发箱数不能超过实际箱数；
5. 已出纸标签锁定原产品批次，剩余数量变更不得把已打印标签改配给其他批次。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 出纸状态机：待核 -> 已出纸 / 未出纸；已出纸箱子进入放行清单，待核箱子不得放行
PRINTED = "已出纸"
PENDING = "待核"
NOT_PRINTED = "未出纸"
CANCELED = "已取消"
# 补打申请状态：待核（仍有未知箱）-> 已闭环（无待核箱）
OPEN_STATUS = "待核"
CLOSED_STATUS = "已闭环"


class ReprintService(BaseModuleService):
    MODULE = "reprint_request"
    ENTITY = "补打申请"
    OPERATION_TERM = "恢复打码"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "补打凭据号", "产品批次", "溯源码", "申请箱数", "已出纸箱数",
        "待核箱数", "中断原因", "申请人", "申请时间", "接班核对人",
    ]
    REQUIRED_FIELDS = ["产品批次"]
    STATUS_ORDER = [OPEN_STATUS, CLOSED_STATUS]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------
    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _recount(entry: dict[str, Any]) -> None:
        """根据箱子明细重算统计口径，保证三个箱数字段始终与明细一致。"""
        boxes = entry.get("箱子明细", [])
        entry["已出纸箱数"] = sum(1 for b in boxes if b.get("出纸状态") == PRINTED)
        entry["待核箱数"] = sum(1 for b in boxes if b.get("出纸状态") == PENDING)
        entry["申请箱数"] = sum(
            1 for b in boxes if b.get("出纸状态") in (PRINTED, PENDING, NOT_PRINTED)
        )
        entry["累计印量"] = sum(1 for b in boxes if b.get("出纸状态") in (PRINTED, PENDING))
        entry["status"] = OPEN_STATUS if entry["待核箱数"] > 0 else CLOSED_STATUS
        entry["pending"] = entry["待核箱数"] > 0
        entry["abnormal"] = entry["待核箱数"] > 0

    def _find_open_by_batch(self, batch: str) -> dict[str, Any] | None:
        return next(
            (
                row
                for row in store.rows(self.MODULE)
                if row.get("产品批次") == batch and row.get("status") == OPEN_STATUS
            ),
            None,
        )

    def _find_latest_by_batch(self, batch: str) -> dict[str, Any] | None:
        """按批次取最新一条补打申请（含已闭环），保证核实放行始终能找回原凭据。"""
        matches = [
            row for row in store.rows(self.MODULE)
            if row.get("产品批次") == batch
        ]
        return matches[-1] if matches else None

    def _find_by_credential(self, credential_no: str) -> dict[str, Any] | None:
        return next(
            (row for row in store.rows(self.MODULE)
             if row.get("补打凭据号") == credential_no),
            None,
        )

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 补打申请必须走「按产品批次恢复中断打码」入口，保证凭据号、原码与印量规则不被绕过
        batch = str((values or {}).get("产品批次", "")).strip()
        if batch:
            entry, message = self.open_recovery(batch, applicant=str(values.get("申请人", "")))
            return entry, [] if entry else [message]
        return None, ["补打申请只能由「按产品批次恢复中断打码」入口创建，请提供产品批次"]

    # ------------------------------------------------------------------
    # 1. 按产品批次恢复中断打码（幂等：重复恢复不新占码、不增加印量）
    # ------------------------------------------------------------------
    def open_recovery(
        self,
        product_batch: str,
        *,
        applicant: str = "",
        reason: str = "设备响应中断",
        box_count: int | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        product_batch = str(product_batch or "").strip()
        if not product_batch:
            return None, "缺少产品批次，无法恢复中断打码"
        with store.edit(self.MODULE):
            # 幂等：该批次已有待核申请时，恢复动作只返回原凭据与原码
            existing = self._find_open_by_batch(product_batch)
            if existing is not None:
                return existing, (
                    f"产品批次 {product_batch} 已存在中断打码恢复任务，"
                    f"沿用原补打凭据号 {existing['补打凭据号']} 与原溯源码 "
                    f"{existing['溯源码']}，未新占溯源码、未增加印量"
                )

            trace_rows = store.rows("trace_link")
            trace_row = next(
                (row for row in trace_rows if row.get("产品批次") == product_batch),
                None,
            )
            # 原任务存在 -> 恢复原码；不存在 -> 才允许分配新码（真正的新打码任务）
            if trace_row is not None:
                trace_code = str(trace_row["溯源码"])
                message = (
                    f"已恢复产品批次 {product_batch} 的中断打码任务，"
                    f"沿用原溯源码 {trace_code}，不另占新码"
                )
            else:
                trace_code = self._allocate_trace_code(trace_rows)
                message = (
                    f"产品批次 {product_batch} 无历史打码任务，已分配新溯源码 {trace_code}"
                )

            rows = store.rows(self.MODULE)
            new_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            credential_no = f"RP-{product_batch}-{new_id:03d}"
            total = int(box_count) if box_count else self._default_box_count(product_batch)
            boxes = [
                {
                    "箱序号": f"{trace_code}-{idx:03d}",
                    "溯源码": trace_code,
                    # 中断瞬间无法确认任何一箱的出纸结果，统一先挂待核
                    "出纸状态": PENDING,
                    "查验凭据号": "",
                    "可发箱": False,
                    "锁定批次": product_batch,
                }
                for idx in range(1, total + 1)
            ]
            entry = {
                "id": new_id,
                "status": OPEN_STATUS,
                "pending": True,
                "abnormal": True,
                "补打凭据号": credential_no,
                "产品批次": product_batch,
                "溯源码": trace_code,
                "申请箱数": total,
                "已出纸箱数": 0,
                "待核箱数": total,
                "累计印量": total,
                "中断原因": reason,
                "申请人": applicant or "当班操作员",
                "申请时间": self._now(),
                "接班核对人": "",
                "刷新次数": 0,
                "最近同步时间": self._now(),
                "箱子明细": boxes,
            }
            rows.append(entry)
            return entry, message

    @staticmethod
    def _allocate_trace_code(trace_rows: list[dict[str, Any]]) -> str:
        """仅在无原任务可恢复时分配新码；已被占用的码绝不重复发放。"""
        used = {str(row.get("溯源码", "")) for row in trace_rows}
        seq = 341
        while f"T{seq}" in used:
            seq += 1
        return f"T{seq}"

    @staticmethod
    def _default_box_count(product_batch: str) -> int:
        harvest_row = next(
            (row for row in store.rows("harvest") if row.get("产品批次") == product_batch),
            None,
        )
        if harvest_row and harvest_row.get("总箱数"):
            return int(harvest_row["总箱数"])
        return 1

    # ------------------------------------------------------------------
    # 2. 系统重启后刷新原补打申请：重新汇总出纸结论并同步收获待放行清单
    # ------------------------------------------------------------------
    def refresh_recovery(self, credential_no: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = self._find_by_credential(credential_no)
            if entry is None:
                return None, f"补打凭据号 {credential_no} 不存在，无法刷新"
            entry["刷新次数"] = int(entry.get("刷新次数", 0)) + 1
            entry["最近同步时间"] = self._now()
            self._recount(entry)
            released = self._sync_harvest(entry)
            return entry, (
                f"已刷新补打申请 {credential_no}，出纸结论同步到收获待放行清单："
                f"可发箱 {released} 箱，待核箱 {entry['待核箱数']} 箱"
            )

    def _sync_harvest(self, entry: dict[str, Any]) -> int:
        """把出纸结论落到对应收获批次的待放行字段，返回当前可发箱数。"""
        harvest_row = next(
            (row for row in store.rows("harvest")
             if row.get("产品批次") == entry["产品批次"]),
            None,
        )
        if harvest_row is None:
            return 0
        boxes = entry.get("箱子明细", [])
        releasable = sum(1 for b in boxes if b.get("出纸状态") == PRINTED)
        pending_verify = sum(1 for b in boxes if b.get("出纸状态") == PENDING)
        total_boxes = sum(
            1 for b in boxes if b.get("出纸状态") in (PRINTED, PENDING, NOT_PRINTED)
        )
        harvest_row["总箱数"] = total_boxes
        harvest_row["待核箱数"] = pending_verify
        harvest_row["放行凭据号"] = entry["补打凭据号"]
        # 已放行箱数只能由收获确认动作累加，刷新不下发放行结论，只给可发上限
        harvest_row["可发箱数上限"] = releasable
        harvest_row["abnormal"] = pending_verify > 0
        harvest_row["pending"] = True
        return releasable

    # ------------------------------------------------------------------
    # 3. 核实出纸结果（迟到的出纸确认走同一入口，保证与数量调整不冲突）
    # ------------------------------------------------------------------
    def verify_box(
        self,
        credential_no: str,
        box_serial: str,
        printed: bool,
        *,
        check_cert: str = "",
        verifier: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = self._find_by_credential(credential_no)
            if entry is None:
                return None, f"补打凭据号 {credential_no} 不存在"
            box = next(
                (b for b in entry.get("箱子明细", []) if b.get("箱序号") == box_serial),
                None,
            )
            if box is None:
                return None, (
                    f"箱序号 {box_serial} 不属于补打凭据 {credential_no}，"
                    "已出纸序号只能指向原产品批次，不能改配"
                )
            # 已锁定批次校验：任何情况下箱子的溯源码/批次都不允许被改配
            if box.get("锁定批次") != entry["产品批次"]:
                return None, "已打印标签锁定原产品批次，禁止改配到其他批次"

            before = box["出纸状态"]
            if printed:
                # 核实为真出纸：不新增印量（该箱早已计入累计印量），只把待核转已出纸
                box["出纸状态"] = PRINTED
                box["可发箱"] = True
                if check_cert:
                    box["查验凭据号"] = check_cert
                elif not box.get("查验凭据号"):
                    box["查验凭据号"] = f"CHK-{entry['产品批次']}-{box_serial[-3:]}"
                msg = (
                    f"箱 {box_serial} 核实确已出纸，溯源码 {box['溯源码']} "
                    f"仍归属批次 {entry['产品批次']}，未新占码、未增加印量，已进入待放行清单"
                )
            else:
                box["出纸状态"] = NOT_PRINTED
                box["可发箱"] = False
                msg = f"箱 {box_serial} 核实未出纸，标记为未出纸，不计入可发箱"
            if verifier:
                entry["接班核对人"] = verifier
            self._recount(entry)
            self._sync_harvest(entry)
            if before == PRINTED and printed:
                msg = f"箱 {box_serial} 已是已出纸结论，重复核实不重复计码、不增加印量"
            return entry, msg

    # ------------------------------------------------------------------
    # 4. 接班人领取待核箱的核对责任
    # ------------------------------------------------------------------
    def claim_verification(
        self, credential_no: str, verifier: str
    ) -> tuple[dict[str, Any] | None, str]:
        verifier = str(verifier or "").strip()
        if not verifier:
            return None, "请填写接班核对人，待核箱必须有可领取的核对责任"
        with store.edit(self.MODULE):
            entry = self._find_by_credential(credential_no)
            if entry is None:
                return None, f"补打凭据号 {credential_no} 不存在"
            if entry.get("待核箱数", 0) <= 0:
                return None, "该申请已无待核箱，无需领取核对责任"
            entry["接班核对人"] = verifier
            return entry, (
                f"{verifier} 已领取补打凭据 {credential_no} 下 "
                f"{entry['待核箱数']} 个待核箱的核对责任"
            )

    # ------------------------------------------------------------------
    # 5. 处置剩余数量变更：只能收缩未核实箱，已出纸标签不得改配
    # ------------------------------------------------------------------
    def adjust_remaining(
        self, credential_no: str, new_remaining: int
    ) -> tuple[dict[str, Any] | None, str]:
        try:
            new_remaining = int(new_remaining)
        except (TypeError, ValueError):
            return None, "剩余数量必须是整数"
        if new_remaining < 0:
            return None, "剩余数量不能为负"
        with store.edit(self.MODULE):
            entry = self._find_by_credential(credential_no)
            if entry is None:
                return None, f"补打凭据号 {credential_no} 不存在"
            pending_boxes = [
                b for b in entry["箱子明细"] if b.get("出纸状态") == PENDING
            ]
            if new_remaining > len(pending_boxes):
                return None, (
                    f"剩余待核箱只有 {len(pending_boxes)} 箱，"
                    "不能把数量调大后占用新码；如需新码请另开打码任务"
                )
            # 多出的待核箱取消打码；已出纸/已核实箱一律保持原批次原码，不参与改配
            to_cancel = len(pending_boxes) - new_remaining
            for box in pending_boxes[new_remaining:]:
                box["出纸状态"] = CANCELED
                box["可发箱"] = False
            self._recount(entry)
            self._sync_harvest(entry)
            return entry, (
                f"剩余数量调整为 {new_remaining} 箱，取消 {to_cancel} 个未核实箱；"
                "已出纸标签仍锁定原批次，未改配任何溯源码"
            )

    # ------------------------------------------------------------------
    # 6. 查询：凭据号 / 溯源码反查最初批次，重复恢复校验的依据
    # ------------------------------------------------------------------
    def trace_code_origin(self, trace_code: str) -> dict[str, Any]:
        trace_row = next(
            (row for row in store.rows("trace_link") if row.get("溯源码") == trace_code),
            None,
        )
        refs = [
            {
                "补打凭据号": row.get("补打凭据号"),
                "产品批次": row.get("产品批次"),
                "溯源码": row.get("溯源码"),
                "状态": row.get("status"),
                "累计印量": row.get("累计印量"),
            }
            for row in store.rows(self.MODULE)
            if row.get("溯源码") == trace_code
        ]
        return {
            "ok": trace_row is not None or bool(refs),
            "溯源码": trace_code,
            "最初产品批次": (trace_row or {}).get("产品批次")
            or (refs[0]["产品批次"] if refs else None),
            "占用次数": len(refs),
            "补打记录": refs,
        }

    # ------------------------------------------------------------------
    # 7. 收获待放行清单：按补打凭据号给出哪些箱子可发
    # ------------------------------------------------------------------
    def release_list(self, product_batch: str = "") -> list[dict[str, Any]]:
        entries = [
            row for row in store.rows(self.MODULE)
            if not product_batch or row.get("产品批次") == product_batch
        ]
        result = []
        for entry in entries:
            boxes = entry.get("箱子明细", [])
            result.append(
                {
                    "补打凭据号": entry["补打凭据号"],
                    "产品批次": entry["产品批次"],
                    "溯源码": entry["溯源码"],
                    "总箱数": sum(
                        1 for b in boxes
                        if b.get("出纸状态") in (PRINTED, PENDING, NOT_PRINTED)
                    ),
                    "可发箱数": sum(1 for b in boxes if b.get("出纸状态") == PRINTED),
                    "待核箱数": sum(1 for b in boxes if b.get("出纸状态") == PENDING),
                    "接班核对人": entry.get("接班核对人", ""),
                    "可发箱明细": [
                        {
                            "箱序号": b["箱序号"],
                            "查验凭据号": b.get("查验凭据号", ""),
                            "溯源码": b["溯源码"],
                        }
                        for b in boxes
                        if b.get("出纸状态") == PRINTED
                    ],
                    "待核箱明细": [
                        {"箱序号": b["箱序号"], "溯源码": b["溯源码"]}
                        for b in boxes
                        if b.get("出纸状态") == PENDING
                    ],
                }
            )
        return result
