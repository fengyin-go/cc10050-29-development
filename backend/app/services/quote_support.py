"""候选报价资格核对与价格依据单的共享领域逻辑。

三条业务红线在这里统一保证：

1. 真实零价必须来自“原始条目存在且可解析、数值确实为 0”的样本，原始报价原文保留；
   字段空白、解析失败、完全没有样本都不能被当成 0 参与计算。
2. 候选报价严格限定同商品、同归一规格、同站点范围；其他规格（例如赠品 0 元）
   只能作为“范围不符”的排除项展示，绝不进入基线。
3. 每一轮核对都生成可追溯的价格依据单，记录采用/排除的样本身份，
   并在样本上回写被哪条基线的哪一轮消耗，供比价计算器与下游查阅。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.store import store

# ---- 字段别名：兼容标准字段、口语字段与可能的英文键 ----

PRODUCT_KEYS = ["商品标识", "商品ID", "商品编号", "商品", "goods_id", "product_id", "sku_product"]
SPEC_KEYS = ["归一规格", "规格", "规格标识", "spec", "normalized_spec"]
SITE_KEYS = ["站点范围", "站点名称", "站点", "site", "site_name", "site_scope"]
IDENTITY_KEYS = ["样本编号", "样本指纹", "样本批次", "sample_no", "sample_code", "code", "fingerprint"]
PRICE_KEYS = [
    "报价价格", "候选报价", "报价金额", "报价", "价格", "单价",
    "quote_price", "price", "amount",
]
RAW_PRICE_KEYS = ["原始报价", "报价原文", "价格原文", "raw_price", "price_text"]
PARSE_STATUS_KEYS = ["解析状态", "解析结果", "parse_status", "解析"]
FAIL_REASON_KEYS = ["失败原因", "解析失败原因", "error", "error_reason"]
CONTENT_SCAN_KEYS = [
    "解析状态", "解析结果", "失败原因", "原始HTML摘要", "样本批次",
    "样本指纹", "样本编号", "备注", "解析说明",
]

PARSE_FAIL_TOKENS = ["解析失败", "解析错误", "解析异常", "价格解析失败", "parse_failed", "parse failed", "parseerror"]
PARSE_STATUS_FAIL_TOKENS = ["失败", "错误", "异常", "failed", "error"]

# 从 HTML 摘要里抢救价格时，必须带货币/单位/价格标签语境，避免把日期、编号误当价格。
_HTML_PRICE_PATTERNS = [
    re.compile(r"(?:¥|￥|\$)\s*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)"),
    re.compile(r"([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)\s*(?:元|块|圆)"),
    re.compile(r"(?:价格|报价|售价|单价|price)[^0-9\-]{0,10}([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)", re.IGNORECASE),
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def first_value(row: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        if key in row and not is_blank(row.get(key)):
            return row.get(key)
    return None


def norm_token(value: Any) -> str:
    """归一化用于比较：去全部空白并大小写折叠。归一规格本身已是标准口径。"""
    return re.sub(r"\s+", "", str(value if value is not None else "")).casefold()


def identity_of(sample: dict[str, Any]) -> str:
    """样本身份：优先样本编号，其次指纹/批次，最后用行 id 兜底。"""
    value = first_value(sample, IDENTITY_KEYS)
    if not is_blank(value):
        return str(value).strip()
    sid = sample.get("id")
    return f"样本#{sid}" if sid is not None else "未命名样本"


def scope_of(row: dict[str, Any]) -> dict[str, str]:
    return {
        "product": str(first_value(row, PRODUCT_KEYS) or "").strip(),
        "spec": str(first_value(row, SPEC_KEYS) or "").strip(),
        "site": str(first_value(row, SITE_KEYS) or "").strip(),
    }


def sample_triplet(sample: dict[str, Any]) -> dict[str, str]:
    return scope_of(sample)


def parse_price(raw: Any) -> tuple[Decimal | None, str | None]:
    """解析报价原文。

    返回 (数值, 错误码)。错误码：blank（字段空白）/ unparseable（解析失败）。
    数值 0 会被原样保留并返回 Decimal('0')，与“没有值”严格区分。
    """
    if raw is None:
        return None, "blank"
    if isinstance(raw, bool):
        return None, "unparseable"
    if isinstance(raw, (int, Decimal)):
        return Decimal(str(raw)), None
    if isinstance(raw, float):
        return Decimal(str(raw)), None
    text = str(raw).strip()
    if not text:
        return None, "blank"
    match = re.search(r"-?[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?|-?[0-9]+(?:\.[0-9]+)?", text.replace("，", ","))
    if not match:
        return None, "unparseable"
    token = match.group(0).replace(",", "")
    try:
        return Decimal(token), None
    except InvalidOperation:
        return None, "unparseable"


def extract_quote(sample: dict[str, Any]) -> dict[str, Any]:
    """找到样本的报价字段并给出原始条目与解析结论，原始值不被覆盖。

    多个别名字段同时存在时：空白别名会跳过继续找；只要任一别名给出可解析
    数值即采用；所有报价别名都空白才判定 blank。
    """
    blank_seen = False
    for key in PRICE_KEYS:
        if key in sample:
            raw = sample.get(key)
            if is_blank(raw):
                blank_seen = True
                continue
            value, error = parse_price(raw)
            if value is not None:
                return {
                    "source": key,
                    "raw_price": "" if raw is None else str(raw),
                    "price": value,
                    "error": None,
                    "contextual": False,
                }
            return {
                "source": key,
                "raw_price": str(raw),
                "price": None,
                "error": "unparseable",
                "contextual": False,
            }
    for key in RAW_PRICE_KEYS:
        if key in sample and not is_blank(sample.get(key)):
            raw = sample.get(key)
            value, error = parse_price(raw)
            if value is not None:
                return {
                    "source": key,
                    "raw_price": str(raw),
                    "price": value,
                    "error": None,
                    "contextual": False,
                }
    # 动态别名兜底：任何“键名像价格”的标量字段（例如自定义的「本站报价(元)」）。
    generated_deny = {
        "资格结论", "hint", "explanation", "结果说明", "message",
        "baseline_check", "qualification", "baseline_qualification",
    }
    for key, raw in sample.items():
        if key in generated_deny or key in PRICE_KEYS or key in RAW_PRICE_KEYS:
            continue
        if key.startswith("_") or isinstance(raw, (dict, list, bool)):
            continue
        if any(token in str(key).casefold() for token in ("报价", "价格", "单价", "金额", "price", "amount")):
            if is_blank(raw):
                blank_seen = True
                continue
            value, _ = parse_price(raw)
            if value is not None:
                return {
                    "source": str(key),
                    "raw_price": str(raw),
                    "price": value,
                    "error": None,
                    "contextual": False,
                }
    if blank_seen:
        return {"source": "报价字段", "raw_price": "", "price": None, "error": "blank", "contextual": False}
    html = str(sample.get("原始HTML摘要", "") or "")
    for pattern in _HTML_PRICE_PATTERNS:
        match = pattern.search(html)
        if match:
            value, error = parse_price(match.group(1))
            if value is not None:
                return {
                    "source": "原始HTML摘要",
                    "raw_price": match.group(0).strip(),
                    "price": value,
                    "error": None,
                    "contextual": True,
                }
    return {"source": "", "raw_price": "", "price": None, "error": "no_quote", "contextual": False}


def parse_failure_of(sample: dict[str, Any]) -> str | None:
    """识别显式解析失败信号。"""
    status_value = first_value(sample, PARSE_STATUS_KEYS)
    if status_value is not None:
        text = str(status_value).casefold()
        if any(token.casefold() in text for token in PARSE_STATUS_FAIL_TOKENS):
            return f"解析状态为「{status_value}」"
    reason = first_value(sample, FAIL_REASON_KEYS)
    if reason is not None and any(t in str(reason) for t in ["解析", "parse", "价格字段"]):
        return f"失败原因：{reason}"
    for key in ("原始HTML摘要", "样本批次", "样本指纹", "样本编号", "备注"):
        text = str(sample.get(key, "") or "")
        folded = text.casefold()
        if any(token.casefold() in folded for token in PARSE_FAIL_TOKENS):
            return f"{key}记录了解析失败"
    return None


def _dimension_match(dim: str, target: str, sample_value: str, sample: dict[str, Any]) -> bool:
    target_norm = norm_token(target)
    if not target_norm:
        return True  # 基线未限定该维度时不约束
    if not is_blank(sample_value):
        sample_norm = norm_token(sample_value)
        if dim == "site":
            # 站点名称允许简称/全称互相包含，商品与规格是归一口径，要求严格相等。
            return sample_norm == target_norm or target_norm in sample_norm or sample_norm in target_norm
        return sample_norm == target_norm
    # 样本没有结构化维度字段时，退回旧约定：目标值出现在样本可检索文本中。
    blob = norm_token(" ".join(str(v) for k, v in sample.items() if not k.startswith("_")))
    return target_norm in blob


def scope_mismatches(sample: dict[str, Any], scope: dict[str, str]) -> list[str]:
    triplet = sample_triplet(sample)
    mismatches: list[str] = []
    labels = {"product": "商品标识", "spec": "归一规格", "site": "站点范围"}
    for dim in ("product", "spec", "site"):
        target = scope.get(dim, "")
        if is_blank(target):
            continue
        if not _dimension_match(dim, target, triplet.get(dim, ""), sample):
            mismatches.append(labels[dim])
    return mismatches


def evaluate_sample(sample: dict[str, Any], scope: dict[str, str]) -> dict[str, Any]:
    """给出单条样本相对当前基线范围的完整资格结论。"""
    identity = identity_of(sample)
    triplet = sample_triplet(sample)
    mismatches = scope_mismatches(sample, scope)
    in_scope = not mismatches

    quote = extract_quote(sample)
    price: Decimal | None = quote["price"]
    fail_reason = parse_failure_of(sample)
    expired = sample.get("status") == "已过期"

    code = "qualified"
    eligible = True
    reason = "报价有效，可作为候选"

    if not in_scope:
        code = "scope_mismatch"
        eligible = False
        reason = f"范围不符（{'、'.join(mismatches)}），不参与本基线计算"
    elif expired:
        code = "expired"
        eligible = False
        reason = "样本已过期，不能作为本轮依据"
    elif fail_reason:
        code = "parse_failed"
        eligible = False
        reason = f"{fail_reason}，报价不可用，不能按 0 处理"
    elif quote["error"] == "blank":
        code = "blank_price"
        eligible = False
        reason = f"报价字段「{quote['source']}」为空白，属于无报价而非 0 元，不能用 0 参与计算"
    elif quote["error"] == "unparseable":
        code = "unparseable_price"
        eligible = False
        reason = f"报价原文「{quote['raw_price']}」解析失败，不能用 0 参与计算"
    elif quote["error"] == "no_quote" or price is None:
        code = "no_quote"
        eligible = False
        reason = "样本中没有可辨认的报价字段，不能视为 0 元"
    elif price == 0:
        code = "true_zero"
        reason = f"原始报价条目「{quote['raw_price']}」存在且解析成功，数值确实为 0，属于真实零价格"
    else:
        reason = f"报价 {format(price, 'f')} 有效"

    return {
        "sample_id": sample.get("id"),
        "identity": identity,
        "product": triplet["product"],
        "spec": triplet["spec"],
        "site": triplet["site"] or str(sample.get("站点名称", "") or ""),
        "status": sample.get("status", ""),
        "price_source": quote["source"],
        "raw_price": quote["raw_price"],
        "price": None if price is None else float(price),
        "price_text": None if price is None else format(price, "f"),
        "contextual_price": quote.get("contextual", False),
        "in_scope": in_scope,
        "scope_mismatches": mismatches,
        "eligible": eligible and in_scope,
        "is_true_zero": code == "true_zero",
        "code": code,
        "reason": reason,
        "batch": sample.get("样本批次", ""),
        "fingerprint": sample.get("样本指纹", ""),
        "parsed_status": first_value(sample, PARSE_STATUS_KEYS) or "",
    }


def review_baseline(entry: dict[str, Any]) -> dict[str, Any]:
    """核对一条基线：评估样本库里全部样本，分出范围内候选与同商品范围排除项。"""
    scope = scope_of(entry)
    evaluations = [evaluate_sample(s, scope) for s in store.rows("sample_store")]
    in_scope = [q for q in evaluations if q["in_scope"]]
    scope_norm_product = norm_token(scope.get("product", ""))
    near_miss: list[dict[str, Any]] = []
    unrelated = 0
    for q in evaluations:
        if q["in_scope"]:
            continue
        same_product = False
        if scope_norm_product:
            if norm_token(q.get("product")) == scope_norm_product:
                same_product = True
            else:
                sample = store.find("sample_store", int(q["sample_id"])) if q.get("sample_id") is not None else None
                if sample is not None:
                    blob = norm_token(" ".join(str(v) for k, v in sample.items() if not k.startswith("_")))
                    same_product = scope_norm_product in blob
        if same_product:
            near_miss.append(q)
        else:
            unrelated += 1

    eligible = [q for q in in_scope if q["eligible"]]
    if not in_scope:
        result_code = "empty"
    elif not eligible:
        result_code = "unavailable"
    elif all(q["is_true_zero"] for q in eligible):
        result_code = "zero"
    else:
        result_code = "priced"

    if eligible:
        total = sum(Decimal(str(q["price"])) for q in eligible)
        average = (total / Decimal(len(eligible))).quantize(Decimal("0.01"))
        if result_code == "zero" or average == 0:
            price_value: Decimal | None = Decimal(0)
        else:
            price_value = average
    else:
        price_value = None

    return {
        "baseline_id": entry.get("id"),
        "scope": scope,
        "result_code": result_code,
        "candidates": in_scope,
        "eligible_quotes": eligible,
        "scope_excluded": near_miss,
        "unrelated_count": unrelated,
        "candidate_count": len(in_scope),
        "eligible_count": len(eligible),
        "price": None if price_value is None else float(price_value),
        # 真实零价统一展示为精确的 0，而不是 0.00，方便辨认与断言。
        "price_text": (None if price_value is None else ("0" if price_value == 0 else format(price_value, "f"))),
        "is_true_zero": result_code == "zero",
        "reviewed_at": now_iso(),
    }


def explain_round(review: dict[str, Any]) -> str:
    """生成运营可读的核对结论，必须点出样本身份与 0 的性质。"""
    code = review["result_code"]
    candidates = review["candidates"]
    eligible = review["eligible_quotes"]
    excluded_scope = review["scope_excluded"]

    if code == "empty":
        extra = ""
        if excluded_scope:
            ids = "、".join(q["identity"] for q in excluded_scope)
            extra = f"；另有同商品但规格/站点范围不符的样本（{ids}），已按范围排除"
        return (
            "重算当时没有可比样本：样本库中不存在同商品、同归一规格、同站点范围的报价，"
            "本轮无报价可采用；“没有样本”不能按 0 计算，基线暂无数值" + extra + "。"
        )

    considered = "、".join(q["identity"] for q in candidates)
    invalid = [q for q in candidates if not q["eligible"]]
    invalid_text = "；".join(f"样本 {q['identity']}：{q['reason']}" for q in invalid)

    if code == "unavailable":
        text = (
            f"暂无可用报价：范围内样本 {considered} 均不具备合格报价资格，"
            "没有合格报价可签发，不能把空白、解析失败或缺失价格按 0 处理。"
        )
        if invalid_text:
            text += "排除明细——" + invalid_text + "。"
        return text

    adopted_ids = "、".join(q["identity"] for q in eligible)
    if code == "zero":
        text = (
            f"核对到 {len(eligible)} 条合格报价并全部采用：样本 {adopted_ids} 的原始条目存在、"
            f"解析成功且价格确实为 0，属于“真实零价格”，即运营要辨认的“真零价”，"
            "基线价格确认为 0（不是无报价）。"
        )
    else:
        text = (
            f"核对到 {len(eligible)} 条合格报价并采用：样本 {adopted_ids}，"
            f"按同规格候选报价均值给出基线价格 {review['price_text']}。"
        )
    if invalid_text:
        text += "未采用报价——" + invalid_text + "。"
    if excluded_scope:
        scope_ids = "、".join(f"{q['identity']}（{'、'.join(q['scope_mismatches'])}不符）" for q in excluded_scope)
        text += f"范围排除——{scope_ids}，其他规格的 0 元不能影响当前行。"
    return text


def build_basis(entry: dict[str, Any], *, trigger: str) -> dict[str, Any]:
    """基于最新核对结果构造一轮价格依据单（草稿，签发后才确认）。"""
    review = review_baseline(entry)
    round_no = len(entry.get("rounds") or []) + 1
    basis_no = f"YJ-{entry.get('id')}-R{round_no:02d}"
    message = explain_round(review)
    adopted = [
        {
            "sample_id": q["sample_id"],
            "identity": q["identity"],
            "raw_price": q["raw_price"],
            "price_text": q["price_text"],
            "is_true_zero": q["is_true_zero"],
            "site": q["site"],
            "batch": q["batch"],
        }
        for q in review["eligible_quotes"]
    ]
    excluded = [
        {
            "sample_id": q["sample_id"],
            "identity": q["identity"],
            "code": q["code"],
            "reason": q["reason"],
            "raw_price": q["raw_price"],
            "scope_mismatches": q["scope_mismatches"],
        }
        for q in [*review["candidates"], *review["scope_excluded"]]
        if not q["eligible"]
    ]
    considered_ids = [q["identity"] for q in review["candidates"]]
    basis = {
        "basis_no": basis_no,
        "baseline_id": entry.get("id"),
        "round": round_no,
        "trigger": trigger,
        "created_at": now_iso(),
        "confirmed": False,
        "confirmed_at": None,
        "scope": review["scope"],
        "result_code": review["result_code"],
        "price_type": {"zero": "true_zero", "priced": "priced"}.get(review["result_code"], "unavailable"),
        "baseline_price": review["price"],
        "baseline_price_text": review["price_text"],
        "is_true_zero": review["is_true_zero"],
        "adopted_samples": adopted,
        "adopted_identities": [a["identity"] for a in adopted],
        "excluded_samples": excluded,
        "considered_identities": considered_ids,
        "candidate_count": review["candidate_count"],
        "eligible_count": review["eligible_count"],
        "explanation": message,
    }
    return basis


def append_round(entry: dict[str, Any], basis: dict[str, Any]) -> dict[str, Any]:
    rounds = entry.setdefault("rounds", [])
    round_record = {
        "round": basis["round"],
        "at": basis["created_at"],
        "trigger": basis["trigger"],
        "basis_no": basis["basis_no"],
        "result_code": basis["result_code"],
        "message": basis["explanation"],
        "adopted_identities": list(basis["adopted_identities"]),
        "considered_identities": list(basis["considered_identities"]),
        "baseline_price_text": basis["baseline_price_text"],
    }
    rounds.append(round_record)
    return round_record


def stamp_sample_consumption(basis: dict[str, Any]) -> None:
    """在被采用样本上回写“被哪条基线、哪一轮依据单消耗”的关联。"""
    for ref in basis.get("adopted_samples", []):
        sid = ref.get("sample_id")
        sample = store.find("sample_store", int(sid)) if sid is not None else None
        if sample is None:
            continue
        consumed = sample.setdefault("consumed_by", [])
        link = {
            "baseline_id": basis.get("baseline_id"),
            "basis_no": basis.get("basis_no"),
            "round": basis.get("round"),
            "at": basis.get("created_at"),
            "role": "adopted_true_zero" if ref.get("is_true_zero") else "adopted_quote",
        }
        # 同一依据单不重复回写
        if not any(c.get("basis_no") == link["basis_no"] for c in consumed):
            consumed.append(link)
        sample["关联基线"] = f"基线#{basis.get('baseline_id')} {basis.get('basis_no')} 第{basis.get('round')}轮采用"


def latest_baseline_for_goods(goods_id: Any, spec: str | None = None, site: str | None = None) -> dict[str, Any] | None:
    target = norm_token(goods_id)
    candidates = [b for b in store.rows("price_baseline") if norm_token(b.get("商品标识")) == target]
    if spec:
        spec_norm = norm_token(spec)
        candidates = [b for b in candidates if not b.get("归一规格") or norm_token(b.get("归一规格")) == spec_norm]
    if site:
        site_norm = norm_token(site)
        candidates = [
            b for b in candidates
            if not b.get("站点范围") or site_norm in norm_token(b.get("站点范围"))
            or norm_token(b.get("站点范围")) in site_norm
        ]
    if not candidates:
        return None
    confirmed = [b for b in candidates if b.get("status") == "已生效" and b.get("confirmed")]
    pool = confirmed or candidates
    return sorted(pool, key=lambda b: (str(b.get("更新时间", "")), int(b.get("id", 0))))[-1]


def verify_baseline_samples(baseline: dict[str, Any]) -> dict[str, Any]:
    """比价执行前，从页面样本库复核基线依据的样本是否仍在、资格是否仍成立。"""
    basis = baseline.get("confirmed_basis") or baseline.get("basis") or {}
    refs = basis.get("adopted_samples", []) if isinstance(basis, dict) else []
    checks: list[dict[str, Any]] = []
    # 没有依据样本（例如历史已生效基线）时不做硬性失效拦截；
    # 有明确依据单则逐条回样本库复核，任一失效即不可用。
    all_ok = True
    scope = scope_of(baseline)
    for ref in refs:
        sid = ref.get("sample_id")
        sample = store.find("sample_store", int(sid)) if sid is not None else None
        if sample is None:
            all_ok = False
            checks.append({"identity": ref.get("identity"), "ok": False, "reason": "依据样本已不在页面样本库"})
            continue
        evaluation = evaluate_sample(sample, scope)
        ok = bool(evaluation["eligible"])
        all_ok = all_ok and ok
        checks.append({
            "identity": evaluation["identity"],
            "sample_id": sid,
            "ok": ok,
            "code": evaluation["code"],
            "is_true_zero": evaluation["is_true_zero"],
            "raw_price": evaluation["raw_price"],
            "reason": evaluation["reason"],
        })
    return {
        "checked_at": now_iso(),
        "basis_no": basis.get("basis_no"),
        "round": basis.get("round"),
        "has_basis": bool(refs),
        "adopted_identities": basis.get("adopted_identities", []),
        "checks": checks,
        "samples_ok": all_ok,
    }
