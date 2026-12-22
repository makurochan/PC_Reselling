# -*- coding: utf-8 -*-
"""显卡的增删改查、状态流转、汇率刷新。"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator

from src import cards, catalog, db, funds, people, swaps
from src.auth import require_auth
from src.schema import CARD_STATUSES, CURRENCIES

log = logging.getLogger(__name__)

router = APIRouter(prefix="/cards", tags=["cards"], dependencies=[Depends(require_auth)])

# 允许写入的列 → 是否需要额外校验。顺序即 UPDATE 语句里的顺序。
_WRITABLE = [
    "brand", "model", "core_no", "serial_no",
    "source_platform", "seller", "item_url", "order_no",
    "purchase_date", "purchase_amount", "purchase_currency",
    "intl_shipping_amount", "intl_shipping_currency",
    "domestic_shipping_amount", "domestic_shipping_currency",
    "sale_date", "sale_amount", "sale_currency",
    "owner_id", "status", "note",
]


class CardPayload(BaseModel):
    """新增/编辑的请求体。所有字段可选——录卡是渐进的，买的时候只知道价格，
    测完才有序列号，卖掉才有售价，不该强制一次填全。"""

    brand: Optional[str] = Field(default=None, max_length=64)
    model: Optional[str] = Field(default=None, max_length=128)
    # 核心编号 = GPU 核心上的丝印，用来证明核心没被换过。以前这一栏是显存。
    core_no: Optional[str] = Field(default=None, max_length=32)
    serial_no: Optional[str] = Field(default=None, max_length=128)

    source_platform: Optional[str] = Field(default=None, max_length=32)
    seller: Optional[str] = Field(default=None, max_length=128)
    item_url: Optional[str] = Field(default=None, max_length=1024)
    order_no: Optional[str] = Field(default=None, max_length=128)

    purchase_date: Optional[dt.date] = None
    purchase_amount: Optional[float] = Field(default=None, ge=0)
    purchase_currency: str = "JPY"
    intl_shipping_amount: Optional[float] = Field(default=None, ge=0)
    intl_shipping_currency: str = "JPY"
    domestic_shipping_amount: Optional[float] = Field(default=None, ge=0)
    domestic_shipping_currency: str = "CNY"
    sale_date: Optional[dt.date] = None
    sale_amount: Optional[float] = Field(default=None, ge=0)
    sale_currency: str = "CNY"


    # 这张卡是谁的，**也是钱从谁的资金池里扣**（见 cards.uses_pool）。是用户系统里的
    # 一个人（users.id，见 src.people），不能现敲新名字——人要先在用户管理里建好。
    # 空 = 未指定，不进资金池，按购入日牌价折成本。
    owner_id: Optional[int] = Field(default=None, gt=0)

    status: str = "purchased"
    note: Optional[str] = None

    # 手工指定汇率：填了就用它，并置 fx_manual=1，之后自动刷新不再覆盖。
    # 口径是「100 日元 = ? 人民币」（约 4.32），上下界是防呆，理由见 funds_api.InjectionPayload。
    purchase_fx_rate: Optional[float] = Field(default=None, gt=0.5, lt=20)
    sale_fx_rate: Optional[float] = Field(default=None, gt=0.5, lt=20)

    @model_validator(mode="before")
    @classmethod
    def _reject_legacy(cls, data):
        return people.reject_legacy(data, "owner")

    @field_validator("purchase_currency", "intl_shipping_currency",
                     "domestic_shipping_currency", "sale_currency")
    @classmethod
    def _check_currency(cls, v: str) -> str:
        v = (v or "").upper().strip()
        if v not in CURRENCIES:
            raise ValueError(f"币种只能是 {' / '.join(CURRENCIES)}")
        return v

    @field_validator("status")
    @classmethod
    def _check_status(cls, v: str) -> str:
        v = (v or "purchased").strip()
        if v not in CARD_STATUSES:
            raise ValueError(f"未知状态：{v}")
        return v

    @field_validator("source_platform")
    @classmethod
    def _check_platform(cls, v: Optional[str]) -> Optional[str]:
        # 平台已经是用户自己维护的字典（source_platforms 表），这里不再对着固定清单校验。
        # 也不再 lower()：内置的三个是小写 key，用户起的名字可能带大小写和汉字，
        # 强行转小写会让它和字典里、以及筛选条件里的写法对不上。
        if not v:
            return None
        return v.strip() or None


class StatusPayload(BaseModel):
    status: str
    note: Optional[str] = Field(default=None, max_length=500)


def _clean(value: Any) -> Any:
    """空字符串统一存成 NULL。

    不这么做的话，「没填」会以两种形态存在库里（'' 和 NULL），之后每个查询都要写
    ``WHERE seller IS NOT NULL AND seller <> ''`` 才对，漏一个就出错。
    """
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _apply_fx(payload: CardPayload) -> Dict[str, Any]:
    """决定这张卡用什么汇率：手填优先，否则按日期自动取。"""
    manual = payload.purchase_fx_rate is not None or payload.sale_fx_rate is not None
    resolved = cards.resolve_fx(payload.purchase_date, payload.sale_date)
    warnings: List[str] = list(resolved["warnings"])

    purchase_rate = payload.purchase_fx_rate or resolved["purchase_fx_rate"]
    sale_rate = payload.sale_fx_rate or resolved["sale_fx_rate"]
    # 手填汇率没有「牌价日」可言，就用交易日本身，界面上不至于显示成空。
    purchase_fx_date = (payload.purchase_date if payload.purchase_fx_rate
                        else resolved["purchase_fx_date"])
    sale_fx_date = payload.sale_date if payload.sale_fx_rate else resolved["sale_fx_date"]

    return {
        "purchase_fx_rate": purchase_rate,
        "purchase_fx_date": purchase_fx_date,
        "sale_fx_rate": sale_rate,
        "sale_fx_date": sale_fx_date,
        "fx_manual": 1 if manual else 0,
        "warnings": warnings,
    }


def _list_filters(
    keyword: Optional[str],
    status: Optional[str],
    brand: Optional[str],
    source_platform: Optional[str],
    purchase_from: Optional[dt.date],
    purchase_to: Optional[dt.date],
) -> tuple[str, List[Any]]:
    """把列表筛选条件拼成 WHERE 子句。列表和顶部统计共用这一份，保证两者口径一致。"""
    # 草稿卡（点了新增刚建出来、还没填过任何东西的空卡）一律不算
    where: List[str] = ["is_draft = 0"]
    params: List[Any] = []
    if keyword:
        like = f"%{keyword.strip()}%"
        where.append(
            "(mgmt_no LIKE %s OR brand LIKE %s OR model LIKE %s "
            "OR serial_no LIKE %s OR seller LIKE %s OR order_no LIKE %s)"
        )
        params.extend([like] * 6)
    if status:
        # 支持 ?status=a,b,c 多选筛选
        values = [s.strip() for s in status.split(",") if s.strip() in CARD_STATUSES]
        if values:
            where.append(f"status IN ({', '.join(['%s'] * len(values))})")
            params.extend(values)
    if brand:
        where.append("brand = %s")
        params.append(brand.strip())
    if source_platform:
        where.append("source_platform = %s")
        params.append(source_platform.strip())
    if purchase_from:
        where.append("purchase_date >= %s")
        params.append(purchase_from)
    if purchase_to:
        where.append("purchase_date <= %s")
        params.append(purchase_to)
    return " WHERE " + " AND ".join(where), params


@router.get("/stats")
def stats(
    keyword: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    brand: Optional[str] = Query(default=None),
    source_platform: Optional[str] = Query(default=None),
    purchase_from: Optional[dt.date] = Query(default=None),
    purchase_to: Optional[dt.date] = Query(default=None),
):
    """顶部统计：对**当前筛选下的全部卡**（不只当前页）做汇总。

    金额一律在 Python 侧用 cards.compute_money 算，和详情/概览同一套规则（缺汇率不当 0）。
    """
    where_sql, params = _list_filters(keyword, status, brand, source_platform, purchase_from, purchase_to)
    rows = db.query(f"SELECT * FROM cards{where_sql}", params)

    cost_values, revenue_values, profit_values = [], [], []
    sold = 0
    incomplete = 0
    for row in rows:
        money = cards.compute_money(row)
        if money["incomplete"]:
            incomplete += 1
        cost_values.append(money["cost_total_cny"])
        if row["status"] in cards.SOLD_STATUSES or row.get("sale_amount") is not None:
            sold += 1
            revenue_values.append(money["sale_cny"])
            profit_values.append(money["profit_cny"])

    def _sum(vals):
        return round(sum(v for v in vals if v is not None), 2)

    total_revenue = _sum(revenue_values)
    total_profit = _sum(profit_values)
    return {
        "total": len(rows),
        "in_stock": len(rows) - sold,
        "sold": sold,
        "total_cost_cny": _sum(cost_values),
        "total_revenue_cny": total_revenue,
        "total_profit_cny": total_profit,
        "avg_profit_cny": round(total_profit / sold, 2) if sold else None,
        "profit_margin": round(total_profit / total_revenue * 100, 2) if total_revenue else None,
        "incomplete": incomplete,
    }


@router.get("")
def list_cards(
    keyword: Optional[str] = Query(default=None, description="型号/品牌/序列号/编号/卖家 模糊匹配"),
    status: Optional[str] = Query(default=None),
    brand: Optional[str] = Query(default=None),
    source_platform: Optional[str] = Query(default=None),
    purchase_from: Optional[dt.date] = Query(default=None),
    purchase_to: Optional[dt.date] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    sort_by: str = Query(default="created_at"),
    sort_dir: str = Query(default="desc"),
):
    where_sql, params = _list_filters(keyword, status, brand, source_platform, purchase_from, purchase_to)

    # 排序列走白名单。直接把 sort_by 拼进 SQL 是注入口子，而 ORDER BY 又没法用占位符。
    sort_whitelist = {
        "created_at", "updated_at", "purchase_date", "sale_date",
        "mgmt_no", "brand", "model", "purchase_amount", "sale_amount", "status",
    }
    order_col = sort_by if sort_by in sort_whitelist else "created_at"
    order_dir = "ASC" if str(sort_dir).lower() == "asc" else "DESC"

    total = int(db.query_scalar(f"SELECT COUNT(*) AS c FROM cards{where_sql}", params, default=0) or 0)
    rows = db.query(
        f"SELECT * FROM cards{where_sql} ORDER BY {order_col} {order_dir}, id DESC "
        f"LIMIT %s OFFSET %s",
        params + [page_size, (page - 1) * page_size],
    )
    media_map = cards.load_media([r["id"] for r in rows])
    names = people.names()
    prices = catalog.price_map()
    items = [cards.serialize(r, media_map.get(r["id"], []), names, prices) for r in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/next-mgmt-no")
def next_mgmt_no():
    """新建表单打开时预填一个编号。仅供展示，真正的编号在保存那一刻才生成。"""
    return {"mgmt_no": cards.next_mgmt_no()}


def _result(card_id: int, warnings: List[str]) -> Dict[str, Any]:
    """一张卡的完整响应：卡片 + 媒体 + 池内扣款明细 + 状态流转 + 本次操作的警告。

    增删改查一律回这同一个形状（与 devices_api._result 对称）。详情页既是展示页也是
    编辑页，改一个字段就 PUT 一次，而一次编辑能同时改动金额、资金池分摊和状态时间线
    ——响应里全带上，前端拿到就能整页刷新，不必在每次保存后再补一发 GET。
    """
    row = db.query_one("SELECT * FROM cards WHERE id = %s", (card_id,))
    media = cards.load_media([card_id]).get(card_id, [])
    data = cards.serialize(row, media)
    # 走资金池的卡要能看到「这笔钱是从哪几批注资里出的、各按什么汇率折的、欠了多少」
    data["fund_draws"] = funds.card_draws(card_id) if cards.uses_pool(row) else []
    # 以日元卖掉时，那笔日元按出售日汇率回到了谁的池里（见 funds.sync_sale_returns）
    data["fund_returns"] = funds.list_injections(sale_of=("card", card_id))
    data["status_logs"] = [
        {
            "from_status": log_row["from_status"],
            "to_status": log_row["to_status"],
            "note": log_row["note"],
            "occurred_at": log_row["occurred_at"].isoformat() if log_row["occurred_at"] else None,
        }
        for log_row in db.query(
            "SELECT from_status, to_status, note, occurred_at FROM card_status_logs "
            "WHERE card_id = %s ORDER BY occurred_at, id",
            (card_id,),
        )
    ]
    # 置换记录：这一行现在指的那张卡未必是当初买回来的那张，详情页要能看出来
    data["swaps"] = swaps.history_for_card(card_id)
    data["warnings"] = warnings
    return data


@router.get("/{card_id}")
def get_card(card_id: int):
    if not db.query_one("SELECT id FROM cards WHERE id = %s", (card_id,)):
        raise HTTPException(status_code=404, detail="显卡不存在")
    return _result(card_id, [])


@router.post("/draft")
def create_draft(claims: dict = Depends(require_auth)):
    """建一张空草稿卡，只为拿到 id 和管理编号——列表页点「新增显卡」就调它，拿到 id 后
    直接跳进这张卡的详情页填写，于是新增与编辑是同一个界面，图片也能立刻上传。

    草稿不进列表也不进统计（is_draft=1）。详情页上存下第一笔改动就会走 update 转正；
    什么都没填就离开则由前端删掉它，残留的（关浏览器等）由启动时的 _cleanup_stale_drafts
    兜底清理。

    归属人默认是建它的人（规则见 people 模块文档）。
    """
    mgmt_no = cards.next_mgmt_no()
    me = claims["user_id"]
    card_id = db.insert(
        "INSERT INTO cards (mgmt_no, status, is_draft, owner_id, owner_set_by) "
        "VALUES (%s, 'purchased', 1, %s, %s)",
        (mgmt_no, me, me),
    )
    return {"id": card_id, "mgmt_no": mgmt_no}


@router.post("")
def create_card(payload: CardPayload, claims: dict = Depends(require_auth)):
    fx = _apply_fx(payload)
    values = {name: _clean(getattr(payload, name)) for name in _WRITABLE}
    values["owner_id"] = people.check(values["owner_id"])
    values["owner_set_by"] = people.owner_change(None, None, values["owner_id"], claims["user_id"])
    values["mgmt_no"] = cards.next_mgmt_no()
    values.update({k: fx[k] for k in
                   ("purchase_fx_rate", "purchase_fx_date", "sale_fx_rate", "sale_fx_date", "fx_manual")})

    columns = list(values.keys())
    card_id = db.insert(
        "INSERT INTO cards ({cols}) VALUES ({ph})".format(
            cols=", ".join(f"`{c}`" for c in columns),
            ph=", ".join(["%s"] * len(columns)),
        ),
        [values[c] for c in columns],
    )
    cards.log_status(card_id, None, values["status"], "创建")
    # 先同步资金池扣款再读回：分摊结果是写在卡片行上的，读早了成本还是空的
    funds.sync_card_and_rebuild(card_id)
    return _result(card_id, fx["warnings"])


@router.put("/{card_id}")
def update_card(card_id: int, payload: CardPayload, claims: dict = Depends(require_auth)):
    existing = db.query_one("SELECT * FROM cards WHERE id = %s", (card_id,))
    if not existing:
        raise HTTPException(status_code=404, detail="显卡不存在")

    values = {name: _clean(getattr(payload, name)) for name in _WRITABLE}
    values["owner_id"] = people.check(values["owner_id"])
    # 先过归属人这一关再算汇率：没权限的保存整笔拒掉，别的字段也不落库
    values["owner_set_by"] = people.owner_change(
        existing["owner_id"], existing.get("owner_set_by"), values["owner_id"], claims["user_id"], "这张显卡")
    fx = _apply_fx(payload)
    values.update({k: fx[k] for k in
                   ("purchase_fx_rate", "purchase_fx_date", "sale_fx_rate", "sale_fx_date", "fx_manual")})
    # 一旦保存就转正：草稿变正式卡，从此进列表与统计
    values["is_draft"] = 0

    db.execute(
        "UPDATE cards SET {sets} WHERE id = %s".format(
            sets=", ".join(f"`{c}` = %s" for c in values)
        ),
        list(values.values()) + [card_id],
    )
    cards.log_status(card_id, existing["status"], values["status"], "编辑")
    funds.sync_card_and_rebuild(card_id)
    return _result(card_id, fx["warnings"])


@router.patch("/{card_id}/status")
def change_status(card_id: int, payload: StatusPayload):
    """只改状态。列表页的快捷操作走这里，不需要提交整个表单。"""
    try:
        status = cards.validate_status(payload.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    existing = db.query_one("SELECT id, status FROM cards WHERE id = %s", (card_id,))
    if not existing:
        raise HTTPException(status_code=404, detail="显卡不存在")
    db.execute("UPDATE cards SET status = %s WHERE id = %s", (status, card_id))
    cards.log_status(card_id, existing["status"], status, payload.note or "")
    return {"ok": True, "status": status}


@router.post("/{card_id}/refresh-fx")
def refresh_fx(card_id: int):
    """按当前的买入/卖出日期重新取汇率。

    手工改过汇率的卡（fx_manual=1）会被拒绝——自动刷新把用户特意填的成交汇率冲掉，
    是那种发生了也不会有人立刻发现的破坏。要刷新就先显式清掉手工标记。
    """
    row = db.query_one("SELECT * FROM cards WHERE id = %s", (card_id,))
    if not row:
        raise HTTPException(status_code=404, detail="显卡不存在")
    if row["fx_manual"]:
        raise HTTPException(
            status_code=400,
            detail="这张卡的汇率是手工填写的，自动刷新会覆盖它。如需刷新请先在详情页清空手填汇率。",
        )
    resolved = cards.resolve_fx(row["purchase_date"], row["sale_date"])
    db.execute(
        "UPDATE cards SET purchase_fx_rate = %s, purchase_fx_date = %s, "
        "sale_fx_rate = %s, sale_fx_date = %s WHERE id = %s",
        (resolved["purchase_fx_rate"], resolved["purchase_fx_date"],
         resolved["sale_fx_rate"], resolved["sale_fx_date"], card_id),
    )
    # 日元售价的回流用的就是出售汇率，刚补上的汇率要同步过去
    funds.sync_card_and_rebuild(card_id)
    return _result(card_id, resolved["warnings"])


@router.delete("/{card_id}")
def delete_card(card_id: int, purge_media: bool = Query(default=False)):
    """删卡。

    ``purge_media=true`` 时连图床上的文件一起删。默认不删：图床是共享的，误删一张卡
    就永久丢掉几十张照片，代价太大；而留在图床上的孤儿文件只是占点空间。
    card_media 行由外键 ON DELETE CASCADE 自动清掉。
    """
    row = db.query_one("SELECT id FROM cards WHERE id = %s", (card_id,))
    if not row:
        raise HTTPException(status_code=404, detail="显卡不存在")

    purged, failed = 0, 0
    if purge_media:
        from src.media import ImageHostingClient, ImageHostingError

        stored = [m["stored_name"] for m in
                  db.query("SELECT stored_name FROM card_media WHERE card_id = %s", (card_id,))]
        if stored:
            try:
                client = ImageHostingClient()
            except ImageHostingError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            for name in stored:
                try:
                    client.delete(name)
                    purged += 1
                except ImageHostingError as exc:
                    # 单个文件删不掉不该阻断整次删除——记下来继续，卡片行还是要删的
                    log.warning("删除图床文件 %s 失败：%s", name, exc)
                    failed += 1

    had_pool = funds.touches_pool("card", card_id)
    db.execute("DELETE FROM cards WHERE id = %s", (card_id,))
    # 卡上的扣款与出售回流由外键级联删掉了，池子余额和其余扣款的分摊都得跟着重算
    if had_pool:
        try:
            funds.rebuild()
        except Exception as exc:  # noqa: BLE001  重算失败不该让删除本身失败
            log.warning("删卡后重算资金池失败：%s", exc)
    return {"ok": True, "media_purged": purged, "media_failed": failed}
