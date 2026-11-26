"""价格基线库领域服务：按同商品/同规格/同站点范围的候选报价核对并签发基线。

数据链路位置：基准计算层。运营在签发前通过候选报价核对分辨“真实零价”与
“暂无可用报价”；每轮核对生成价格依据单，记录采用样本身份；只有签发确认后的
已生效基线才能被比价计算器领用。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.services import quote_support as qs
from app.services.sample_store import SampleStoreService
from app.store import store

_sample_service = SampleStoreService()


class PriceBaselineService(BaseModuleService):
    MODULE = "price_baseline"
    ENTITY = "价格基线"
    OPERATION_TERM = "计算"
    LIST_FIELDS = ["商品标识", "归一规格", "基线价格", "采样窗口", "更新时间"]
    # “无合格报价申请”在签发前可以没有价格，因此价格不作为登记必填；
    # 商品与规格是圈定候选报价范围的最小条件。
    REQUIRED_FIELDS = ["商品标识", "归一规格"]
    STATUS_ORDER = ["计算中", "已生效", "待重算"]
    ACTION_RULES = {"生效基线": "已生效", "重算基线": "待重算"}
    NEGATIVE_ACTIONS = []

    # 动作别名：兼容题面里的“核对/签发”措辞
    REVIEW_ACTIONS = {"核对候选报价", "核对报价", "核对", "候选报价", "价格依据单", "查看依据", "查看依据单"}
    ISSUE_ACTIONS = {
        "生效基线", "签发基线", "签发并生效", "核对并签发", "核对并生效",
        "确认基线", "签发确认", "确认零价并签发",
    }
    RECOMPUTE_ACTIONS = {"重算基线", "继续重算", "重新计算", "重新核算", "重算"}

    # ---- 查询：附带最新核对结论，列表行直接能渲染提示 ----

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
        basis = entry.get("confirmed_basis") or entry.get("basis")
        last_round = (entry.get("rounds") or [])[-1] if entry.get("rounds") else None
        entry["confirmed"] = bool(entry.get("status") == "已生效" and entry.get("confirmed_basis"))
        entry["zero_price"] = bool(
            entry.get("is_true_zero")
            or (isinstance(basis, dict) and basis.get("is_true_zero") and basis.get("confirmed"))
        )
        entry["last_round"] = last_round
        if isinstance(basis, dict):
            entry["hint"] = basis.get("explanation", "")
            entry["adopted_identities"] = basis.get("adopted_identities", [])
        elif last_round:
            entry["hint"] = last_round.get("message", "")
            entry["adopted_identities"] = last_round.get("adopted_identities", [])
        else:
            entry["hint"] = "尚未核对候选报价"

    # ---- 动作分派（通用 /actions 入口） ----

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", {"ok": False}

        if action in self.REVIEW_ACTIONS:
            result = self.review(entry_id)
            return entry, result["message"], {"ok": result["ok"], "review": result.get("review"),
                                              "basis": entry.get("basis"), "rounds": entry.get("rounds", [])}

        if action in self.RECOMPUTE_ACTIONS:
            result = self.recompute_baseline(entry_id)
            basis = result.get("basis") or {}
            extra = {
                "ok": result["ok"],
                "review": result.get("review"),
                "basis": entry.get("basis"),
                "round": result.get("round"),
                "adopted_sample_ids": result.get("adopted_identities", []),
                "samples_used": len(result.get("adopted_identities", []) or []),
                "new_price": basis.get("baseline_price"),
                "zero_price": bool(basis.get("is_true_zero")),
                "available": basis.get("result_code") in ("zero", "priced"),
            }
            return entry, result["message"], extra

        if action in self.ISSUE_ACTIONS:
            result = self.issue_baseline(entry_id)
            basis = entry.get("confirmed_basis") or entry.get("basis") or {}
            extra = {
                "ok": result["ok"],
                "basis": basis,
                "adopted_sample_ids": result.get("adopted_identities", []),
                "zero_price": bool(basis.get("is_true_zero")),
                "baseline_price": basis.get("baseline_price"),
            }
            return entry, result["message"], extra

        # 其余动作走通用状态流转
        moved, message = super().run_action(entry_id, action, payload)
        return moved, message, {}

    # ---- 核心业务 ----

    def review(self, entry_id: int) -> dict[str, Any]:
        """只核对、不新增轮次：返回同规格候选报价与资格结论。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "基线不存在"}
        review = qs.review_baseline(entry)
        entry["review_snapshot"] = review
        message = qs.explain_round(review)
        return {"ok": True, "message": message, "review": review}

    def recompute_baseline(self, entry_id: int) -> dict[str, Any]:
        """执行一轮重算：核对候选报价、生成价格依据单草稿并回写样本消耗关联。

        无论是否找到合格报价，状态都落到“待重算”（尚未签发确认），
        这样未确认基线不可能被比价领用。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "基线不存在"}

        basis = qs.build_basis(entry, trigger="重算基线")
        qs.append_round(entry, basis)
        entry["basis"] = basis
        entry["last_result_code"] = basis["result_code"]
        entry["status"] = "待重算"
        entry["pending"] = True
        entry["confirmed"] = False
        entry["更新时间"] = qs.now_iso()

        if basis["result_code"] in ("zero", "priced"):
            # 草稿价仅用于核对展示，签发前不构成可用基线；confirmed 标记保证比价不可领用。
            entry["基线价格"] = 0 if basis["is_true_zero"] else basis["baseline_price"]
            entry["is_true_zero"] = basis["is_true_zero"]
            qs.stamp_sample_consumption(basis)
            return {
                "ok": True,
                "message": basis["explanation"] + " 请在核对面板签发确认后，基线才会生效并可被比价领用。",
                "basis": basis,
                "round": basis["round"],
                "adopted_identities": basis["adopted_identities"],
                "review": entry.get("review_snapshot"),
            }

        if basis["result_code"] == "empty":
            return {
                "ok": False,
                "message": basis["explanation"] + " 可补录同规格报价样本后继续本次重算；空态不能确认成 0 元。",
                "basis": basis,
                "round": basis["round"],
                "adopted_identities": [],
            }
        return {
            "ok": False,
            "message": basis["explanation"] + " 请补录或修正样本后重算，不能签发该基线。",
            "basis": basis,
            "round": basis["round"],
            "adopted_identities": [],
        }

    def issue_baseline(self, entry_id: int, remark: str | None = None) -> dict[str, Any]:
        """签发并生效基线：必须存在当前仍合格的候选报价（含真实零价）。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}

        # 签发前用样本库最新状态重新核对一次，避免依据过期。
        fresh = qs.build_basis(entry, trigger="签发核对")
        if fresh["result_code"] not in ("zero", "priced"):
            entry["status"] = "待重算"
            entry["pending"] = True
            entry["confirmed"] = False
            return {
                "ok": False,
                "message": "签发被拦截：" + fresh["explanation"] + " 未获确认的基线不能进入比价。",
            }

        # 若最近一轮依据的采用集合与最新核对一致，沿用原依据单号；否则形成新依据单。
        existing = entry.get("basis") if isinstance(entry.get("basis"), dict) else None
        if (
            existing
            and existing.get("result_code") in ("zero", "priced")
            and existing.get("adopted_identities") == fresh.get("adopted_identities")
        ):
            basis = existing
        else:
            qs.append_round(entry, fresh)
            basis = fresh

        basis["confirmed"] = True
        basis["confirmed_at"] = qs.now_iso()
        if remark:
            basis["issue_remark"] = remark
        entry["basis"] = basis
        entry["confirmed_basis"] = basis
        entry["基线价格"] = 0 if basis["is_true_zero"] else basis["baseline_price"]
        entry["is_true_zero"] = basis["is_true_zero"]
        entry["zero_price"] = basis["is_true_zero"]
        entry["status"] = "已生效"
        entry["pending"] = False
        entry["confirmed"] = True
        entry["更新时间"] = qs.now_iso()
        qs.stamp_sample_consumption(basis)

        if basis["is_true_zero"]:
            message = (
                f"基线已签发生效：价格依据单 {basis['basis_no']} 采用样本 "
                f"{'、'.join(basis['adopted_identities'])} 的真实零价，基线价格确认为 0；"
                "比价计算器现在可以领用此已确认基线。"
            )
        else:
            message = (
                f"基线已签发生效：价格依据单 {basis['basis_no']} 采用样本 "
                f"{'、'.join(basis['adopted_identities'])}，基线价格 {basis['baseline_price_text']}；"
                "比价计算器现在可以领用此已确认基线。"
            )
        return {"ok": True, "message": message, "basis": basis,
                "adopted_identities": basis["adopted_identities"]}

    def backfill_sample(self, entry_id: int, values: dict[str, Any]) -> dict[str, Any]:
        """从基线重算入口补录样本：落库后立即返回可复核的样本资格。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "基线不存在"}
        scope = qs.scope_of(entry)
        payload = dict(values or {})
        # 补录样本自动带上基线的商品/规格/站点范围，保证“回到同一轮核对”。
        for key, value in (
            ("商品标识", scope.get("product")),
            ("归一规格", scope.get("spec")),
            ("站点范围", scope.get("site")),
            ("站点名称", scope.get("site")),
        ):
            if qs.is_blank(payload.get(key)) and value:
                payload[key] = value
        if qs.is_blank(payload.get("样本批次")):
            payload["样本批次"] = f"补录-基线{entry_id}"
        if qs.is_blank(payload.get("原始HTML摘要")):
            payload["原始HTML摘要"] = payload.get("报价") or payload.get("报价价格") or ""
        if qs.is_blank(payload.get("抓取时间")):
            payload["抓取时间"] = qs.now_iso()

        sample, missing = _sample_service.create_entry(payload)
        if sample is None:
            return {"ok": False, "message": f"补录样本缺少必填字段：{'、'.join(missing)}"}
        evaluation = qs.evaluate_sample(sample, scope)
        sample["qualification"] = {k: v for k, v in evaluation.items() if k != "sample_id"}
        sample["资格结论"] = evaluation["reason"]
        if evaluation["eligible"]:
            message = f"补录样本 {evaluation['identity']} 已保存，资格复核通过：{evaluation['reason']}；可返回重算入口继续本轮核对。"
        else:
            message = f"补录样本 {evaluation['identity']} 已保存，但资格复核未通过：{evaluation['reason']}"
        return {"ok": True, "message": message, "sample": sample, "qualification": evaluation}

    # ---- 保留原有扩展方法（直接服务调用兼容） ----

    def activate_baseline(self, entry_id: int) -> dict[str, Any]:
        """生效基线：升级为带候选核对的签发流程。"""
        return self.issue_baseline(entry_id)

    def publish_to_compare(self, entry_id: int) -> dict[str, Any]:
        """把已确认基线发布给比价计算器排队计算。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None or entry.get("status") != "已生效":
            return {"ok": False, "message": "基线不存在或未核对签发，不能发布比价"}
        rows = store.rows("price_compare")
        cid = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        rows.append({
            "id": cid,
            "比价批次": f"baseline-{entry_id}-{datetime.now(timezone.utc).timestamp():.0f}",
            "商品标识": entry.get("商品标识", ""),
            "归一规格": entry.get("归一规格", ""),
            "站点范围": entry.get("站点范围", ""),
            "最低价站点": "",
            "价差比例": "待计算",
            "计算时间": datetime.now(timezone.utc).isoformat(),
            "claimed_baseline_id": entry_id,
            "status": "排队中",
            "pending": True,
            "abnormal": False,
        })
        return {"ok": True, "message": "基线已发布比价", "compare_id": cid}

    def apply_currency(self, entry_id: int, rate: float) -> dict[str, Any]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "基线不存在"}
        if rate <= 0:
            return {"ok": False, "message": "汇率必须为正数"}
        try:
            price = float(entry.get("基线价格", "0") or 0)
        except ValueError:
            return {"ok": False, "message": "基线价格无效"}
        converted = round(price * rate, 2)
        entry["基线价格"] = f"{converted:.2f}"
        entry["更新时间"] = datetime.now(timezone.utc).isoformat()
        return {"ok": True, "message": "基线已按汇率换算", "new_price": entry.get("基线价格")}

    def detect_stale(self, entry_id: int) -> dict[str, Any]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "基线不存在"}
        updated = str(entry.get("更新时间", "") or "")
        stale = not updated or updated[:10] < datetime.now(timezone.utc).date().isoformat()
        if stale and entry.get("status") == "已生效":
            entry["status"] = "待重算"
            entry["pending"] = True
        return {"ok": True, "message": "基线新鲜度检测完成", "stale": stale}

    def register_goods_link(self, entry_id: int) -> dict[str, Any]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "基线不存在"}
        goods_id = entry.get("商品标识", "")
        exists = any(g.get("商品标识") == goods_id for g in store.rows("goods_registry"))
        if exists:
            return {"ok": True, "message": "商品档案已存在", "goods_id": goods_id}
        rows = store.rows("goods_registry")
        gid = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        rows.append({
            "id": gid,
            "商品标识": goods_id,
            "商品名称": f"基线商品 {goods_id}",
            "品牌": "未登记",
            "类目": "未分类",
            "登记来源": "price_baseline",
            "status": "待合并",
            "pending": True,
            "abnormal": False,
        })
        return {"ok": True, "message": "商品档案已登记", "registry_id": gid}
