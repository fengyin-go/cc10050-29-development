"""启动后幂等补齐题面场景数据。

场景一 SP-Z1900：第一次重算时范围内没有样本（空态轮次保留解释），
随后迟到同规格样本 Z19（真实 0 元）、一条同商品解析失败样本 PF-20、
一条同商品其他规格的 0 元赠品 GIFT-07；值班员继续原重算并签发。

场景二 SP-NOQ-02：价格字段空白 BL-31、解析失败 PF-32、价格不可解析 UP-33，
始终没有合格报价，基线不能签发，比价不能领用。
"""
from __future__ import annotations

from app.services.price_baseline import PriceBaselineService
from app.services.price_compare import PriceCompareService
from app.services.sample_store import SampleStoreService
from app.store import store

BASELINE_SVC = PriceBaselineService()
COMPARE_SVC = PriceCompareService()
SAMPLE_SVC = SampleStoreService()

ZERO_PRODUCT = "SP-Z1900"
EMPTY_PRODUCT = "SP-NOQ-02"
ZERO_SPEC = "标准版 500g"
ZERO_SITE = "华东自营站"
EMPTY_SPEC = "家庭装 1kg"
EMPTY_SITE = "华南官方店"


def _create_baseline(product: str, spec: str, site: str, declared_price: str) -> dict:
    entry, missing = BASELINE_SVC.create_entry({
        "商品标识": product,
        "归一规格": spec,
        "基线价格": declared_price,
        "采样窗口": "滚动7天",
        "更新时间": "2026-11-26 09:50",
        "站点范围": site,
        "申请说明": "运营签发前核对申请",
    })
    assert entry is not None, missing
    return entry


def _create_sample(**values) -> dict:
    # status/pending/abnormal 是保留字段，通用 create_entry 不会从 values 写入，
    # 这里在建行后补上种子场景需要的状态。
    forced_status = values.pop("status", None)
    forced_abnormal = values.pop("abnormal", None)
    sample, missing = SAMPLE_SVC.create_entry(values)
    assert sample is not None, missing
    if forced_status:
        sample["status"] = forced_status
        sample["pending"] = forced_status != "已解析"
    if forced_abnormal is not None:
        sample["abnormal"] = bool(forced_abnormal)
    return sample


def bootstrap() -> None:
    # 幂等：已存在场景商品的基线就不再补。
    if any(b.get("商品标识") == ZERO_PRODUCT for b in store.rows("price_baseline")):
        return

    # ---------- 场景一：真实零价 Z19 ----------
    zero_baseline = _create_baseline(ZERO_PRODUCT, ZERO_SPEC, ZERO_SITE, "0")
    bid_zero = int(zero_baseline["id"])

    # 值班员第一次点重算：样本库还没有同规格报价 → 空态轮次 R1 必须保留。
    BASELINE_SVC.recompute_baseline(bid_zero)

    # 空态确认前迟到的同规格样本 Z19：原始报价条目为 0，解析成功。
    _create_sample(
        样本编号="Z19",
        样本指纹="Z19",
        样本批次="Z19-迟到批次",
        站点名称=ZERO_SITE,
        站点范围=ZERO_SITE,
        商品标识=ZERO_PRODUCT,
        归一规格=ZERO_SPEC,
        报价="0",
        解析状态="解析成功",
        原始HTML摘要='<div class="price-box"><span class="cur">¥</span><span class="price">0.00</span></div>',
        抓取时间="2026-11-26 10:02",
        status="已解析",
    )

    # 同商品一条解析失败。
    _create_sample(
        样本编号="PF-20",
        样本指纹="PF-20",
        样本批次="PF-解析失败批次",
        站点名称=ZERO_SITE,
        站点范围=ZERO_SITE,
        商品标识=ZERO_PRODUCT,
        归一规格=ZERO_SPEC,
        报价="",
        解析状态="解析失败",
        失败原因="价格选择器未命中，价格字段缺失",
        原始HTML摘要='<div class="price-box">解析失败：未找到 .price 节点</div>',
        抓取时间="2026-11-26 10:03",
        abnormal=True,
    )

    # 同商品、其他规格的 0 元赠品：范围必须排除，不能影响 Z19 当前行。
    gift = _create_sample(
        样本编号="GIFT-07",
        样本指纹="GIFT-07",
        样本批次="赠品批次",
        站点名称=ZERO_SITE,
        站点范围=ZERO_SITE,
        商品标识=ZERO_PRODUCT,
        归一规格="赠品 10g 试用装",
        报价="0",
        解析状态="解析成功",
        原始HTML摘要='<span class="gift">买正装赠送 10g 试用装 0元</span>',
        抓取时间="2026-11-26 10:04",
        status="已解析",
    )

    # 值班员继续原重算 → R2 采用 Z19；随后核对签发。
    BASELINE_SVC.recompute_baseline(bid_zero)
    BASELINE_SVC.issue_baseline(bid_zero)

    # 比价页：该商品的批次，已可领用确认基线并完成计算。
    cmp_zero, _ = COMPARE_SVC.create_entry({
        "比价批次": "CMP-Z19-001",
        "商品标识": ZERO_PRODUCT,
        "归一规格": ZERO_SPEC,
        "站点范围": ZERO_SITE,
        "最低价站点": "待核算",
        "价差比例": "排队中",
        "计算时间": "2026-11-26 10:10",
    })
    assert cmp_zero is not None
    COMPARE_SVC.run_compare(int(cmp_zero["id"]))

    # ---------- 场景二：无合格报价 ----------
    empty_baseline = _create_baseline(EMPTY_PRODUCT, EMPTY_SPEC, EMPTY_SITE, "待核定")
    bid_empty = int(empty_baseline["id"])

    _create_sample(
        样本编号="BL-31",
        样本指纹="BL-31",
        样本批次="BL-空白价格批次",
        站点名称=EMPTY_SITE,
        站点范围=EMPTY_SITE,
        商品标识=EMPTY_PRODUCT,
        归一规格=EMPTY_SPEC,
        报价="",
        解析状态="解析成功",
        原始HTML摘要='<span class="price"></span>',
        抓取时间="2026-11-26 10:05",
    )
    _create_sample(
        样本编号="PF-32",
        样本指纹="PF-32",
        样本批次="PF-32-解析失败批次",
        站点名称=EMPTY_SITE,
        站点范围=EMPTY_SITE,
        商品标识=EMPTY_PRODUCT,
        归一规格=EMPTY_SPEC,
        报价="￥--",
        解析状态="解析失败",
        失败原因="价格文本为占位符 --",
        原始HTML摘要="解析失败：价格节点文本为 --",
        抓取时间="2026-11-26 10:06",
        abnormal=True,
    )
    _create_sample(
        样本编号="UP-33",
        样本指纹="UP-33",
        样本批次="UP-不可解析批次",
        站点名称=EMPTY_SITE,
        站点范围=EMPTY_SITE,
        商品标识=EMPTY_PRODUCT,
        归一规格=EMPTY_SPEC,
        报价="价格异常##",
        解析状态="解析成功",
        原始HTML摘要='<span class="price">价格异常##</span>',
        抓取时间="2026-11-26 10:07",
    )

    # 重算 → 暂无可用报价，不能签发。
    BASELINE_SVC.recompute_baseline(bid_empty)

    cmp_empty, _ = COMPARE_SVC.create_entry({
        "比价批次": "CMP-NOQ-002",
        "商品标识": EMPTY_PRODUCT,
        "归一规格": EMPTY_SPEC,
        "站点范围": EMPTY_SITE,
        "最低价站点": "待核算",
        "价差比例": "排队中",
        "计算时间": "2026-11-26 10:11",
    })
    assert cmp_empty is not None
    COMPARE_SVC.run_compare(int(cmp_empty["id"]))
