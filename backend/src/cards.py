# -*- coding: utf-8 -*-
"""显卡的领域逻辑：管理编号、汇率快照、成本与利润换算。

**金额与汇率的对应关系**（整套系统的核心约定，改这里之前先想清楚）：

| 金额         | 用哪个汇率        | 理由                                     |
|--------------|-------------------|------------------------------------------|
| 购入价       | purchase_fx_rate  | 钱是买卡那天付的                         |
| 国际运费     | purchase_fx_rate  | 跟着采购一起发生，与采购同期结汇         |
| 国内运费     | sale_fx_rate      | 卖出去才发生的支出，与售价同期            |
| 出售价       | sale_fx_rate      | 钱是成交那天收的                         |

汇率一旦取到就**写死在卡片行里**（purchase_fx_rate / sale_fx_rate），之后再也不重算。
不快照的话，同一张卡今天算出来的利润和昨天不一样——汇率每天都在动，而已经发生的
交易的盈亏是不会变的。要改只能显式改（fx_manual=1，自动刷新会跳过它）。

**资金池例外**（设了归属人 ``owner_id``）：这张卡的日元是从归属人的资金池里出的，那它的人民币成本
就不是「金额按买卡那天的牌价折」，而是「被吃掉的那几批注资，各按各自的换汇价折算再
相加」——钱早就换好了，买卡那天的市场价与真实成本无关。分摊结果由 src.funds 算好后
回写在 pool_purchase_cny / pool_intl_cny 上，这里直接取用。出售侧的收入口径不受影响，
一律走 sale_fx_rate；只是以**日元**卖掉时，那笔日元会按同一个 sale_fx_rate 回流到归属人
的池里（见 src.funds 的「出售回流」），收入与回流的钱用的是同一个价。
"""

from __future__ import annotations

import datetime as dt
import logging
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from src import catalog, db, people
from src.fx import RATE_UNIT, FxError, get_rate
from src.schema import CARD_STATUSES

log = logging.getLogger(__name__)

_CENT = Decimal("0.01")
_RATE_UNIT = Decimal(str(RATE_UNIT))

# 走到这些状态说明卡已经出手了，出售侧金额才算数
SOLD_STATUSES = {"packed", "shipped", "paid"}

# 流程走完的状态：**不用填售价也算处理完了**——不在库、不标「未出售」，整机里这样的部件
# 也不拦着整台结清。原来的「自用」并进了已打款，留着自己用的货就是售价空着的已打款。
DONE_STATUSES = {"paid"}


def is_settled(row: Dict[str, Any]) -> bool:
    """一张卡 / 一个部件处理完了没有：填了售价，或者已打款（含售价空着的，即原来的自用）。

    库存列表的「在库 / 结清」、整机的「部件全部处理完」、概览页的库存数都按这一个判断，
    各写一份的下场是同一件货在这页算在库、在那页算结清。
    """
    return row.get("sale_amount") is not None or row.get("status") in DONE_STATUSES


# ── 管理编号 ────────────────────────────────────────────────────────────── #

def next_mgmt_no(year: Optional[int] = None) -> str:
    """生成 ``GPU-2026-0001`` 形式的编号，按年重新计数。

    用 ``MAX(序号)+1`` 而不是 ``COUNT(*)+1``：删掉一张卡后 COUNT 会退回去，
    下一张新卡就会拿到一个已经用过的编号，而 mgmt_no 上有唯一索引，插入直接失败。
    """
    year = year or dt.date.today().year
    prefix = f"GPU-{year}-"
    row = db.query_one(
        "SELECT MAX(CAST(SUBSTRING(mgmt_no, %s) AS UNSIGNED)) AS max_seq "
        "FROM cards WHERE mgmt_no LIKE %s",
        (len(prefix) + 1, prefix + "%"),
    )
    max_seq = int((row or {}).get("max_seq") or 0)
    return f"{prefix}{max_seq + 1:04d}"


# ── 汇率快照 ────────────────────────────────────────────────────────────── #

def resolve_fx(
    purchase_date: Optional[dt.date],
    sale_date: Optional[dt.date],
    allow_network: bool = True,
) -> Dict[str, Any]:
    """按买入日 / 卖出日各取一次 JPY→CNY 汇率。

    取不到不抛异常，只把对应字段留空并在 ``warnings`` 里说明。理由：录卡这件事不该
    因为汇率接口抽风而做不下去——先把卡存进去，汇率之后用「刷新汇率」补即可。
    """
    out: Dict[str, Any] = {
        "purchase_fx_rate": None, "purchase_fx_date": None,
        "sale_fx_rate": None, "sale_fx_date": None,
        "warnings": [],
    }
    for date_value, rate_key, date_key, label in (
        (purchase_date, "purchase_fx_rate", "purchase_fx_date", "购入日"),
        (sale_date, "sale_fx_rate", "sale_fx_date", "出售日"),
    ):
        if not date_value:
            continue
        try:
            result = get_rate(date_value, allow_network=allow_network)
        except FxError as exc:
            out["warnings"].append(f"{label}汇率获取失败：{exc}")
            continue
        out[rate_key] = result["rate"]
        out[date_key] = result["rate_date"]
        if result["stale"]:
            out["warnings"].append(
                f"{label} {date_value} 无牌价，已回退到 {result['rate_date']} 的汇率"
            )
        elif result["rate_date"] != date_value:
            out["warnings"].append(
                f"{label} {date_value} 是非交易日，采用 {result['rate_date']} 的牌价"
            )
    return out


# ── 金额换算 ────────────────────────────────────────────────────────────── #

def _dec(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _to_cny(amount: Any, currency: str, rate: Any) -> Optional[Decimal]:
    """把一笔金额折成人民币。JPY 需要汇率，CNY 原样返回。

    rate 的计价单位是 100 日元（fx.RATE_UNIT）：「100 日元 = rate 人民币」，约 4.32。
    所以日元金额折人民币是 **× rate ÷ 100**：390000 × 4.3169 ÷ 100 = 16836 元。
    """
    amount = _dec(amount)
    if amount is None:
        return None
    if (currency or "CNY").upper() == "CNY":
        return amount
    rate = _dec(rate)
    if rate is None or rate <= 0:
        return None  # 汇率还没取到：宁可显示「—」，也不要拿一个错的数字去凑
    return amount * rate / _RATE_UNIT


def _to_jpy(amount: Any, currency: str, rate: Any) -> Optional[Decimal]:
    """把一笔金额折成日元——_to_cny 的反向，口径是同一个（100 日元 = rate 人民币），
    所以人民币折日元是 **× 100 ÷ rate**。

    「日元总成本」和「人民币总成本」是同一笔账的两种说法，不是另一套口径。两点差别
    值得记住：

    - **资金池只影响人民币那一侧**。池子里装的就是日元，花了多少日元是行上填的原始
      金额，与「用哪几批注资去折算」无关，所以这里不看 pool_* 那三列。
    - **缺汇率的时机正好反过来**。全部以日元记账的行（常态）折日元一分汇率都不用，
      人民币侧折不出来时它照样是个准数；反过来国内运费是人民币付的，它折日元才需要
      出售汇率。
    """
    amount = _dec(amount)
    if amount is None:
        return None
    if (currency or "CNY").upper() == "JPY":
        return amount
    rate = _dec(rate)
    if rate is None or rate <= 0:
        return None  # 同 _to_cny：宁可显示「—」，也不要拿一个错的数字去凑
    return amount * _RATE_UNIT / rate


def _round(value: Optional[Decimal]) -> Optional[float]:
    if value is None:
        return None
    return float(value.quantize(_CENT, rounding=ROUND_HALF_UP))


def _round_jpy(value: Optional[Decimal]) -> Optional[float]:
    # 日元没有「分」，留两位小数会让人把它当成人民币金额去读
    if value is None:
        return None
    return float(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def uses_pool(row: Dict[str, Any]) -> bool:
    """这一行的采购成本该不该按资金池的注资汇率算：**有归属人就是**。

    归属人即「这件货的钱从谁的池子里出」，选了就扣，不再有单独的「确认扣除」——
    原来那道闸门（``fund_source`` + ``pool_confirmed_at``，两列留着不删）防的是
    「购入价刚敲两位数就扣走一笔」，可扣款本来就跟着金额同步，敲完自然就对了；
    反倒是闸门让「设了归属人却没扣钱」成了常态，池子余额和实际对不上。

    没有归属人的货不进池，照旧按购入日牌价折算。归属人是用户系统里的人（见 src.people）。
    """
    return bool(row.get("owner_id"))


def _purchase_side(
    row: Dict[str, Any], amount_key: str, currency_key: str, pool_key: str, rate: Any
) -> Optional[Decimal]:
    """采购侧的一笔支出折人民币：走资金池的用分摊结果，否则按牌价折算。

    只有**日元**支出才可能走资金池（池子里装的是日元）；同一张卡上如果某项直接以
    人民币支付，那项照旧原样计入。分摊结果为 None（注资缺汇率 / 还没重算）时这里
    也返回 None，让它按「缺汇率」处理——总比拿市场牌价冒充真实换汇成本强。
    """
    if uses_pool(row) and (row.get(currency_key) or "").upper() == "JPY":
        # 填了 0 的那项（常见于「国际运费 0」）不会生成扣款（funds.poolable_amounts 只收
        # 正数），分摊结果自然是空的——那是「没花钱」，不是「缺汇率」
        if _dec(row.get(amount_key)) == 0:
            return Decimal("0")
        return _dec(row.get(pool_key))
    return _to_cny(row.get(amount_key), row.get(currency_key), rate)


def compute_money(row: Dict[str, Any]) -> Dict[str, Any]:
    """算出这张卡的成本、收入、利润（全部折成人民币）。

    任何一项该折算却折不出来（缺汇率）时，含它的合计一律返回 None 而不是当 0 处理——
    把缺失当零会算出一个看起来正常、实际严重偏高的利润，比留空危险得多。
    """
    p_rate = row.get("purchase_fx_rate")
    s_rate = row.get("sale_fx_rate")

    purchase = _purchase_side(row, "purchase_amount", "purchase_currency", "pool_purchase_cny", p_rate)
    intl = _purchase_side(row, "intl_shipping_amount", "intl_shipping_currency", "pool_intl_cny", p_rate)
    domestic = _to_cny(row.get("domestic_shipping_amount"), row.get("domestic_shipping_currency"), s_rate)
    revenue = _to_cny(row.get("sale_amount"), row.get("sale_currency"), s_rate)

    # 同三项的日元口径。货是在日本买的，成本天然是笔日元账，列表上要能对着日站的价格看
    purchase_jpy = _to_jpy(row.get("purchase_amount"), row.get("purchase_currency"), p_rate)
    intl_jpy = _to_jpy(row.get("intl_shipping_amount"), row.get("intl_shipping_currency"), p_rate)
    domestic_jpy = _to_jpy(
        row.get("domestic_shipping_amount"), row.get("domestic_shipping_currency"), s_rate)

    # 只有「填了金额但折不出来」才算缺口；压根没填的项按 0 计入合计。
    def part(raw: Any, converted: Optional[Decimal]) -> tuple[Decimal, bool]:
        if _dec(raw) is None:
            return Decimal("0"), False
        if converted is None:
            return Decimal("0"), True
        return converted, False

    cost_total = Decimal("0")
    cost_incomplete = False
    cost_total_jpy = Decimal("0")
    cost_jpy_incomplete = False
    for raw, converted, converted_jpy in (
        (row.get("purchase_amount"), purchase, purchase_jpy),
        (row.get("intl_shipping_amount"), intl, intl_jpy),
        (row.get("domestic_shipping_amount"), domestic, domestic_jpy),
    ):
        value, missing = part(raw, converted)
        cost_total += value
        cost_incomplete = cost_incomplete or missing
        # 两种口径各算各的缺口：日元侧算得出来的时候不该被人民币侧的缺汇率拖成「—」
        value_jpy, missing_jpy = part(raw, converted_jpy)
        cost_total_jpy += value_jpy
        cost_jpy_incomplete = cost_jpy_incomplete or missing_jpy

    revenue_value, revenue_missing = part(row.get("sale_amount"), revenue)
    has_revenue = _dec(row.get("sale_amount")) is not None

    profit: Optional[Decimal] = None
    margin: Optional[float] = None
    if has_revenue and not revenue_missing and not cost_incomplete:
        profit = revenue_value - cost_total
        if revenue_value > 0:
            margin = float((profit / revenue_value * 100).quantize(_CENT, rounding=ROUND_HALF_UP))
    elif not has_revenue and not cost_incomplete:
        # 还没卖：利润栏显示「-成本」，与整机未卖完时的口径一致（收入 0 − 成本）。
        # 这是「钱压在货上」而不是亏损，分红那边按 sale_cny 是否为空区分（见 funds.split_dividends）；
        # 利润率没有收入作分母，留空。
        profit = -cost_total

    return {
        "purchase_cny": _round(purchase),
        "intl_shipping_cny": _round(intl),
        "domestic_shipping_cny": _round(domestic),
        "sale_cny": _round(revenue),
        "cost_total_cny": None if cost_incomplete else _round(cost_total),
        "cost_total_jpy": None if cost_jpy_incomplete else _round_jpy(cost_total_jpy),
        "profit_cny": _round(profit),
        "profit_margin": margin,
        # 缺汇率导致算不出来时前端要显示提示，而不是一个空白格子
        "incomplete": cost_incomplete or (has_revenue and revenue_missing),
        # 采购成本是按资金池的注资汇率算的（前端据此标注，别让人以为用的是当日牌价）
        "from_pool": uses_pool(row),
        "pool_fx_rate": _round_rate(row.get("pool_fx_rate")),
    }


def expected_money(row: Dict[str, Any], money: Dict[str, Any],
                   prices: catalog.PriceMap) -> Dict[str, Any]:
    """按型号的预计售价估这张卡卖掉能赚多少（口径见 src.catalog）。

    处理完的卡不估（真实利润已经有了）；成本折不出来或型号没有预计售价时给 None。
    预计售价是到手价，不再扣国内运费——没卖的卡运费还不知道，已经填了的在总成本里。
    """
    price = catalog.lookup(prices, "gpu", row.get("model"))
    settled = is_settled(row)
    out: Dict[str, Any] = {
        "expected_sale_cny": _round(price), "expected_profit_cny": None,
        # 还没收回、按预计售价能收回的钱，与「没卖却查不到预计售价」的件数。库存页的总利润
        # 要把前者加进去、把后者报出来（见 inventory_api.stats），与整机同名字段同义
        "expected_pending_cny": None if settled or price is None else _round(price),
        "expected_missing": 1 if not settled and price is None else 0,
    }
    if settled or price is None or money["cost_total_cny"] is None:
        return out
    out["expected_profit_cny"] = _round(price - Decimal(str(money["cost_total_cny"])))
    return out


def _round_rate(value: Any) -> Optional[float]:
    # 汇率量级是 4.32（100 日元 = ? 人民币），4 位小数就有五位有效数字，够看出批次差别了
    value = _dec(value)
    return float(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)) if value is not None else None


# ── 序列化 ──────────────────────────────────────────────────────────────── #

def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return str(value)


def serialize(row: Dict[str, Any], media: Optional[List[Dict[str, Any]]] = None,
              names: Optional[Dict[int, str]] = None,
              prices: Optional[catalog.PriceMap] = None) -> Dict[str, Any]:
    """把数据库行转成 API 响应。

    Decimal 和 date 都不是 JSON 原生类型，必须显式转——直接丢给 FastAPI 会在序列化
    阶段报错，而那个错的堆栈完全指不到是哪个字段的问题。

    ``owner`` 换成归属人现在的显示名（``owner_id`` 才是认人的那一列）：库里同名的老列
    存的是迁移前的名字，原样下发的话改过名的人在页面上还是旧名字。列表一次序列化几百行，
    由调用方传入 ``people.names()``，免得逐行查用户表；``prices``（``catalog.price_map()``）同理。
    """
    out: Dict[str, Any] = dict(row)
    for key in ("purchase_date", "sale_date", "purchase_fx_date", "sale_fx_date"):
        out[key] = _iso(row.get(key))
    for key in ("created_at", "updated_at"):
        out[key] = _iso(row.get(key))
    for key in (
        "purchase_amount", "intl_shipping_amount",
        "domestic_shipping_amount", "sale_amount",
        "purchase_fx_rate", "sale_fx_rate",
        "pool_purchase_cny", "pool_intl_cny", "pool_fx_rate",
    ):
        value = row.get(key)
        out[key] = float(value) if value is not None else None
    out["fx_manual"] = bool(row.get("fx_manual"))
    out["owner"] = people.name_of(row.get("owner_id"), names)
    # 两列已停用（资金池改由归属人决定，见 uses_pool），不再下发
    out.pop("fund_source", None)
    out.pop("pool_confirmed_at", None)
    out["money"] = compute_money(row)
    out["money"].update(expected_money(
        row, out["money"], catalog.price_map() if prices is None else prices))
    if media is not None:
        out["media"] = media
    return out


def load_media(card_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """批量取多张卡的媒体，按 card_id 分组。

    列表页每行都要显示一张封面图。逐行查一次是典型的 N+1——20 行就是 20 次往返，
    这里一次 IN 查询全取回来再分组。
    """
    if not card_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(card_ids))
    rows = db.query(
        f"SELECT id, card_id, category, kind, stored_name, public_url, filename, "
        f"mime_type, size_bytes, sort_order, created_at "
        f"FROM card_media WHERE card_id IN ({placeholders}) "
        f"ORDER BY card_id, category, sort_order, id",
        card_ids,
    )
    grouped: Dict[int, List[Dict[str, Any]]] = {cid: [] for cid in card_ids}
    for row in rows:
        item = dict(row)
        item["created_at"] = _iso(row.get("created_at"))
        item["size_bytes"] = int(row["size_bytes"]) if row.get("size_bytes") is not None else None
        grouped.setdefault(row["card_id"], []).append(item)
    return grouped


def log_status(card_id: int, from_status: Optional[str], to_status: str, note: str = "") -> None:
    if from_status == to_status:
        return
    db.execute(
        "INSERT INTO card_status_logs (card_id, from_status, to_status, note) "
        "VALUES (%s, %s, %s, %s)",
        (card_id, from_status, to_status, (note or "")[:500]),
    )


def validate_status(status: Optional[str]) -> str:
    status = (status or "purchased").strip()
    if status not in CARD_STATUSES:
        raise ValueError(f"未知状态：{status}")
    return status
