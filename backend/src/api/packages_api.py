# -*- coding: utf-8 -*-
"""包裹打包：一个打包编号一行，记下装了哪几张显卡、快递单号、这个包裹的钱回来没有。

**显卡挂在 ``package_cards`` 上**，不做成自由文本：「这张 4090 是哪个包裹寄出去的」得能
从卡反查、能点进详情，删卡时关联也能自动摘掉。原来另有一栏「其他物品」（``contents``，线材、
赠品之类），页面上已经去掉；列只留不删，请求体里不带它时原值保留，不会被一次保存清空。

**整机里拆出来卖的显卡部件**和单卡一样要装箱寄走，挂在 ``package_parts`` 上（只收
``part_type = 'gpu'``）。两种卡在接口上是同一个形状、同一个 ``cards`` 列表，靠 ``kind``
（``card`` / ``part``）区分，``key`` 是前端去重用的 ``card-12`` / ``part-5``——两张表的 id
会撞号。部件自己没有编号，显示所属整机的；价值的取法与单卡相同（售价、型号都在部件行上）。

**快递单号可空**：先打包、交给快递之后才拿到单号是常态，打包编号才是一个包裹的身份。
单号不设唯一：拆单、补寄时不同包裹共用一个单号的情况见过。

**包裹会推进里面货的状态**：装进包裹是已打包，填了快递单号是交给快递了（已寄出）；删掉单号
退回已打包（``_package_stage``）。**已打款不归包裹管**：包裹不记回款（``packages.paid_back`` 列只留
不用），钱到没到在货自己的详情里改，包裹也绝不把已打款的货拉回来。装箱时的原状态记在关联行的
``prev_status`` 上，它是下限；移出包裹（或删包裹）时，还停在已打包 / 已寄出的退回原状态，
人在详情里另改成别的的不动。
单卡的变动写进 ``card_status_logs``（备注是包裹编号），部件没有自己的状态日志。

**每张卡的售价在包裹弹窗里填**，存的就是货上的售价（人民币）：库存与详情里看到的是同一个数，
不在包裹上另存一份。回写规则见 ``_price_changes``；售价变了的货随后走资金池同步。

**价值**是包裹上存的一个人民币数，但**不能手改**：它就是各卡售价（没填的按参考价值）的合计，
由前端在加卡 / 移卡 / 改售价时算好随表单提交，要改就改那一张卡的售价——不然包裹的应收和
库存里的售价会对不上。以前手改过的老包裹在下一次保存时换成合计。每张卡的参考价值由
``_card_value`` 给：卖了的用实际售价（按出售汇率折人民币），没卖的用型号的预计售价
（src.catalog），两样都没有就是 None——前端合计时报出缺几张，不当 0 悄悄算进去。

**寄出后里面的卡就定了**（``_check_sealed``）：不能再加、不能再移，售价照样能改。

**一张卡只能在一个包裹里**：已经装进别的包裹的卡不出现在候选里，保存时也再拦一道
（两个弹窗同时开着时候选可能是旧的）。要换包裹，先从原来那个包裹里移出来。

**买家**（``buyer_id``）决定这个包裹记在哪本回款账上（见 api/paybacks_api.py）。请求体里没带
这个字段时保留原值而不是清空：升级前还开着的旧页面保存一次，不该把包裹从买家的账上摘掉。

关联整体提交、按货 id 增量写（关联行上有 ``prev_status``，见 ``_sync_links``）。
请求体里没带 ``part_ids`` 时部件关联原样保留，理由同买家。
"""

from __future__ import annotations

import datetime as dt
import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import pymysql
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from src import cards, catalog, db, funds
from src.auth import require_auth
from src.cards import _iso
from src.fx import FxError, get_rate

log = logging.getLogger(__name__)

router = APIRouter(prefix="/packages", tags=["packages"], dependencies=[Depends(require_auth)])

# 候选默认不列流程已经走完的卡（cards.DONE_STATUSES）。
# 「显示全部」时照样能选到——补录老包裹时要用
_DONE_STATUSES = tuple(sorted(cards.DONE_STATUSES))
# 包裹推上去的两档状态，按先后排（_sync_links 靠这个顺序比高低）。移出包裹时只退这两档
_PACKED_STATUSES = ("packed", "shipped")


def next_package_no(year: Optional[int] = None) -> str:
    """``PKG-2026-0001``，按年重新计数。取 MAX 而不取 COUNT 的理由同 cards.next_mgmt_no。"""
    year = year or dt.date.today().year
    prefix = f"PKG-{year}-"
    max_seq = db.query_scalar(
        "SELECT MAX(CAST(SUBSTRING(package_no, %s) AS UNSIGNED)) FROM packages WHERE package_no LIKE %s",
        (len(prefix) + 1, prefix + "%"),
    )
    return f"{prefix}{int(max_seq or 0) + 1:04d}"


def _blank_to_none(v: Optional[str]) -> Optional[str]:
    # 单号、编号常是从聊天记录里复制的，首尾带空格或换行
    if isinstance(v, str):
        v = v.strip()
    return v or None


class PackagePayload(BaseModel):
    # 没有 package_no：打包编号不让改，建的时候按年自动编（next_package_no），之后原样不动。
    # 老页面还会传这个字段，多出来的字段 pydantic 默认忽略
    buyer_id: Optional[int] = None
    tracking_no: Optional[str] = Field(default=None, max_length=64)
    pack_date: Optional[dt.date] = None
    value_cny: Optional[float] = Field(default=None, ge=0)
    card_ids: List[int] = Field(default_factory=list)
    # 整机里的显卡部件（device_parts.id）
    part_ids: List[int] = Field(default_factory=list)
    # 每张卡的售价（人民币），键是 card-12 / part-5。没出现的、值为空的都不动货上的售价
    prices: Dict[str, Optional[float]] = Field(default_factory=dict)
    # 已不在页面上（见模块文档）。没带时保留原值
    contents: Optional[str] = Field(default=None, max_length=1000)
    note: Optional[str] = Field(default=None, max_length=500)

    @field_validator("tracking_no", "contents", "note")
    @classmethod
    def _strip(cls, v: Optional[str]) -> Optional[str]:
        return _blank_to_none(v)

    @field_validator("prices")
    @classmethod
    def _check_prices(cls, v: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
        if any(p is not None and p < 0 for p in v.values()):
            raise ValueError("售价不能是负数")
        return v


# ── 读 ──────────────────────────────────────────────────────────────────── #

_CARD_COLS = "c.id, c.mgmt_no, c.brand, c.model, c.status, c.sale_amount, c.sale_currency, c.sale_fx_rate"
# 部件借用整机的编号：部件自己没有编号，人认的是「DEV-2026-0003 里那张卡」
_PART_COLS = ("p.id, p.device_id, d.mgmt_no, d.title AS device_title, p.brand, p.model, p.status, "
              "p.sale_amount, p.sale_currency, p.sale_fx_rate")
_PART_FROM = "device_parts p JOIN devices d ON d.id = p.device_id"


def _card_value(row: Dict[str, Any], prices: catalog.PriceMap) -> Tuple[Optional[float], Optional[str]]:
    """一张卡（单卡或显卡部件）的参考价值（人民币）与它的来历：``actual`` 实际售价 /
    ``expected`` 预计售价。填了售价却折不出人民币（缺出售汇率）时不退回预计价：那张卡
    已经卖了，拿预计价顶上会让人以为这是它的卖价。"""
    if cards._dec(row.get("sale_amount")) is not None:
        actual = cards._to_cny(row["sale_amount"], row.get("sale_currency"), row.get("sale_fx_rate"))
        return (cards._round(actual), "actual") if actual is not None else (None, None)
    expected = catalog.lookup(prices, "gpu", row.get("model"))
    return (cards._round(expected), "expected") if expected is not None else (None, None)


# 封面取法：(媒体表, 外键列, 排序)。排序与 cards.load_media / devices.load_part_media 一致，
# 取到的就是前端 format.firstImage 在详情里认的那一张
_COVER_SOURCES = {
    "card": ("card_media", "card_id", "category, sort_order, id"),
    "part": ("device_part_media", "part_id", "sort_order, id"),
}


def _covers(kind: str, ids: List[int]) -> Dict[int, str]:
    """每张卡的封面图地址，一次 IN 查询。表名列名只来自上面写死的 _COVER_SOURCES。"""
    if not ids:
        return {}
    table, fk, order = _COVER_SOURCES[kind]
    out: Dict[int, str] = {}
    for r in db.query(
        f"SELECT {fk}, public_url FROM {table} WHERE kind = 'image' "
        f"AND {fk} IN ({', '.join(['%s'] * len(ids))}) ORDER BY {fk}, {order}",
        ids,
    ):
        out.setdefault(int(r[fk]), r["public_url"])
    return out


def _card_items(rows: List[Dict[str, Any]], kind: str = "card",
                prices: Optional[catalog.PriceMap] = None) -> List[Dict[str, Any]]:
    """包裹里的卡与候选共用的形状。弹窗里已选的卡画成带封面的卡片，所以候选也得带封面。"""
    prices = catalog.price_map() if prices is None else prices
    covers = _covers(kind, list({int(r["id"]) for r in rows}))
    out = []
    for row in rows:
        value, value_kind = _card_value(row, prices)
        item = {
            "kind": kind,
            "key": f"{kind}-{row['id']}",
            "id": row["id"],
            "mgmt_no": row["mgmt_no"],
            "brand": row.get("brand"),
            "model": row.get("model"),
            "status": row["status"],
            "cover": covers.get(int(row["id"])),
            "value": value,
            "value_kind": value_kind,
        }
        if kind == "part":
            item["device_id"] = row["device_id"]
            item["device_title"] = row.get("device_title")
        out.append(item)
    return out


def _load_cards(package_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """一次 IN 查询取完这批包裹各装了哪些卡（单卡在前、整机部件在后），再按包裹分组。"""
    if not package_ids:
        return {}
    marks = ", ".join(["%s"] * len(package_ids))
    prices = catalog.price_map()
    card_rows = db.query(
        f"SELECT pc.package_id, {_CARD_COLS} "
        "FROM package_cards pc JOIN cards c ON c.id = pc.card_id "
        f"WHERE pc.package_id IN ({marks}) ORDER BY pc.package_id, pc.sort_order, pc.id",
        package_ids,
    )
    part_rows = db.query(
        f"SELECT pp.package_id, {_PART_COLS} "
        f"FROM package_parts pp JOIN {_PART_FROM} ON p.id = pp.part_id "
        f"WHERE pp.package_id IN ({marks}) ORDER BY pp.package_id, pp.sort_order, pp.id",
        package_ids,
    )
    out: Dict[int, List[Dict[str, Any]]] = {}
    for rows, kind in ((card_rows, "card"), (part_rows, "part")):
        for r, item in zip(rows, _card_items(rows, kind, prices)):
            out.setdefault(int(r["package_id"]), []).append(item)
    return out


def buyer_names() -> Dict[int, str]:
    """{买家 id: 名字}。买家就几行，每次现查，用法同 people.names()。"""
    return {int(r["id"]): r["name"] for r in db.query("SELECT id, name FROM buyers")}


def _serialize(row: Dict[str, Any], card_items: List[Dict[str, Any]],
               buyers: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    buyer_id = row.get("buyer_id")
    if buyers is None and buyer_id:
        buyers = buyer_names()
    return {
        "id": row["id"],
        "package_no": row["package_no"],
        "buyer_id": buyer_id,
        # 只给页面显示，认买家一律用 buyer_id
        "buyer": (buyers or {}).get(int(buyer_id)) if buyer_id else None,
        "tracking_no": row.get("tracking_no"),
        "pack_date": _iso(row.get("pack_date")),
        "value_cny": cards._round(cards._dec(row.get("value_cny"))),
        "cards": card_items,
        "contents": row.get("contents"),
        "note": row.get("note"),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def _get(package_id: int) -> Dict[str, Any]:
    row = db.query_one("SELECT * FROM packages WHERE id = %s", (package_id,))
    if not row:
        raise HTTPException(status_code=404, detail="包裹不存在")
    return _serialize(row, _load_cards([package_id]).get(package_id, []))


@router.get("")
def list_packages():
    """全部包裹，新打的在前（没填打包日期的排最前，多半是刚建还没补全）。
    回款筛选在前端做：一个包裹一行，量不大，切筛选不必再请求一次。"""
    rows = db.query("SELECT * FROM packages ORDER BY pack_date IS NOT NULL, pack_date DESC, id DESC")
    card_map = _load_cards([int(r["id"]) for r in rows])
    buyers = buyer_names()
    return {"items": [_serialize(r, card_map.get(int(r["id"]), []), buyers) for r in rows]}


@router.get("/next-no")
def next_no():
    """新建弹窗打开时预填一个编号。仅供展示，真正的编号在保存那一刻才定。"""
    return {"package_no": next_package_no()}


@router.get("/candidates")
def candidates(
    all_cards: bool = Query(default=False, alias="all", description="连已走完流程的卡也列出来"),
    package_id: Optional[int] = Query(default=None, description="正在编辑的包裹，它自己装着的卡不算「已装箱」"),
):
    """「装哪几张卡」下拉的候选：单卡在前、整机里的显卡部件在后，各自新录的在前。
    已经在别的包裹里的不列（见模块文档）。当前包裹已选的卡由前端并进候选，所以编辑时
    已选的卡被状态过滤掉也不会从下拉里消失。"""
    done = () if all_cards else _DONE_STATUSES
    marks = ", ".join(["%s"] * len(done))
    prices = catalog.price_map()
    card_rows = db.query(
        f"SELECT {_CARD_COLS} FROM cards c WHERE c.is_draft = 0 "
        + (f"AND c.status NOT IN ({marks}) " if done else "")
        + "AND c.id NOT IN (SELECT card_id FROM package_cards WHERE package_id <> %s) ORDER BY c.id DESC",
        done + (package_id or 0,),
    )
    part_rows = db.query(
        f"SELECT {_PART_COLS} FROM {_PART_FROM} WHERE d.is_draft = 0 AND p.part_type = 'gpu' "
        + (f"AND p.status NOT IN ({marks}) " if done else "")
        + "AND p.id NOT IN (SELECT part_id FROM package_parts WHERE package_id <> %s) "
        "ORDER BY p.device_id DESC, p.sort_order, p.id",
        done + (package_id or 0,),
    )
    return {"items": _card_items(card_rows, "card", prices) + _card_items(part_rows, "part", prices)}


# ── 写 ──────────────────────────────────────────────────────────────────── #

def _check_cards(card_ids: List[int], package_id: Optional[int]) -> List[int]:
    """去重（保持顺序）、校验存在、校验没装在别的包裹里。草稿也拦掉：候选里本来就没有它，
    能传上来说明页面停在了过期数据上。"""
    ids = list(dict.fromkeys(card_ids))
    if not ids:
        return ids
    marks = ", ".join(["%s"] * len(ids))
    found = {int(r["id"]) for r in db.query(
        f"SELECT id FROM cards WHERE is_draft = 0 AND id IN ({marks})", ids)}
    missing = [i for i in ids if i not in found]
    if missing:
        raise HTTPException(status_code=400, detail=f"有 {len(missing)} 张卡已不存在，请刷新后重选")
    taken = db.query(
        "SELECT c.mgmt_no, p.package_no FROM package_cards pc "
        "JOIN cards c ON c.id = pc.card_id JOIN packages p ON p.id = pc.package_id "
        f"WHERE pc.card_id IN ({marks}) AND pc.package_id <> %s",
        ids + [package_id or 0],
    )
    if taken:
        detail = "、".join(f"{r['mgmt_no']}（{r['package_no']}）" for r in taken)
        raise HTTPException(status_code=400, detail=f"这些卡已经在别的包裹里：{detail}，先从原包裹移出")
    return ids


def _check_parts(part_ids: List[int], package_id: Optional[int]) -> List[int]:
    """同 _check_cards，对象换成整机里的显卡部件。草稿整机的部件、非显卡部件一样拦掉。"""
    ids = list(dict.fromkeys(part_ids))
    if not ids:
        return ids
    marks = ", ".join(["%s"] * len(ids))
    found = {int(r["id"]) for r in db.query(
        f"SELECT p.id FROM {_PART_FROM} WHERE d.is_draft = 0 AND p.part_type = 'gpu' AND p.id IN ({marks})", ids)}
    missing = [i for i in ids if i not in found]
    if missing:
        raise HTTPException(status_code=400, detail=f"有 {len(missing)} 张整机显卡已不存在，请刷新后重选")
    taken = db.query(
        "SELECT d.mgmt_no, p.model, pk.package_no FROM package_parts pp "
        f"JOIN {_PART_FROM} ON p.id = pp.part_id JOIN packages pk ON pk.id = pp.package_id "
        f"WHERE pp.part_id IN ({marks}) AND pp.package_id <> %s",
        ids + [package_id or 0],
    )
    if taken:
        detail = "、".join(f"{r['mgmt_no']} {r['model'] or ''}".strip() + f"（{r['package_no']}）" for r in taken)
        raise HTTPException(status_code=400, detail=f"这些整机显卡已经在别的包裹里：{detail}，先从原包裹移出")
    return ids


# 两种卡各自的关联表、外键列、货表。表名列名只来自这里，不经用户输入
_LINKS = {
    "card": ("package_cards", "card_id", "cards"),
    "part": ("package_parts", "part_id", "device_parts"),
}


def _package_stage(tracking_no: Optional[str]) -> str:
    """包裹走到哪一步，里面的货就该在哪一档：有单号 → 已寄出（也就是「已发出」，回款对账只算这种），
    否则已打包。"""
    return "shipped" if tracking_no else "packed"


def _sync_links(cur, kind: str, package_id: int, ids: List[int], stage: str, note: str) -> int:
    """把包裹的关联改成 ``ids``，并按包裹推进 / 退回货的状态（规则见模块文档），返回改了几件的状态。

    按货 id 增量写而不是先删后插：关联行上记着 ``prev_status``，删了重插就丢了，
    移出包裹时退不回去。"""
    link, fk, table = _LINKS[kind]
    cur.execute(f"SELECT {fk}, prev_status FROM {link} WHERE package_id = %s", (package_id,))
    existing = {int(r[fk]): r["prev_status"] for r in cur.fetchall()}
    removed = [i for i in existing if i not in ids]
    involved = ids + removed
    status: Dict[int, str] = {}
    if involved:
        cur.execute(f"SELECT id, status FROM {table} WHERE id IN ({', '.join(['%s'] * len(involved))})", involved)
        status = {int(r["id"]): r["status"] for r in cur.fetchall()}

    changes: List[Tuple[int, str, str]] = []
    for item_id in removed:
        prev, now = existing[item_id], status.get(item_id)
        # 只退包裹推上去的那几档；人在详情里另改过的状态不动
        if prev and now in _PACKED_STATUSES and prev != now:
            changes.append((item_id, now, prev))
        cur.execute(f"DELETE FROM {link} WHERE package_id = %s AND {fk} = %s", (package_id, item_id))

    for order, item_id in enumerate(ids):
        now = status[item_id]
        if item_id in existing:
            prev = existing[item_id]
            cur.execute(f"UPDATE {link} SET sort_order = %s WHERE package_id = %s AND {fk} = %s",
                        (order, package_id, item_id))
        else:
            prev = now
            cur.execute(f"INSERT INTO {link} (package_id, {fk}, prev_status, sort_order) VALUES (%s, %s, %s, %s)",
                        (package_id, item_id, prev, order))
        # 跟着包裹走（删了单号会退回已打包），但不低于装箱前的状态；已打款的永远不动。
        # 没记 prev_status 的是这一列出现之前装的箱，装箱前是什么状态无从知道，只能以现状为下限
        floor = prev if prev is not None else now
        target = stage
        if now == "paid":
            target = now
        elif floor in _PACKED_STATUSES and _PACKED_STATUSES.index(floor) > _PACKED_STATUSES.index(stage):
            target = floor
        if target != now:
            changes.append((item_id, now, target))

    for item_id, from_status, to_status in changes:
        cur.execute(f"UPDATE {table} SET status = %s WHERE id = %s", (to_status, item_id))
        # 部件没有自己的状态日志（device_status_logs 记的是整机）
        if kind == "card":
            cur.execute(
                "INSERT INTO card_status_logs (card_id, from_status, to_status, note) VALUES (%s, %s, %s, %s)",
                (item_id, from_status, to_status, note[:500]),
            )
    return len(changes)


def resync_statuses() -> int:
    """按每个包裹当前的单号，把里面货的状态全部对一遍，返回改了几件。

    状态只在保存包裹时推进，规则变了（比如加了「已打包」）或者包裹先于这条规则就存在时，
    没有哪一次保存会替它们改过来。结果幂等，所以每次启动都跑（schema._sync_package_statuses）。"""
    total = 0
    with db.transaction() as cur:
        cur.execute("SELECT id, package_no, tracking_no FROM packages")
        for pkg in cur.fetchall():
            stage = _package_stage(pkg["tracking_no"])
            for kind, (link, fk, _table) in _LINKS.items():
                cur.execute(f"SELECT {fk} FROM {link} WHERE package_id = %s ORDER BY sort_order, id", (pkg["id"],))
                ids = [int(r[fk]) for r in cur.fetchall()]
                total += _sync_links(cur, kind, int(pkg["id"]), ids, stage, f"包裹 {pkg['package_no']}")
    return total


def _price_changes(wanted: Dict[str, List[int]], prices: Dict[str, float],
                   pack_date: Optional[dt.date]) -> List[Dict[str, Any]]:
    """包裹弹窗里填的售价，哪些要写回货上。

    和货上现有售价（折成人民币）一样的跳过：弹窗回传的是整份表单，日元卖掉的卡没人动它，
    回传的也是折算后的数，照写就把它改成了人民币售价。没有出售日期的按打包日期补上，
    出售汇率空着的顺手按那天取一个（人民币售价折算用不到它，但页面上的日元换算要用）。
    汇率要打网络，所以在事务之外算好。"""
    out: List[Dict[str, Any]] = []
    for kind, ids in wanted.items():
        priced = [i for i in ids if prices.get(f"{kind}-{i}") is not None]
        if not priced:
            continue
        _link, _fk, table = _LINKS[kind]
        rows = db.query(
            f"SELECT * FROM {table} WHERE id IN ({', '.join(['%s'] * len(priced))})", priced)
        for row in rows:
            amount = Decimal(str(prices[f"{kind}-{row['id']}"])).quantize(Decimal("0.01"))
            current = cards._to_cny(row.get("sale_amount"), row.get("sale_currency"), row.get("sale_fx_rate"))
            if current is not None and abs(current - amount) < Decimal("0.005"):
                continue
            sale_date = row.get("sale_date") or pack_date or dt.date.today()
            rate, rate_date = row.get("sale_fx_rate"), row.get("sale_fx_date")
            if rate is None:
                try:
                    fx = get_rate(sale_date)
                    rate, rate_date = fx["rate"], fx["rate_date"]
                except FxError as exc:
                    log.warning("包裹回写售价：%s 汇率获取失败：%s", sale_date, exc)
            out.append({"kind": kind, "id": int(row["id"]), "device_id": row.get("device_id"),
                        "amount": amount, "sale_date": sale_date, "rate": rate, "rate_date": rate_date})
    return out


def _check_sealed(package_id: int, wanted: Dict[str, List[int]], tracking_no: Optional[str]) -> None:
    """寄出了的包裹不许加减里面的卡：东西已经交给快递了，这时候改「装了什么」只会让包裹、
    回款对账和实际寄出去的对不上。这一次同时清空了单号（退回已打包）的放行——那就是撤回寄出。
    售价不在此列：寄出后才谈定价格的常见，照样能改。"""
    if not tracking_no or not db.query_scalar("SELECT tracking_no FROM packages WHERE id = %s", (package_id,)):
        return
    for kind, ids in wanted.items():
        link, fk, _table = _LINKS[kind]
        current = {int(r[fk]) for r in db.query(f"SELECT {fk} FROM {link} WHERE package_id = %s", (package_id,))}
        if set(ids) != current:
            raise HTTPException(status_code=400, detail="包裹已经寄出，不能再加减里面的显卡；要改先清空快递单号退回已打包")


def _write(package_id: Optional[int], payload: PackagePayload) -> int:
    card_ids = _check_cards(payload.card_ids, package_id)
    if package_id is not None and "part_ids" not in payload.model_fields_set:
        part_ids = [int(r["part_id"]) for r in db.query(
            "SELECT part_id FROM package_parts WHERE package_id = %s ORDER BY sort_order, id", (package_id,))]
    else:
        part_ids = _check_parts(payload.part_ids, package_id)
    wanted = {"card": card_ids, "part": part_ids}
    if package_id is not None:
        _check_sealed(package_id, wanted, payload.tracking_no)
    price_writes = _price_changes(wanted, payload.prices, payload.pack_date)
    package_no = (next_package_no() if package_id is None else
                  db.query_scalar("SELECT package_no FROM packages WHERE id = %s", (package_id,)))
    buyer_id = payload.buyer_id
    if package_id is not None and "buyer_id" not in payload.model_fields_set:
        buyer_id = db.query_scalar("SELECT buyer_id FROM packages WHERE id = %s", (package_id,))
    contents = payload.contents
    if package_id is not None and "contents" not in payload.model_fields_set:
        contents = db.query_scalar("SELECT contents FROM packages WHERE id = %s", (package_id,))
    values = (buyer_id, payload.tracking_no, payload.pack_date, payload.value_cny, contents,
              payload.note)
    try:
        with db.transaction() as cur:
            if package_id is None:
                cur.execute(
                    "INSERT INTO packages (package_no, buyer_id, tracking_no, pack_date, value_cny, contents, note) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (package_no,) + values,
                )
                package_id = int(cur.lastrowid)
            else:
                cur.execute(
                    "UPDATE packages SET buyer_id = %s, tracking_no = %s, pack_date = %s, value_cny = %s, contents = %s, "
                    "note = %s WHERE id = %s",
                    values + (package_id,),
                )
            for kind, ids in wanted.items():
                _sync_links(cur, kind, package_id, ids, _package_stage(payload.tracking_no), f"包裹 {package_no}")
            for w in price_writes:
                cur.execute(
                    f"UPDATE {_LINKS[w['kind']][2]} SET sale_amount = %s, sale_currency = 'CNY', sale_date = %s, "
                    "sale_fx_rate = %s, sale_fx_date = %s WHERE id = %s",
                    (w["amount"], w["sale_date"], w["rate"], w["rate_date"], w["id"]),
                )
    except pymysql.err.IntegrityError as exc:
        # 1062 = 撞了唯一键。包裹关联已去重，能撞的只有打包编号——两个人同时新建、取到了同一个号
        if exc.args and exc.args[0] == 1062:
            raise HTTPException(status_code=400, detail=f"打包编号 {package_no} 刚被占用，请再改一下任意字段重试")
        # 1452 = 外键指向的行不存在，这里只可能是买家刚被删掉
        if exc.args and exc.args[0] == 1452:
            raise HTTPException(status_code=400, detail="买家不存在，请刷新后重选")
        raise
    # 售价变了的货走一遍资金池同步：原来以日元卖掉的，回流注资得跟着撤掉
    for card_id in {w["id"] for w in price_writes if w["kind"] == "card"}:
        funds.sync_card_and_rebuild(card_id)
    for device_id in {int(w["device_id"]) for w in price_writes if w["kind"] == "part"}:
        funds.sync_device_and_rebuild(device_id)
    return package_id


@router.post("")
def create_package(payload: PackagePayload):
    return _get(_write(None, payload))


@router.put("/{package_id}")
def update_package(package_id: int, payload: PackagePayload):
    _get(package_id)
    return _get(_write(package_id, payload))


@router.delete("/{package_id}")
def delete_package(package_id: int):
    """删包裹与关联。里面的货按「移出包裹」退回装箱前的状态，售价不动。"""
    _get(package_id)
    package_no = db.query_scalar("SELECT package_no FROM packages WHERE id = %s", (package_id,))
    with db.transaction() as cur:
        for kind in _LINKS:
            _sync_links(cur, kind, package_id, [], "packed", f"删除包裹 {package_no}")
        cur.execute("DELETE FROM packages WHERE id = %s", (package_id,))
    return {"ok": True}
