# -*- coding: utf-8 -*-
"""品牌 / 型号字典与预计售价。

**字典按部件类型分**（``schema.CATALOG_CATEGORIES``）：单卡算显卡（gpu），整机部件按自己的
``part_type``。同一个名字在不同类型下是两条（ASUS 的显卡、ASUS 的主板）。型号独立于品牌——
型号是芯片名（RTX 4090、i9-13900K、DDR5），哪家做的都是同一个型号。

**录入只能从字典里选**，不能现场输入：一个可以随手敲的品牌框，几台机器之后同一个厂商就会有
三种写法，按品牌、按型号归类和估价全都对不上。字典在「品牌型号」页维护。卡片 / 部件上存的
仍是名字字符串，不是字典 id——删掉字典里的一条不会动已经录进去的货（与购买平台同一个道理），
也因此**字典里的名字不给改**：改名等于让所有用过它的货和字典断开。

**预计售价**是人民币、单件。没卖的货按它估「如果按预计价卖掉能赚多少」。
显卡型号可以绑定一个回收行情型号（``gpu_models.buyback_model``），绑了的价由行情自动写进同一列、
不许手改（``src/buyback.py``），所以这里读价的逻辑不用区分价是手填的还是行情来的。
**只有 ``schema.PRICED_CATEGORIES`` 里的类型（显卡、内存）参与**：别的类型即使字典里
填了价也不读，整机里没卖的 CPU / 主板这些既不计入预计收入、也不算「缺价」。

价挂在哪儿分两种：显卡挂在型号上（RTX 4090 一个价）；``schema.SPEC_PRICED_CATEGORIES``
（内存）的价由型号 × 规格一起定——DDR5 8GB 和 DDR5 32GB 是同一个型号、差好几倍的价，
所以这些类型另有一张规格字典（``catalog_specs``，部件的 spec 一栏只能从这里选）和一张
按格子填的价表（``catalog_spec_prices``），型号自己的 ``expected_price`` 不读。规格同样
存名字、不给改名，理由同上。


- 单卡：预计利润 = 型号预计售价 − 总成本。
- 整机：预计收入 = 已卖部件的实际售价 + 没处理的显卡 / 内存部件按预计售价 × 数量；预计利润 =
  预计收入 − 总成本。售价空着的已打款部件（原来的自用）没有收入，按 0 计。
- 成本缺汇率时预计利润给 None（与真实利润同一条「缺汇率不当零」）。
- **没卖却查不到预计售价的显卡 / 内存按 0 收入计入**，并报出缺几件（``expected_missing``）：整机里
  填了价的部件照样算进来，库存页的总利润也是这个口径。这样只会把利润估低、不会估高，
  与「缺汇率不当零」防的是同一件事——别算出一个偏高的数。页面上缺价时一定要标出件数，
  别让人把它当成完整的估算。
- 已经处理完的货（填了售价，或已打款，见 ``cards.is_settled``）不再给预计值：真实利润已经有了。

这里只管字典本身与按名字查价；预计利润的算式在 ``cards.expected_money`` /
``devices.expected_money``，跟真实利润放在一起，口径改起来是一处。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Optional, Tuple

from src import db
from src.schema import PRICED_CATEGORIES, SPEC_PRICED_CATEGORIES

# 键是 (类型, 小写型号) 或 (类型, 小写型号, 小写规格)，后一种只给 SPEC_PRICED_CATEGORIES
PriceMap = Dict[Tuple[str, ...], Decimal]

# 价只挂在型号上的类型
_MODEL_PRICED = [c for c in PRICED_CATEGORIES if c not in SPEC_PRICED_CATEGORIES]


def _key(name: Any) -> str:
    return str(name).strip().lower()


def price_map() -> PriceMap:
    """全部填了预计售价的型号（或型号 × 规格）→ 单价。

    列表一次要估几百行，逐行查字典是 N+1；字典本身只有几十上百条，一次取回来查表即可。
    名字按小写比，与库里不分大小写的唯一键一致——字典里是 RTX 4090、货上录的是 rtx 4090，
    在 MySQL 看来是同一条，这里也得当同一条。
    """
    out: PriceMap = {}
    if _MODEL_PRICED:
        rows = db.query(
            "SELECT category, name, expected_price FROM gpu_models WHERE expected_price IS NOT NULL "
            f"AND category IN ({', '.join(['%s'] * len(_MODEL_PRICED))})",
            _MODEL_PRICED,
        )
        for r in rows:
            out[(r["category"], _key(r["name"]))] = Decimal(str(r["expected_price"]))
    if SPEC_PRICED_CATEGORIES:
        rows = db.query(
            "SELECT m.category, m.name AS model, s.name AS spec, p.expected_price "
            "FROM catalog_spec_prices p "
            "JOIN gpu_models m ON m.id = p.model_id JOIN catalog_specs s ON s.id = p.spec_id "
            f"WHERE m.category IN ({', '.join(['%s'] * len(SPEC_PRICED_CATEGORIES))})",
            SPEC_PRICED_CATEGORIES,
        )
        for r in rows:
            out[(r["category"], _key(r["model"]), _key(r["spec"]))] = Decimal(str(r["expected_price"]))
    return out


def is_priced(category: Optional[str]) -> bool:
    """这一类估不估预计售价。不估的类型既不计入预计收入、也不算缺价。"""
    return category in PRICED_CATEGORIES


def lookup(prices: PriceMap, category: Optional[str], model: Optional[str],
           spec: Optional[str] = None) -> Optional[Decimal]:
    """按类型 + 型号（按规格定价的类型再加规格）查单件预计售价；缺哪样、字典里没有、
    或没填价都是 None。"""
    if not category or not model or not str(model).strip():
        return None
    if category in SPEC_PRICED_CATEGORIES:
        if not spec or not str(spec).strip():
            return None
        return prices.get((category, _key(model), _key(spec)))
    return prices.get((category, _key(model)))
