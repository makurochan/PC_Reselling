# -*- coding: utf-8 -*-
"""给其他系统调用的对外接口，与它们的密钥管理。

**认人用密钥，不用 JWT**：其他系统没有账号可登录，令牌又是按账号作废的。所以一个调用方系统
发一把 UUID 密钥（``open_api_keys``），调用时放在 ``X-API-Key`` 头里，或者 ``?key=``
（给只能填一个网址的地方用）。密钥不认识、或已停用，一律 401。

**调用数按密钥分开记**，这就是「每个系统一把」的用处：哪个系统在调、调得多勤，一看计数就知道，
某个系统不该再调了就停用它那一把，别的不受影响。计数按天落在 ``open_api_calls``，
累计由它求和，不另存一份总数（两份总有一天对不上）。

对外的路由只读库、不打网络：密钥泄露了，别人能拿到的也只是一个公开的牌价，而不是一个替他
刷中行接口的口子。

``/open/fx/latest`` 只回一个数：定时任务最近一次抓到的中行牌价，取汇率页上选中的那一列，
和系统自己当天折算用的是同一列。还没抓到过（定时关着、刚建库）时退回日汇率缓存里
最近的一条，``stale`` 标出来。口径与全系统一致：``rate`` = 「100 日元 = 多少人民币」。

密钥的增删改在 ``/open-keys``，仅管理员。
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from src import db
from src.auth import require_admin
from src.fx import BASE, QUOTE, RATE_UNIT, FxError, get_rate
from src.fx.service import QUOTE_COLUMNS, QUOTE_SOURCE, live_source


def require_api_key(
    x_api_key: Optional[str] = Header(default=None),
    key: Optional[str] = Query(default=None, description="也可以放在 X-API-Key 头里"),
) -> dict:
    token = (x_api_key or key or "").strip().lower()
    row = db.query_one(
        "SELECT id, name FROM open_api_keys WHERE api_key = %s AND is_active = 1", (token,)
    ) if token else None
    if not row:
        raise HTTPException(status_code=401, detail="缺少或无效的 API 密钥")
    # 先记数再干活：取不到汇率回 503 的那次也是一次调用，统计看的是「它调了多少次」
    db.execute(
        "INSERT INTO open_api_calls (key_id, call_date, calls) VALUES (%s, CURDATE(), 1) "
        "ON DUPLICATE KEY UPDATE calls = calls + 1",
        (row["id"],),
    )
    db.execute("UPDATE open_api_keys SET last_called_at = NOW() WHERE id = %s", (row["id"],))
    return row


router = APIRouter(prefix="/open", tags=["open"], dependencies=[Depends(require_api_key)])


@router.get("/fx/latest")
def latest_rate():
    source = live_source()
    column = QUOTE_COLUMNS[source]
    row = db.query_one(
        f"SELECT published_at, {column} AS rate FROM fx_quotes "
        f"WHERE source = %s AND base = %s AND quote = %s AND {column} IS NOT NULL "
        "ORDER BY published_at DESC LIMIT 1",
        (QUOTE_SOURCE, BASE, QUOTE),
    )
    if row:
        return {
            "rate": float(row["rate"]),
            "unit": RATE_UNIT,
            "base": BASE,
            "quote": QUOTE,
            "source": source,
            "published_at": row["published_at"].isoformat(sep=" "),
            "stale": False,
        }
    try:
        result = get_rate(dt.date.today(), allow_network=False)
    except FxError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {
        "rate": result["rate"],
        "unit": RATE_UNIT,
        "base": BASE,
        "quote": QUOTE,
        "source": result["source"],
        "published_at": result["rate_date"].isoformat(),
        "stale": True,
    }


keys_router = APIRouter(prefix="/open-keys", tags=["open"], dependencies=[Depends(require_admin)])


class KeyPayload(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    is_active: Optional[bool] = None


def _check_name(name: str, exclude_id: int = 0) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="系统名称不能为空")
    if db.query_one("SELECT id FROM open_api_keys WHERE name = %s AND id <> %s", (name, exclude_id)):
        raise HTTPException(status_code=400, detail=f"已经有叫「{name}」的系统了")
    return name


def _get(key_id: int) -> dict:
    if not db.query_one("SELECT id FROM open_api_keys WHERE id = %s", (key_id,)):
        raise HTTPException(status_code=404, detail="密钥不存在")
    return next(k for k in list_keys()["items"] if k["id"] == key_id)


@keys_router.get("")
def list_keys():
    rows = db.query(
        "SELECT k.id, k.name, k.api_key, k.is_active, k.last_called_at, k.created_at, "
        "COALESCE(SUM(c.calls), 0) AS calls_total, "
        "COALESCE(SUM(CASE WHEN c.call_date = CURDATE() THEN c.calls END), 0) AS calls_today "
        "FROM open_api_keys k LEFT JOIN open_api_calls c ON c.key_id = k.id "
        "GROUP BY k.id ORDER BY k.id"
    )
    return {
        "items": [
            {
                "id": r["id"],
                "name": r["name"],
                "api_key": r["api_key"],
                "is_active": bool(r["is_active"]),
                "calls_today": int(r["calls_today"]),
                "calls_total": int(r["calls_total"]),
                "last_called_at": r["last_called_at"].isoformat(sep=" ") if r["last_called_at"] else None,
                "created_at": r["created_at"].isoformat(sep=" "),
            }
            for r in rows
        ]
    }


@keys_router.post("")
def create_key(payload: KeyPayload):
    name = _check_name(payload.name or "")
    key_id = db.insert(
        "INSERT INTO open_api_keys (name, api_key) VALUES (%s, %s)", (name, str(uuid.uuid4()))
    )
    return _get(key_id)


@keys_router.put("/{key_id}")
def update_key(key_id: int, payload: KeyPayload):
    _get(key_id)
    if payload.name is not None:
        db.execute("UPDATE open_api_keys SET name = %s WHERE id = %s", (_check_name(payload.name, key_id), key_id))
    if payload.is_active is not None:
        db.execute("UPDATE open_api_keys SET is_active = %s WHERE id = %s", (int(payload.is_active), key_id))
    return _get(key_id)


@keys_router.post("/{key_id}/reset")
def reset_key(key_id: int):
    """换一把新的 UUID，旧的立刻失效。调用计数跟着系统走，不清零。"""
    _get(key_id)
    db.execute("UPDATE open_api_keys SET api_key = %s WHERE id = %s", (str(uuid.uuid4()), key_id))
    return _get(key_id)


@keys_router.delete("/{key_id}")
def delete_key(key_id: int):
    """连同它的调用计数一起删（外键级联）。只想让它别再调、统计还要留着，用停用。"""
    _get(key_id)
    db.execute("DELETE FROM open_api_keys WHERE id = %s", (key_id,))
    return {"ok": True}
