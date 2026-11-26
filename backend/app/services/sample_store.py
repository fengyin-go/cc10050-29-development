"""页面样本库领域服务：保存原始页面样本用于解析回归与回放，负责样本指纹去重与过期治理。

数据链路位置：样本留存层，接收爬取任务产出的原始页面，向页面解析模板
提供待解析样本，向失败隔离区提供重试回放素材。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.services import quote_support as qs
from app.store import store


class SampleStoreService(BaseModuleService):
    MODULE = "sample_store"
    ENTITY = "页面样本"
    OPERATION_TERM = "抓取"
    LIST_FIELDS = ["样本批次", "站点名称", "原始HTML摘要", "抓取时间", "样本指纹"]
    REQUIRED_FIELDS = ["样本批次", "站点名称", "原始HTML摘要"]
    STATUS_ORDER = ["已保存", "已解析", "已过期"]
    ACTION_RULES = {"标记解析": "已解析", "标记过期": "已过期"}
    NEGATIVE_ACTIONS = []

    QUALIFY_ACTIONS = {"复核资格", "资格复核", "核对资格"}

    # ---- 列表/详情附带资格与基线消耗关联 ----

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        items, total = super().list_entries(**kwargs)
        for sample in items:
            self._attach(sample)
        return items, total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        sample = super().get_entry(entry_id)
        if sample is not None:
            self._attach(sample)
        return sample

    def _attach(self, sample: dict[str, Any]) -> None:
        evaluation = qs.evaluate_sample(sample, qs.scope_of({}))
        sample["identity"] = qs.identity_of(sample)
        sample["qualification_code"] = evaluation["code"]
        sample["qualified"] = evaluation["eligible"]
        sample["is_true_zero"] = evaluation["is_true_zero"]
        sample["资格结论"] = evaluation["reason"]
        consumed = sample.get("consumed_by") or []
        sample["baseline_links"] = consumed
        if consumed:
            sample["基线消耗关联"] = "；".join(
                f"基线#{link.get('baseline_id')} {link.get('basis_no')} 第{link.get('round')}轮"
                for link in consumed
            )
        else:
            sample["基线消耗关联"] = ""

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        sample, missing = super().create_entry(values)
        if sample is None:
            return None, missing
        # 结构化录入即给出可复核资格；显式给了解析状态时与通用状态保持一致。
        if str(sample.get("解析状态", "")).strip() in ("解析成功", "成功", "parsed"):
            sample["status"] = "已解析"
            sample["pending"] = False
        self._attach(sample)
        baseline_id = values.get("baseline_id") or values.get("基线ID")
        if baseline_id not in (None, ""):
            try:
                baseline = store.find("price_baseline", int(baseline_id))
            except (TypeError, ValueError):
                baseline = None
            if baseline is not None:
                scoped = qs.evaluate_sample(sample, qs.scope_of(baseline))
                sample["baseline_qualification"] = scoped
        return sample, []

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", {"ok": False}

        if action in self.QUALIFY_ACTIONS:
            self._attach(entry)
            return entry, f"样本 {qs.identity_of(entry)} 资格复核：{entry['资格结论']}", {
                "ok": True, "qualification_code": entry.get("qualification_code"),
                "qualified": entry.get("qualified"),
            }

        if action == "标记解析":
            result = self.mark_parsed(entry_id)
            self._attach(entry)
            return entry, result["message"], {"ok": result["ok"]}

        moved, message = super().run_action(entry_id, action, payload)
        if moved is not None:
            self._attach(moved)
        return moved, message, {}

    # ---- 业务扩展：样本留存与指纹去重 ----

    def mark_parsed(self, entry_id: int) -> dict[str, Any]:
        """标记样本已解析并联动解析量指标。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}
        if entry.get("status") != "已保存":
            return {"ok": False, "message": "仅已保存样本可标记解析"}
        entry["status"] = "已解析"
        entry["pending"] = False
        if qs.is_blank(entry.get("解析状态")):
            entry["解析状态"] = "解析成功"
        site = entry.get("站点名称", "")
        row = next((m for m in store.rows("collect_metrics") if m.get("站点名称") == site), None)
        if row is not None:
            row["解析量"] = str(int(row.get("解析量", "0") or 0) + 1)
            row["统计时间"] = datetime.now(timezone.utc).isoformat()
        return {"ok": True, "message": "样本已标记解析", "site": site}

    def mark_expired(self, entry_id: int) -> dict[str, Any]:
        """把样本标记过期，释放回归占位。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "样本不存在"}
        entry["status"] = "已过期"
        entry["pending"] = False
        return {"ok": True, "message": "样本已过期"}

    def dedup_by_fingerprint(self, entry_id: int) -> dict[str, Any]:
        """按样本指纹去重，重复样本直接过期。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "样本不存在"}
        fp = entry.get("样本指纹", "")
        duplicates = [
            s for s in store.rows(self.MODULE)
            if s.get("id") != entry.get("id") and s.get("样本指纹") == fp
        ]
        for dup in duplicates:
            dup["status"] = "已过期"
            dup["pending"] = False
        return {
            "ok": True,
            "message": "指纹去重完成",
            "duplicates_expired": len(duplicates),
            "fingerprint": fp,
        }

    def replay_to_parser(self, entry_id: int) -> dict[str, Any]:
        """把已解析样本重新回放到解析模板做回归验证。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "样本不存在"}
        site = entry.get("站点名称", "")
        template = next(
            (t for t in store.rows("page_parser")
             if t.get("适用站点") == site and t.get("status") == "已启用"), None
        )
        if template is None:
            return {"ok": False, "message": f"站点 {site} 没有启用中的解析模板"}
        entry["status"] = "已保存"
        entry["pending"] = True
        return {
            "ok": True,
            "message": "样本已回放解析",
            "template": template.get("模板名称", ""),
        }

    def quarantine_oldest(self, batch: str, max_keep: int = 50) -> dict[str, Any]:
        """批次超过容量时把最旧样本送入失败隔离区归档。"""
        rows = [r for r in store.rows(self.MODULE) if r.get("样本批次") == batch]
        if len(rows) <= max_keep:
            return {"ok": True, "message": "批次容量未超限", "count": len(rows)}
        overflow = sorted(rows, key=lambda r: str(r.get("抓取时间", "")))[:len(rows) - max_keep]
        qrows = store.rows("failure_quarantine")
        base_id = max((int(r.get("id", 0)) for r in qrows), default=0)
        for idx, sample in enumerate(overflow, start=1):
            qrows.append({
                "id": base_id + idx,
                "样本指纹": sample.get("样本指纹", ""),
                "失败阶段": "留存溢出",
                "失败原因": f"批次 {batch} 超出容量",
                "隔离时间": datetime.now(timezone.utc).isoformat(),
                "重试次数": "0",
                "status": "已丢弃",
                "pending": False,
                "abnormal": False,
            })
        return {"ok": True, "message": "溢出样本已隔离", "quarantined": len(overflow)}

    def site_sample_stats(self, site: str) -> dict[str, Any]:
        """统计站点样本量并更新采集量指标产出量。"""
        rows = [r for r in store.rows(self.MODULE) if r.get("站点名称") == site]
        parsed = sum(1 for r in rows if r.get("status") == "已解析")
        metrics = next((m for m in store.rows("collect_metrics") if m.get("站点名称") == site), None)
        if metrics is not None:
            metrics["产出量"] = str(parsed)
        return {
            "ok": True,
            "message": "站点样本统计完成",
            "total": len(rows),
            "parsed": parsed,
        }
