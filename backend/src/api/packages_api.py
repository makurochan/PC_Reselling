# -*- coding: utf-8 -*-
"""包裹打包：一个打包编号一行，记下装了哪几张显卡、快递单号、这个包裹的钱回来没有。

**内容物品分两半**：显卡挂在 ``package_cards`` 上，库里没有的（线材、转接头、赠品）写进
``contents`` 自由文本。显卡不做成自由文本，是因为「这张 4090 是哪个包裹寄出去的」得能
从卡反查、能点进详情，删卡时关联也能自动摘掉。

**快递单号可空**：先打包、交给快递之后才拿到单号是常态，打包编号才是一个包裹的身份。
单号不设唯一：拆单、补寄时不同包裹共用一个单号的情况见过。

**回款只是包裹上的一个标记**，不改卡的状态、不碰金额与资金池：一个包裹里可能装着几张
卖给不同人的卡，「已打款」是每张卡自己的状态，由人在详情里各自推进。在这里替它们改状态，
等于把「这个包裹回款了」偷换成「里面每一张都收到钱了」。

**价值**是包裹上存的一个人民币数，不是现算的：选卡时前端按每张卡的参考价值合计自动填入，
人可以再改（报关、保价填的往往不是卖价），存的就是最后那个数。每张卡的参考价值由
``_card_value`` 给：卖了的用实际售价（按出售汇率折人民币），没卖的用型号的预计售价
（src.catalog），两样都没有就是 None——前端合计时报出缺几张，不当 0 悄悄算进去。

**一张卡只能在一个包裹里**：已经装进别的包裹的卡不出现在候选里，保存时也再拦一道
（两个弹窗同时开着时候选可能是旧的）。要换包裹，先从原来那个包裹里移出来。

**买家**（``buyer_id``）决定这个包裹记在哪本回款账上（见 api/paybacks_api.py）。请求体里没带
这个字段时保留原值而不是清空：升级前还开着的旧页面保存一次，不该把包裹从买家的账上摘掉。

关联整体提交、先删后插：这些行上没有挂任何东西，行 id 换了无所谓（与部件不同，
见 devices_api._write_parts）。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional, Tuple

import pymysql
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from src import cards, catalog, db
from src.auth import require_auth
from src.cards import _iso

router = APIRouter(prefix="/packages", tags=["packages"], dependencies=[Depends(require_auth)])

# 候选默认不列流程已经走完的卡（cards.DONE_STATUSES）。
# 「显示全部」时照样能选到——补录老包裹时要用
_DONE_STATUSES = tuple(sorted(cards.DONE_STATUSES))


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
    # 留空 = 保存时按年自动编号；新建弹窗预填的那个只是预览，见 /packages/next-no
    package_no: Optional[str] = Field(default=None, max_length=32)
    buyer_id: Optional[int] = None
    tracking_no: Optional[str] = Field(default=None, max_length=64)
    pack_date: Optional[dt.date] = None
    value_cny: Optional[float] = Field(default=None, ge=0)
    card_ids: List[int] = Field(default_factory=list)
    contents: Optional[str] = Field(default=None, max_length=1000)
    paid_back: bool = False
    note: Optional[str] = Field(default=None, max_length=500)

    @field_validator("package_no", "tracking_no", "contents", "note")
    @classmethod
    def _strip(cls, v: Optional[str]) -> Optional[str]:
        return _blank_to_none(v)


# ── 读 ──────────────────────────────────────────────────────────────────── #

_CARD_COLS = "c.id, c.mgmt_no, c.brand, c.model, c.status, c.sale_amount, c.sale_currency, c.sale_fx_rate"


def _card_value(row: Dict[str, Any], prices: catalog.PriceMap) -> Tuple[Optional[float], Optional[str]]:
    """一张卡的参考价值（人民币）与它的来历：``actual`` 实际售价 / ``expected`` 预计售价。
    填了售价却折不出人民币（缺出售汇率）时不退回预计价：那张卡已经卖了，拿预计价顶上
    会让人以为这是它的卖价。"""
    if cards._dec(row.get("sale_amount")) is not None:
        actual = cards._to_cny(row["sale_amount"], row.get("sale_currency"), row.get("sale_fx_rate"))
        return (cards._round(actual), "actual") if actual is not None else (None, None)
    expected = catalog.lookup(prices, "gpu", row.get("model"))
    return (cards._round(expected), "expected") if expected is not None else (None, None)


def _covers(card_ids: List[int]) -> Dict[int, str]:
    """每张卡的封面图地址，一次 IN 查询。排序与 cards.load_media 一致，取到的就是
    前端 format.firstImage 在详情里认的那一张。"""
    if not card_ids:
        return {}
    out: Dict[int, str] = {}
    for r in db.query(
        "SELECT card_id, public_url FROM card_media WHERE kind = 'image' "
        f"AND card_id IN ({', '.join(['%s'] * len(card_ids))}) ORDER BY card_id, category, sort_order, id",
        card_ids,
    ):
        out.setdefault(int(r["card_id"]), r["public_url"])
    return out


def _card_items(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """包裹里的卡与候选共用的形状。弹窗里已选的卡画成带封面的卡片，所以候选也得带封面。"""
    prices = catalog.price_map()
    covers = _covers(list({int(r["id"]) for r in rows}))
    out = []
    for row in rows:
        value, value_kind = _card_value(row, prices)
        out.append({
            "id": row["id"],
            "mgmt_no": row["mgmt_no"],
            "brand": row.get("brand"),
            "model": row.get("model"),
            "status": row["status"],
            "cover": covers.get(int(row["id"])),
            "value": value,
            "value_kind": value_kind,
        })
    return out


def _load_cards(package_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """一次 IN 查询取完这批包裹各装了哪些卡，再按包裹分组。"""
    if not package_ids:
        return {}
    rows = db.query(
        f"SELECT pc.package_id, {_CARD_COLS} "
        "FROM package_cards pc JOIN cards c ON c.id = pc.card_id "
        f"WHERE pc.package_id IN ({', '.join(['%s'] * len(package_ids))}) "
        "ORDER BY pc.package_id, pc.sort_order, pc.id",
        package_ids,
    )
    out: Dict[int, List[Dict[str, Any]]] = {}
    for r, item in zip(rows, _card_items(rows)):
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
        "paid_back": bool(row.get("paid_back")),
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
    """「装哪几张卡」下拉的候选，新录的在前。已经在别的包裹里的卡不列（见模块文档）。
    当前包裹已选的卡由前端并进候选，所以编辑时已选的卡被状态过滤掉也不会从下拉里消失。"""
    done = () if all_cards else _DONE_STATUSES
    done_sql = f"AND c.status NOT IN ({', '.join(['%s'] * len(done))})" if done else ""
    rows = db.query(
        f"SELECT {_CARD_COLS} FROM cards c WHERE c.is_draft = 0 {done_sql} "
        "AND c.id NOT IN (SELECT card_id FROM package_cards WHERE package_id <> %s) ORDER BY c.id DESC",
        done + (package_id or 0,),
    )
    return {"items": _card_items(rows)}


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


def _write(package_id: Optional[int], payload: PackagePayload) -> int:
    card_ids = _check_cards(payload.card_ids, package_id)
    package_no = payload.package_no or next_package_no()
    buyer_id = payload.buyer_id
    if package_id is not None and "buyer_id" not in payload.model_fields_set:
        buyer_id = db.query_scalar("SELECT buyer_id FROM packages WHERE id = %s", (package_id,))
    values = (package_no, buyer_id, payload.tracking_no, payload.pack_date, payload.value_cny, payload.contents,
              int(payload.paid_back), payload.note)
    try:
        with db.transaction() as cur:
            if package_id is None:
                cur.execute(
                    "INSERT INTO packages (package_no, buyer_id, tracking_no, pack_date, value_cny, contents, paid_back, note) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    values,
                )
                package_id = int(cur.lastrowid)
            else:
                cur.execute(
                    "UPDATE packages SET package_no = %s, buyer_id = %s, tracking_no = %s, pack_date = %s, value_cny = %s, contents = %s, "
                    "paid_back = %s, note = %s WHERE id = %s",
                    values + (package_id,),
                )
                cur.execute("DELETE FROM package_cards WHERE package_id = %s", (package_id,))
            for order, card_id in enumerate(card_ids):
                cur.execute(
                    "INSERT INTO package_cards (package_id, card_id, sort_order) VALUES (%s, %s, %s)",
                    (package_id, card_id, order),
                )
    except pymysql.err.IntegrityError as exc:
        # 1062 = 撞了唯一键。包裹关联已去重，能撞的只有打包编号
        if exc.args and exc.args[0] == 1062:
            raise HTTPException(status_code=400, detail=f"打包编号 {package_no} 已经存在")
        # 1452 = 外键指向的行不存在，这里只可能是买家刚被删掉
        if exc.args and exc.args[0] == 1452:
            raise HTTPException(status_code=400, detail="买家不存在，请刷新后重选")
        raise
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
    """只删包裹与关联，卡原样不动。"""
    if not db.execute("DELETE FROM packages WHERE id = %s", (package_id,)):
        raise HTTPException(status_code=404, detail="包裹不存在")
    return {"ok": True}
