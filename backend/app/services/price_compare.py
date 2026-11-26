"""比价计算器领域服务：跨站点计算商品价差比例与最低价站点，负责比价批次的调度与失败重试。

数据链路位置：比价计算层，消费价格基线库的生效基线与各站点采集价格，
产出的比价结果供变价告警与比价导出通道消费。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.services import quote_support as qs
from app.store import store


class PriceCompareService(BaseModuleService):
    MODULE = "price_compare"
    ENTITY = "比价结果"
    OPERATION_TERM = "计算"
    LIST_FIELDS = ["比价批次", "商品标识", "最低价站点", "价差比例", "计算时间"]
    REQUIRED_FIELDS = ["比价批次", "商品标识", "最低价站点"]
    STATUS_ORDER = ["排队中", "已计算", "计算失败"]
    ACTION_RULES = {"开始计算": "已计算", "重试计算": "计算失败"}
    NEGATIVE_ACTIONS = []

    CLAIM_ACTIONS = {"领用基线", "认领基线", "选择基线"}
    CHECK_ACTIONS = {"核对基线依据", "核对依据", "基线核对"}

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        items, total = super().list_entries(**kwargs)
        for entry in items:
            self._attach_summary(entry)
        return items, total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        if entry is not None:
            self._attach_summary(entry)
        return entry

    def _attach_summary(self, entry: dict[str, Any]) -> None:
        check = entry.get("baseline_check")
        if isinstance(check, dict):
            entry["baseline_usable"] = check.get("usable")
            entry["explanation"] = check.get("explanation", "")
            entry["adopted_identities"] = check.get("adopted_identities", [])
        else:
            entry["baseline_usable"] = None
            entry["explanation"] = entry.get("结果说明", "")

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", {"ok": False}

        if action in self.CLAIM_ACTIONS:
            baseline_id = None
            if payload is not None and getattr(payload, "remark", None):
                baseline_id = payload.remark
            result = self.claim_baseline(entry_id, baseline_id)
            return entry, result["message"], {"ok": result["ok"], "baseline_check": result.get("check")}

        if action in self.CHECK_ACTIONS:
            check = self.baseline_check(entry_id)
            return entry, check["explanation"], {"ok": check["usable"], "baseline_check": check}

        if action == "开始计算":
            result = self.run_compare(entry_id)
            check = result.get("baseline_check")
            return entry, result["message"], {"ok": result["ok"], "baseline_check": check}

        if action == "重试计算":
            # 重试不是简单改状态：重新走基线领用核对，基线仍未确认则继续失败。
            result = self.run_compare(entry_id, is_retry=True)
            check = result.get("baseline_check")
            return entry, result["message"], {"ok": result["ok"], "baseline_check": check}

        moved, message = super().run_action(entry_id, action, payload)
        return moved, message, {}

    # ---- 基线领用与依据核对 ----

    def _scope_from_compare(self, entry: dict[str, Any]) -> dict[str, str]:
        return {
            "product": str(entry.get("商品标识", "") or ""),
            "spec": str(entry.get("归一规格", "") or ""),
            "site": str(entry.get("站点范围", "") or entry.get("站点", "") or ""),
        }

    def baseline_check(self, entry_id: int, explicit_baseline_id: int | None = None) -> dict[str, Any]:
        """从页面样本库核对本轮基线依据及可用性。"""
        entry = store.find(self.MODULE, entry_id)
        scope = self._scope_from_compare(entry) if entry else {"product": "", "spec": "", "site": ""}

        baseline = None
        if explicit_baseline_id is not None:
            baseline = store.find("price_baseline", int(explicit_baseline_id))
        elif entry is not None and entry.get("claimed_baseline_id"):
            baseline = store.find("price_baseline", int(entry["claimed_baseline_id"]))
        if baseline is None and entry is not None:
            baseline = qs.latest_baseline_for_goods(
                scope["product"], scope["spec"] or None, scope["site"] or None
            )

        if baseline is None:
            # 找一条同商品基线用于解释“为什么不能领用”
            any_baseline = qs.latest_baseline_for_goods(scope["product"])
            hint = ""
            if any_baseline is not None:
                hint = f"最近基线 #{any_baseline.get('id')} 当前状态为「{any_baseline.get('status')}」，尚未核对签发。"
            return {
                "usable": False,
                "code": "no_baseline",
                "baseline_id": None,
                "adopted_identities": [],
                "explanation": (
                    f"商品 {scope['product'] or '—'} 没有任何价格基线申请，暂不能领用基线或开始比价。{hint}"
                ).strip(),
            }

        # “已经确认的基线”以规范状态「已生效」为准；新流程中该状态只能通过
        # 带候选报价核对的签发动作到达，并会附带 confirmed_basis。
        confirmed = baseline.get("status") == "已生效"
        sample_check = qs.verify_baseline_samples(baseline)
        basis = baseline.get("confirmed_basis") or baseline.get("basis") or {}
        identities = sample_check.get("adopted_identities", [])

        if not confirmed:
            reason = basis.get("explanation") if isinstance(basis, dict) else ""
            return {
                "usable": False,
                "code": "baseline_unconfirmed",
                "baseline_id": baseline.get("id"),
                "basis_no": basis.get("basis_no") if isinstance(basis, dict) else None,
                "adopted_identities": identities,
                "sample_check": sample_check,
                "explanation": (
                    f"基线 #{baseline.get('id')}（{baseline.get('商品标识', '')} / {baseline.get('归一规格', '')}）"
                    f"当前为「{baseline.get('status')}」，未经核对签发确认，不能领用、不能进入比价。"
                    + (f" 核对结论：{reason}" if reason else "")
                ),
            }

        if sample_check.get("has_basis") and not sample_check.get("samples_ok"):
            bad = "、".join(c["identity"] for c in sample_check.get("checks", []) if not c.get("ok"))
            return {
                "usable": False,
                "code": "basis_samples_invalid",
                "baseline_id": baseline.get("id"),
                "basis_no": sample_check.get("basis_no"),
                "adopted_identities": identities,
                "sample_check": sample_check,
                "explanation": (
                    f"已确认基线 #{baseline.get('id')} 的价格依据单 {sample_check.get('basis_no', '')} "
                    f"在页面样本库复核时发现样本 {bad} 已失效，本轮基线依据不可用，暂不能比价。"
                ),
            }

        zero_note = "其中基线为真实零价（0 元原始报价经核对有效）。" if baseline.get("is_true_zero") else ""
        return {
            "usable": True,
            "code": "ok",
            "baseline_id": baseline.get("id"),
            "basis_no": sample_check.get("basis_no"),
            "round": sample_check.get("round"),
            "adopted_identities": identities,
            "sample_check": sample_check,
            "baseline_price": baseline.get("基线价格"),
            "is_true_zero": bool(baseline.get("is_true_zero")),
            "explanation": (
                f"已核对并领用基线 #{baseline.get('id')}，价格依据单 {sample_check.get('basis_no', '')} "
                f"第 {sample_check.get('round', '')} 轮采用样本 {'、'.join(identities) or '—'}；"
                f"页面样本库复核样本资格全部有效，基线价格 {baseline.get('基线价格')}。{zero_note}"
            ),
        }

    def claim_baseline(self, entry_id: int, baseline_id: int | str | None = None) -> dict[str, Any]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}
        explicit_id: int | None = None
        if baseline_id not in (None, ""):
            try:
                explicit_id = int(str(baseline_id).replace("baseline-", ""))
            except (TypeError, ValueError):
                explicit_id = None
        check = self.baseline_check(entry_id, explicit_id)
        entry["baseline_check"] = check
        entry["结果说明"] = check["explanation"]
        if not check["usable"]:
            entry["claim_status"] = "不可领用"
            return {"ok": False, "message": "领用失败：" + check["explanation"], "check": check}
        entry["claimed_baseline_id"] = check["baseline_id"]
        entry["claim_status"] = "已领用"
        return {"ok": True, "message": "基线领用成功：" + check["explanation"], "check": check}

    # ---- 业务扩展：跨站点比价与价差计算 ----

    def run_compare(self, entry_id: int, *, is_retry: bool = False) -> dict[str, Any]:
        """执行比价：只能使用已确认基线，并从样本库复核依据后计算最低价站点与价差。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在或已归档"}

        check = self.baseline_check(entry_id)
        entry["baseline_check"] = check
        entry["结果说明"] = check["explanation"]

        if not check["usable"]:
            entry["status"] = "计算失败"
            entry["abnormal"] = True
            entry["pending"] = True
            entry["计算时间"] = qs.now_iso()
            return {"ok": False, "message": check["explanation"], "baseline_check": check}

        baseline = store.find("price_baseline", int(check["baseline_id"]))
        assert baseline is not None
        entry["claimed_baseline_id"] = baseline.get("id")
        entry["claim_status"] = "已领用"

        # 跨站点市场报价：同商品同规格的合格样本（站点不限，用于找最低价站点）。
        market_scope = {
            "product": str(baseline.get("商品标识", "") or ""),
            "spec": str(baseline.get("归一规格", "") or ""),
            "site": "",
        }
        quotes = [
            q for s in store.rows("sample_store")
            for q in [qs.evaluate_sample(s, market_scope)]
            if q["eligible"]
        ]
        explanation_parts = [check["explanation"]]
        if quotes:
            cheapest = min(quotes, key=lambda q: float(q["price"]))
            entry["最低价站点"] = cheapest.get("site") or entry.get("最低价站点", "") or cheapest.get("identity")
            lowest_price = float(cheapest["price"])
            try:
                base_price = float(baseline.get("基线价格"))
            except (TypeError, ValueError):
                base_price = 0.0
            if base_price > 0:
                ratio = (lowest_price - base_price) / base_price
                entry["价差比例"] = f"{ratio:.1%}"
                ratio_text = entry["价差比例"]
            elif lowest_price == 0:
                entry["价差比例"] = "0.0%"
                ratio_text = "0.0%（零价基准）"
            else:
                entry["价差比例"] = "不适用"
                ratio_text = "基线为真实零价，价差比例不适用"
            identity_note = f"最低报价来自样本 {cheapest['identity']}（{cheapest.get('site') or '站点未填'}，{cheapest['price_text']}）"
            result_text = (
                f"比价完成：{identity_note}，最低价站点记为「{entry['最低价站点']}」，"
                f"相对基线价格 {base_price:g} 的价差为 {ratio_text}。"
            )
        else:
            entry["价差比例"] = "暂无报价"
            result_text = "样本库中暂无同规格合格市场报价，无法计算最低价站点与价差；本轮基线依据样本身份：" + "、".join(
                check.get("adopted_identities", []) or ["—"]
            )
        entry["计算时间"] = qs.now_iso()
        entry["status"] = "已计算"
        entry["pending"] = False
        entry["abnormal"] = False
        full_explanation = " ".join(explanation_parts + [result_text])
        entry["结果说明"] = full_explanation
        check["explanation"] = full_explanation
        entry["baseline_check"] = check
        return {
            "ok": True,
            "message": full_explanation,
            "baseline_check": check,
            "baseline_price": baseline.get("基线价格"),
            "lowest_site": entry.get("最低价站点", ""),
        }

    def retry_failed(self, entry_id: int) -> dict[str, Any]:
        """重试失败批次，先把失败上下文写入隔离区。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None or entry.get("status") != "计算失败":
            return {"ok": False, "message": "批次不存在或非失败状态"}
        rows = store.rows("failure_quarantine")
        fid = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        rows.append({
            "id": fid,
            "样本指纹": f"compare-{entry_id}",
            "失败阶段": "计算",
            "失败原因": f"批次 {entry.get('比价批次', '')} 缺基线",
            "隔离时间": datetime.now(timezone.utc).isoformat(),
            "重试次数": "1",
            "status": "重试中",
            "pending": True,
            "abnormal": False,
        })
        entry["status"] = "排队中"
        entry["pending"] = True
        entry["abnormal"] = False
        return {"ok": True, "message": "失败上下文已隔离，批次重新排队", "quarantine_id": fid}

    def emit_change_history(self, entry_id: int, old_price: float, new_price: float) -> dict[str, Any]:
        """把价差结果写入变价历史流水。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "批次不存在"}
        if old_price <= 0:
            return {"ok": False, "message": "旧价格无效"}
        ratio = (new_price - old_price) / old_price
        rows = store.rows("change_history")
        hid = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        rows.append({
            "id": hid,
            "商品标识": entry.get("商品标识", ""),
            "旧价格": f"{old_price:.2f}",
            "新价格": f"{new_price:.2f}",
            "变化幅度": f"{ratio:.2%}",
            "发现时间": datetime.now(timezone.utc).isoformat(),
            "status": "待核实",
            "pending": True,
            "abnormal": ratio < 0,
        })
        return {"ok": True, "message": "变价记录已写入", "history_id": hid, "ratio": f"{ratio:.2%}"}

    def notify_alert(self, entry_id: int) -> dict[str, Any]:
        """检查生效告警规则并触发变价通知。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None or entry.get("status") != "已计算":
            return {"ok": False, "message": "批次不存在或未完成计算"}
        goods_id = entry.get("商品标识", "")
        rules = [
            r for r in store.rows("price_alert")
            if r.get("status") == "已生效" and r.get("监控商品") == goods_id
        ]
        if not rules:
            return {"ok": True, "message": "无生效告警规则", "triggered": 0}
        return {
            "ok": True,
            "message": "已触发变价告警",
            "triggered": len(rules),
            "channels": [r.get("通知渠道", "") for r in rules],
        }

    def push_to_export(self, entry_id: int) -> dict[str, Any]:
        """把已计算批次推送到比价导出通道。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None or entry.get("status") != "已计算":
            return {"ok": False, "message": "批次不存在或未完成计算"}
        rows = store.rows("price_export")
        eid = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        rows.append({
            "id": eid,
            "任务名称": f"导出批次 {entry.get('比价批次', '')}",
            "商品范围": entry.get("商品标识", ""),
            "导出格式": "CSV",
            "时间范围": str(entry.get("计算时间", ""))[:10],
            "生成状态": "排队中",
            "status": "排队中",
            "pending": True,
            "abnormal": False,
        })
        return {"ok": True, "message": "导出任务已创建", "export_id": eid}

    def batch_status(self, batch: str) -> dict[str, Any]:
        """汇总同批次所有比价记录的状态。"""
        rows = [r for r in store.rows(self.MODULE) if r.get("比价批次") == batch]
        if not rows:
            return {"ok": False, "message": f"批次 {batch} 不存在"}
        computed = sum(1 for r in rows if r.get("status") == "已计算")
        return {
            "ok": True,
            "message": "批次状态汇总完成",
            "total": len(rows),
            "computed": computed,
            "pending": len(rows) - computed,
        }
