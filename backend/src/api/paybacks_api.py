# -*- coding: utf-8 -*-
"""回款对账：买家、收款银行卡、回款流水，以及按买家滚出来的欠款余额。

**一个买家一本账**：寄给他的包裹是应收（金额 = 包裹价值）——只算已经发出的（填了快递单号），
还没发的包裹只在「已打包」标签页里，不进账；他打回来的钱是回款，
「累计应收 − 累计回款」就是他还欠着的。原来手记的表格就是这么记的——一行一个快递单号、
按型号写单价和数量，中间插一行「回款 25w」，再滚出剩余。这里把那张表按库里的数据现算出来，
**余额不落库**：有第二个地方存着就一定会和流水对不上（同资金池按人汇总的理由）。
没填买家的包裹与回款也记一本账（``buyer_id`` 为 NULL，页面上叫「未指定买家」）。

**应收取包裹价值**（``packages.value_cny``，可手改、线材之类也能算进去），没存价值的老包裹
退回按卡合计——与包裹列表上显示的是同一个数（前端 Packages 的 shownValue）。一个包裹
连这个数都算不出来时，含它的累计应收与之后的余额都是 None（页面显示「—」），并报出缺几个：
当 0 计入的话欠款会偏低，看着正常、实际少算了一个包裹的钱。

**回款只记流水、算余额**，不改卡的状态、不进资金池：一笔 25 万往往是好几个包裹混着结的，
替里面的卡改成已打款就成了猜。包裹本身也不记回款（``packages.paid_back`` 列只留不用），
欠多少全看余额。

**同一天里回款排在包裹前面**：照原来表格的习惯，当天先记「回款前欠多少、回了多少」，
再记当天寄出的包裹。这只影响中间几行的余额怎么滚，最后的欠款一样。

买家与银行卡被包裹或回款引用后删不掉（外键 RESTRICT），不再用的停用：下拉里不列，
历史照常显示。银行卡号存完整号码（回款时要整串报给买家），去掉空格与横杠后不许重复。
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import pymysql
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from src import cards, db
from src.api import packages_api
from src.auth import require_auth
from src.cards import _iso

router = APIRouter(tags=["paybacks"], dependencies=[Depends(require_auth)])


def _blank_to_none(v: Optional[str]) -> Optional[str]:
    if isinstance(v, str):
        v = v.strip()
    return v or None


def _integrity(exc: pymysql.err.IntegrityError, duplicate: str) -> HTTPException:
    """把撞唯一键 / 外键的错误翻成人话；不认识的原样抛。"""
    code = exc.args[0] if exc.args else None
    if code == 1062:
        return HTTPException(status_code=400, detail=duplicate)
    if code == 1452:
        return HTTPException(status_code=400, detail="选的买家或银行卡已不存在，请刷新后重选")
    raise exc


# ── 买家 ────────────────────────────────────────────────────────────────── #

class BuyerPayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    note: Optional[str] = Field(default=None, max_length=255)
    is_active: bool = True

    @field_validator("name", "note")
    @classmethod
    def _strip(cls, v: Optional[str]) -> Optional[str]:
        return _blank_to_none(v)


def _buyer_out(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "note": row.get("note"),
        "is_active": bool(row.get("is_active")),
        "package_count": int(row.get("package_count") or 0),
        "payback_count": int(row.get("payback_count") or 0),
    }


_BUYER_SQL = (
    "SELECT b.*, "
    "(SELECT COUNT(*) FROM packages p WHERE p.buyer_id = b.id) AS package_count, "
    "(SELECT COUNT(*) FROM paybacks r WHERE r.buyer_id = b.id) AS payback_count "
    "FROM buyers b"
)


def _get_buyer(buyer_id: int) -> Dict[str, Any]:
    row = db.query_one(f"{_BUYER_SQL} WHERE b.id = %s", (buyer_id,))
    if not row:
        raise HTTPException(status_code=404, detail="买家不存在")
    return _buyer_out(row)


@router.get("/buyers")
def list_buyers():
    """全部买家（含停用的：历史包裹上要靠它显示名字），启用的在前。"""
    return {"items": [_buyer_out(r) for r in db.query(f"{_BUYER_SQL} ORDER BY b.is_active DESC, b.id")]}


@router.post("/buyers")
def create_buyer(payload: BuyerPayload):
    if not payload.name:
        raise HTTPException(status_code=400, detail="买家名字不能为空")
    try:
        new_id = db.insert("INSERT INTO buyers (name, note, is_active) VALUES (%s, %s, %s)",
                           (payload.name, payload.note, int(payload.is_active)))
    except pymysql.err.IntegrityError as exc:
        raise _integrity(exc, f"买家「{payload.name}」已经存在")
    return _get_buyer(new_id)


@router.put("/buyers/{buyer_id}")
def update_buyer(buyer_id: int, payload: BuyerPayload):
    """买家的名字可以改：包裹和回款上存的是 id，不像品牌型号那样存名字。"""
    _get_buyer(buyer_id)
    if not payload.name:
        raise HTTPException(status_code=400, detail="买家名字不能为空")
    try:
        db.execute("UPDATE buyers SET name = %s, note = %s, is_active = %s WHERE id = %s",
                   (payload.name, payload.note, int(payload.is_active), buyer_id))
    except pymysql.err.IntegrityError as exc:
        raise _integrity(exc, f"买家「{payload.name}」已经存在")
    return _get_buyer(buyer_id)


@router.delete("/buyers/{buyer_id}")
def delete_buyer(buyer_id: int):
    buyer = _get_buyer(buyer_id)
    if buyer["package_count"] or buyer["payback_count"]:
        raise HTTPException(
            status_code=400,
            detail=f"名下有 {buyer['package_count']} 个包裹、{buyer['payback_count']} 笔回款，删不掉，不再往来的请停用")
    db.execute("DELETE FROM buyers WHERE id = %s", (buyer_id,))
    return {"ok": True}


# ── 收款银行卡 ──────────────────────────────────────────────────────────── #

class BankCardPayload(BaseModel):
    bank: str = Field(min_length=1, max_length=64)
    holder: Optional[str] = Field(default=None, max_length=64)
    card_no: str = Field(min_length=1, max_length=48)
    note: Optional[str] = Field(default=None, max_length=255)
    is_active: bool = True

    @field_validator("bank", "holder", "note")
    @classmethod
    def _strip(cls, v: Optional[str]) -> Optional[str]:
        return _blank_to_none(v)

    @field_validator("card_no")
    @classmethod
    def _compact(cls, v: str) -> str:
        # 卡号常按四位一组抄，带着空格或横杠；存的时候去掉，同一张卡才查得出重复
        v = re.sub(r"[\s\-]", "", v or "")
        if not v:
            raise ValueError("卡号不能为空")
        if len(v) > 32:
            raise ValueError("卡号太长")
        return v


def _bank_card_label(row: Dict[str, Any]) -> str:
    """下拉与流水里显示的短名：开户行 + 尾号 + 户名。"""
    parts = [row["bank"], f"尾号{row['card_no'][-4:]}"]
    if row.get("holder"):
        parts.append(row["holder"])
    return " · ".join(parts)


def _bank_card_out(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "bank": row["bank"],
        "holder": row.get("holder"),
        "card_no": row["card_no"],
        "label": _bank_card_label(row),
        "note": row.get("note"),
        "is_active": bool(row.get("is_active")),
        "payback_count": int(row.get("payback_count") or 0),
        "received": cards._round(cards._dec(row.get("received")) or Decimal("0")),
        "last_pay_date": _iso(row.get("last_pay_date")),
    }


_BANK_CARD_SQL = (
    "SELECT c.*, s.payback_count, s.received, s.last_pay_date FROM bank_cards c "
    "LEFT JOIN (SELECT bank_card_id, COUNT(*) AS payback_count, SUM(amount_cny) AS received, "
    "MAX(pay_date) AS last_pay_date FROM paybacks GROUP BY bank_card_id) s ON s.bank_card_id = c.id"
)


def _get_bank_card(card_id: int) -> Dict[str, Any]:
    row = db.query_one(f"{_BANK_CARD_SQL} WHERE c.id = %s", (card_id,))
    if not row:
        raise HTTPException(status_code=404, detail="银行卡不存在")
    return _bank_card_out(row)


@router.get("/bank-cards")
def list_bank_cards():
    """全部银行卡与各自收到的回款合计，启用的在前。"""
    return {"items": [_bank_card_out(r) for r in db.query(f"{_BANK_CARD_SQL} ORDER BY c.is_active DESC, c.id")]}


@router.post("/bank-cards")
def create_bank_card(payload: BankCardPayload):
    try:
        new_id = db.insert(
            "INSERT INTO bank_cards (bank, holder, card_no, note, is_active) VALUES (%s, %s, %s, %s, %s)",
            (payload.bank, payload.holder, payload.card_no, payload.note, int(payload.is_active)))
    except pymysql.err.IntegrityError as exc:
        raise _integrity(exc, "这张卡已经登记过了")
    return _get_bank_card(new_id)


@router.put("/bank-cards/{card_id}")
def update_bank_card(card_id: int, payload: BankCardPayload):
    _get_bank_card(card_id)
    try:
        db.execute(
            "UPDATE bank_cards SET bank = %s, holder = %s, card_no = %s, note = %s, is_active = %s WHERE id = %s",
            (payload.bank, payload.holder, payload.card_no, payload.note, int(payload.is_active), card_id))
    except pymysql.err.IntegrityError as exc:
        raise _integrity(exc, "这张卡已经登记过了")
    return _get_bank_card(card_id)


@router.delete("/bank-cards/{card_id}")
def delete_bank_card(card_id: int):
    card = _get_bank_card(card_id)
    if card["payback_count"]:
        raise HTTPException(status_code=400,
                            detail=f"已经收过 {card['payback_count']} 笔回款，删不掉，不再用的请停用")
    db.execute("DELETE FROM bank_cards WHERE id = %s", (card_id,))
    return {"ok": True}


# ── 回款 ────────────────────────────────────────────────────────────────── #

class PaybackPayload(BaseModel):
    buyer_id: Optional[int] = None
    bank_card_id: Optional[int] = None
    pay_date: dt.date
    amount_cny: float = Field(gt=0)
    note: Optional[str] = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def _strip(cls, v: Optional[str]) -> Optional[str]:
        return _blank_to_none(v)


def _payback_exists(payback_id: int) -> None:
    if not db.query_scalar("SELECT id FROM paybacks WHERE id = %s", (payback_id,)):
        raise HTTPException(status_code=404, detail="回款记录不存在")


def _write_payback(payback_id: Optional[int], payload: PaybackPayload) -> int:
    values = (payload.buyer_id, payload.bank_card_id, payload.pay_date, payload.amount_cny, payload.note)
    try:
        if payback_id is None:
            return db.insert(
                "INSERT INTO paybacks (buyer_id, bank_card_id, pay_date, amount_cny, note) VALUES (%s, %s, %s, %s, %s)",
                values)
        db.execute(
            "UPDATE paybacks SET buyer_id = %s, bank_card_id = %s, pay_date = %s, amount_cny = %s, note = %s WHERE id = %s",
            values + (payback_id,))
        return payback_id
    except pymysql.err.IntegrityError as exc:
        raise _integrity(exc, "回款记录重复")


@router.post("/paybacks")
def create_payback(payload: PaybackPayload):
    """写完页面整本账重拉一次（余额要重滚），所以这里只回 id。"""
    return {"id": _write_payback(None, payload)}


@router.put("/paybacks/{payback_id}")
def update_payback(payback_id: int, payload: PaybackPayload):
    _payback_exists(payback_id)
    return {"id": _write_payback(payback_id, payload)}


@router.delete("/paybacks/{payback_id}")
def delete_payback(payback_id: int):
    if not db.execute("DELETE FROM paybacks WHERE id = %s", (payback_id,)):
        raise HTTPException(status_code=404, detail="回款记录不存在")
    return {"ok": True}


# ── 对账 ────────────────────────────────────────────────────────────────── #

def _package_amount(row: Dict[str, Any], items: List[Dict[str, Any]]) -> Tuple[Optional[Decimal], Optional[str]]:
    """包裹的应收与来历：``stored`` 存着的价值 / ``cards`` 没存价值、按卡合计。口径同包裹列表。"""
    stored = cards._dec(row.get("value_cny"))
    if stored is not None:
        return stored, "stored"
    known = [Decimal(str(c["value"])) for c in items if c.get("value") is not None]
    return (sum(known, Decimal("0")), "cards") if known else (None, None)


def _model_groups(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按型号合并成「单价 × 数量」，对应原来表格里每个型号的那两列。同一型号单价不一样时
    ``unit_price`` 为 None、``prices`` 列出各价，不取平均——平均价不是任何一张卡的卖价。"""
    groups: Dict[str, Dict[str, Any]] = {}
    for c in items:
        key = (c.get("model") or "").strip()
        g = groups.setdefault(key, {"model": key or None, "qty": 0, "values": []})
        g["qty"] += 1
        g["values"].append(c.get("value"))
    out = []
    for g in groups.values():
        known = sorted({v for v in g["values"] if v is not None})
        uniform = len(known) == 1 and None not in g["values"]
        out.append({
            "model": g["model"],
            "qty": g["qty"],
            "unit_price": known[0] if uniform else None,
            "prices": known,
            "missing": sum(1 for v in g["values"] if v is None),
        })
    return out


@router.get("/ledger")
def ledger():
    """每个买家的汇总 + 全部流水（新的在前，行上带按各自买家滚出来的余额）。
    量不大（一个包裹一行），一次全给，切买家在前端做。
    只算已经发出的包裹（口径同里面货的状态，packages_api._package_stage）：还在手上的包裹
    随时可能加卡减卡，记成应收就是让人对着一个还会变的数要钱。"""
    pkg_rows = [r for r in db.query("SELECT * FROM packages")
                if packages_api._package_stage(r.get("tracking_no")) != "packed"]
    card_map = packages_api._load_cards([int(r["id"]) for r in pkg_rows])
    pay_rows = db.query("SELECT * FROM paybacks")
    bank_labels = {int(r["id"]): _bank_card_label(r) for r in db.query("SELECT * FROM bank_cards")}

    events: List[Tuple[Tuple[Any, ...], Dict[str, Any]]] = []
    for r in pkg_rows:
        items = card_map.get(int(r["id"]), [])
        amount, source = _package_amount(r, items)
        # 没填打包日期的按建档日期排，页面上标出来
        day = r.get("pack_date") or r["created_at"].date()
        events.append(((day, 1, int(r["id"])), {
            "type": "package",
            "id": r["id"],
            "buyer_id": r.get("buyer_id"),
            "date": _iso(day),
            "date_missing": r.get("pack_date") is None,
            "package_no": r["package_no"],
            "tracking_no": r.get("tracking_no"),
            "contents": r.get("contents"),
            "note": r.get("note"),
            "card_count": len(items),
            "models": _model_groups(items),
            "amount": amount,
            "amount_source": source,
        }))
    for r in pay_rows:
        card_id = r.get("bank_card_id")
        events.append(((r["pay_date"], 0, int(r["id"])), {
            "type": "payback",
            "id": r["id"],
            "buyer_id": r.get("buyer_id"),
            "bank_card_id": card_id,
            "bank_card": bank_labels.get(int(card_id)) if card_id else None,
            "date": _iso(r["pay_date"]),
            "note": r.get("note"),
            "amount": cards._dec(r["amount_cny"]),
        }))
    events.sort(key=lambda e: e[0])

    # 按买家滚余额。算不出应收的包裹出现之后，这个买家的余额就是 None，直到最后
    books: Dict[Optional[int], Dict[str, Any]] = {}
    for _key, e in events:
        book = books.setdefault(e["buyer_id"], {
            "shipped": Decimal("0"), "paid": Decimal("0"), "unpriced": 0,
            "package_count": 0, "payback_count": 0, "last_pack_date": None, "last_pay_date": None,
        })
        before = None if book["unpriced"] else book["shipped"] - book["paid"]
        if e["type"] == "package":
            book["package_count"] += 1
            book["last_pack_date"] = e["date"]
            if e["amount"] is None:
                book["unpriced"] += 1
            else:
                book["shipped"] += e["amount"]
        else:
            book["payback_count"] += 1
            book["last_pay_date"] = e["date"]
            book["paid"] += e["amount"]
        e["balance_before"] = cards._round(before)
        e["balance"] = None if book["unpriced"] else cards._round(book["shipped"] - book["paid"])
        e["amount"] = cards._round(e["amount"])

    def summary(buyer_id: Optional[int], row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        book = books.get(buyer_id) or {
            "shipped": Decimal("0"), "paid": Decimal("0"), "unpriced": 0,
            "package_count": 0, "payback_count": 0, "last_pack_date": None, "last_pay_date": None,
        }
        complete = not book["unpriced"]
        return {
            "id": buyer_id,
            "name": row["name"] if row else None,
            "is_active": bool(row["is_active"]) if row else True,
            "shipped": cards._round(book["shipped"]) if complete else None,
            "paid": cards._round(book["paid"]),
            "balance": cards._round(book["shipped"] - book["paid"]) if complete else None,
            "unpriced": book["unpriced"],
            "package_count": book["package_count"],
            "payback_count": book["payback_count"],
            "last_pack_date": book["last_pack_date"],
            "last_pay_date": book["last_pay_date"],
        }

    buyers = [summary(int(r["id"]), r) for r in db.query("SELECT * FROM buyers ORDER BY is_active DESC, id")]
    # 停用且一笔往来都没有的买家不占位
    buyers = [b for b in buyers if b["is_active"] or b["package_count"] or b["payback_count"]]
    if None in books:
        buyers.append(summary(None, None))
    return {"buyers": buyers, "entries": [e for _k, e in reversed(events)]}
