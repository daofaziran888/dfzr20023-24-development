"""收获批次领域服务：从鱼苗投放预估出塘规格，跨模块计算。"""
from __future__ import annotations

import re
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class HarvestService(BaseModuleService):
    MODULE = "harvest"
    ENTITY = "收获批次"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["收获日期", "养殖区", "出塘规格", "总重量", "收购商", "质量等级", "操作员"]
    REQUIRED_FIELDS = ["收获日期", "养殖区", "出塘规格"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交收获批次": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def predict_specification(self, aquafarm_zone: str) -> dict[str, Any] | None:
        """基于对应养殖区的鱼苗投放数据，预估出塘规格。"""
        if not aquafarm_zone:
            return None
        aquafarm = store.find("aquafarm", 0)
        all_farms = store.rows("aquafarm")
        target_zone = next(
            (row for row in all_farms
             if str(row.get("海域编号", "")) == aquafarm_zone or
             str(row.get("id", "")) == str(aquafarm_zone)),
            None
        )
        if not target_zone:
            return None
        # 查找所有鱼苗投放记录
        fry_rows = store.rows("fry_batch")
        related_fry = [
            row for row in fry_rows
            if str(row.get("鱼苗品种", "")) == str(target_zone.get("养殖品种", ""))
        ]
        if not related_fry:
            return None
        # 取最新投放批次的存活预估
        latest = max(related_fry, key=lambda r: str(r.get("投放日期", "")))
        survival_str = str(latest.get("存活预估", "85%"))
        survival_rate = 0.85
        rate_match = re.search(r"(\d+)", survival_str)
        if rate_match:
            survival_rate = int(rate_match.group(1)) / 100
        density_str = str(target_zone.get("投放密度", ""))
        density_match = re.search(r"(\d+)", density_str)
        initial_density = int(density_match.group(1)) if density_match else 10
        effective_density = initial_density * survival_rate
        estimated_spec = f"约{int(effective_density * 40)}g/尾"
        return {
            "aquafarm": target_zone.get("海域编号"),
            "breed": target_zone.get("养殖品种"),
            "fry_batch": latest.get("检疫编号"),
            "survival_rate": f"{int(survival_rate * 100)}%",
            "estimated_spec": estimated_spec,
            "effective_density": f"{effective_density:.1f}尾/m³",
        }

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        errors = []
        total_weight = str(values.get("总重量", ""))
        if total_weight:
            wt = re.search(r"[\d.]+", total_weight)
            if wt and float(wt.group()) <= 0:
                errors.append("总重量必须大于0")
        spec = str(values.get("出塘规格", ""))
        if spec and not re.search(r"\d+", spec):
            errors.append("出塘规格需包含数值")
        if errors:
            return None, errors
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        # 存入预测关联信息
        pred = self.predict_specification(values.get("养殖区", "") or str(entry["id"]))
        if pred:
            entry["_prediction"] = pred
        # 放行核对字段：按补打凭据号逐箱确认，待核箱不得计入可发箱
        entry["产品批次"] = values.get("产品批次", "")
        entry["总箱数"] = self._to_int(values.get("总箱数"))
        entry["已放行箱数"] = 0
        entry["可发箱数上限"] = 0
        entry["待核箱数"] = 0
        entry["放行凭据号"] = values.get("放行凭据号", "")
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    @staticmethod
    def _to_int(value: Any) -> int:
        match = re.search(r"\d+", str(value or ""))
        return int(match.group()) if match else 0

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 收获批次确认动作必须先过补打凭据的可发箱数校验，再走通用状态流转
        if action == "提交收获批次":
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("产品批次"):
                # 关联打码批次的收获单不得用通用动作跳过逐箱放行：有待核箱一律拦截
                from app.services.reprint import ReprintService

                reprint_svc = ReprintService()
                latest = reprint_svc._find_latest_by_batch(entry["产品批次"])
                if latest is not None and latest.get("待核箱数", 0) > 0:
                    return None, (
                        f"产品批次 {entry['产品批次']} 仍有 {latest['待核箱数']} 个待核箱，"
                        "请先在打码恢复台核实出纸，并按补打凭据号逐箱确认放行"
                    )
            error = self._validate_release(entry)
            if error:
                return None, error
        return super()._run_action(entry_id, action)

    def _validate_release(self, entry: dict[str, Any]) -> str:
        """按补打凭据号确认可发箱数：只能确认已出纸且有查验凭据的箱子。"""
        batch = entry.get("产品批次")
        if not batch:
            return ""  # 未接入打码批次的普通收获批次沿用原流程
        from app.services.reprint import ReprintService

        reprint_svc = ReprintService()
        open_entry = reprint_svc._find_latest_by_batch(batch)
        if open_entry is None:
            return f"产品批次 {batch} 没有补打凭据，无法按凭据确认放行"
        boxes = open_entry.get("箱子明细", [])
        releasable = [b for b in boxes if b.get("出纸状态") == "已出纸"]
        pending = [b for b in boxes if b.get("出纸状态") == "待核"]
        total = sum(
            1 for b in boxes if b.get("出纸状态") in ("已出纸", "待核", "未出纸")
        )
        already = int(entry.get("已放行箱数", 0))
        # 本轮申请放行的箱数由请求携带；通用动作入口未携带时按 0 增量校验
        requested = int(entry.get("_本次确认箱数", 0))
        if pending and already + requested > len(releasable):
            return (
                f"存在 {len(pending)} 个待核箱（{pending[0]['箱序号']} 出纸未知），"
                f"本批次最多确认 {len(releasable)} 箱，"
                "待核箱核实出纸前不得视作已打码放行"
            )
        if already + requested > total:
            return (
                f"产品批次 {batch} 共 {total} 箱，确认箱数不能超过实际箱数，"
                "不能把未出纸/待核箱确认成可发箱"
            )
        missing_cert = [b["箱序号"] for b in releasable if not b.get("查验凭据号")]
        if missing_cert:
            return f"箱 {missing_cert[0]} 缺少查验凭据号，不能放行"
        return ""

    def confirm_release(
        self, entry_id: int, box_count: int | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """收获员在原有「提交收获批次」动作上确认可发箱数，逐箱累加不超箱数。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            batch = entry.get("产品批次")
            if not batch:
                return None, "该收获批次未关联产品批次，沿用普通确认流程"
            from app.services.reprint import ReprintService

            reprint_svc = ReprintService()
            open_entry = reprint_svc._find_latest_by_batch(batch)
            if open_entry is None:
                return None, f"产品批次 {batch} 没有补打凭据，无法按凭据确认放行"
            boxes = open_entry.get("箱子明细", [])
            releasable = [b for b in boxes if b.get("出纸状态") == "已出纸"]
            pending = [b for b in boxes if b.get("出纸状态") == "待核"]
            total = sum(
                1 for b in boxes if b.get("出纸状态") in ("已出纸", "待核", "未出纸")
            )
            already = int(entry.get("已放行箱数", 0))
            # 缺省只确认尚未放行的可发箱差额，实现逐箱累加；显式箱数按本轮增量处理
            requested = (
                len(releasable) - already if box_count is None else int(box_count)
            )
            if requested <= 0:
                return None, (
                    f"产品批次 {batch} 的 {len(releasable)} 个可发箱均已放行，"
                    "不能重复确认造成超箱数"
                )
            entry["_本次确认箱数"] = requested
            error = self._validate_release(entry)
            if error:
                entry.pop("_本次确认箱数", None)
                return None, error
            entry.pop("_本次确认箱数", None)
            entry["已放行箱数"] = already + requested
            entry["可发箱数上限"] = len(releasable)
            entry["待核箱数"] = len(pending)
            entry["总箱数"] = total
            entry["放行凭据号"] = open_entry["补打凭据号"]
            entry["abnormal"] = bool(pending)
            if pending:
                # 还有待核箱：本批次只能部分确认，保持待确认等待下一轮核实
                entry["status"] = "待确认"
                entry["pending"] = True
                message = (
                    f"已按凭据 {open_entry['补打凭据号']} 确认 {entry['已放行箱数']} 箱可发，"
                    f"剩余 {len(pending)} 箱待核，不得计入放行"
                )
            else:
                entry["status"] = "已确认"
                entry["pending"] = False
                message = (
                    f"已按凭据 {open_entry['补打凭据号']} 确认全部 "
                    f"{entry['已放行箱数']} 箱可发，收获批次放行完成"
                )
            return entry, message