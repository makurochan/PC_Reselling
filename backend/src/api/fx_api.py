# -*- coding: utf-8 -*-
"""汇率查询、缓存管理与中行牌价定时抓取。"""

from __future__ import annotations

import datetime as dt
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from src import db, settings_store
from src.auth import require_auth
from src.fx import BASE, QUOTE, FxError, get_rate, refresh_range
from src.fx.providers import LIVE_PROVIDERS, PROVIDERS
from src.fx import scheduler
from src.fx.service import (
    QUOTE_COLUMNS,
    QUOTE_SOURCE,
    SETTING_AUTO,
    SETTING_SOURCE,
    live_source,
    sources,
)

router = APIRouter(prefix="/fx", tags=["fx"], dependencies=[Depends(require_auth)])


@router.get("/rate")
def rate(
    date: Optional[dt.date] = Query(default=None, description="留空取今天"),
    base: str = Query(default=BASE),
    quote: str = Query(default=QUOTE),
):
    """取某天的汇率。录卡时选完日期就调它，让用户在保存前先看到会用哪个汇率。"""
    try:
        result = get_rate(date or dt.date.today(), base.upper(), quote.upper())
    except FxError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {
        "rate": result["rate"],
        "rate_date": result["rate_date"].isoformat(),
        "requested_date": (date or dt.date.today()).isoformat(),
        "source": result["source"],
        "stale": result["stale"],
        "base": base.upper(),
        "quote": quote.upper(),
    }


@router.get("/history")
def history(
    start: dt.date = Query(...),
    end: dt.date = Query(...),
    base: str = Query(default=BASE),
    quote: str = Query(default=QUOTE),
):
    """读缓存里的一段汇率，用于概览页画走势线。**只读本地，不打网络**——
    画个图不该触发几十次外部请求；缺的部分由 /fx/refresh 显式补。

    同一天中行与 ECB 都有时只出中行那条，与 get_rate 的取法一致；不然一天两个点，
    折线在那天来回跳。别的列（用户换过列之前存下的中行价）不读。"""
    if start > end:
        start, end = end, start
    live, history_source = sources()
    rows = db.query(
        "SELECT rate_date, rate, source FROM fx_rates "
        "WHERE rate_date BETWEEN %s AND %s AND base = %s AND quote = %s AND source IN (%s, %s) "
        "ORDER BY rate_date, source = %s",
        (start, end, base.upper(), quote.upper(), live, history_source, live),
    )
    by_date = {r["rate_date"]: r for r in rows}  # 中行排在同一天的后面，覆盖掉 ECB
    return {
        "items": [
            {"date": d.isoformat(), "rate": float(r["rate"]), "source": r["source"]}
            for d, r in by_date.items()
        ]
    }


@router.post("/refresh")
def refresh(
    start: Optional[dt.date] = Query(default=None),
    end: Optional[dt.date] = Query(default=None),
    days: int = Query(default=90, ge=1, le=3650),
):
    """批量补齐缓存。不给日期就补最近 ``days`` 天。一次区间请求，不是 N 次单日请求。"""
    end = end or dt.date.today()
    start = start or (end - dt.timedelta(days=days))
    try:
        count = refresh_range(start, end)
    except FxError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"ok": True, "cached": count, "start": start.isoformat(), "end": end.isoformat()}


@router.get("/config")
def get_config():
    """``source`` 是当天用的中行列，``available`` 只列这几列（历史固定走 ECB，不给选）；
    ``labels`` 含 ECB，页面据它标出一个汇率到底是哪个源给的。"""
    used = sources()
    return {
        "source": live_source(),
        "auto_fetch": settings_store.get_bool(SETTING_AUTO, default=True),
        "available": [
            {"key": key, "label": cls.label} for key, cls in LIVE_PROVIDERS.items()
        ],
        "labels": {key: cls.label for key, cls in PROVIDERS.items()},
        "cached_count": int(db.query_scalar(
            "SELECT COUNT(DISTINCT rate_date) AS c FROM fx_rates WHERE source IN (%s, %s)",
            used, default=0,
        ) or 0),
        "cached_range": db.query_one(
            "SELECT MIN(rate_date) AS min_date, MAX(rate_date) AS max_date FROM fx_rates "
            "WHERE source IN (%s, %s)",
            used,
        ),
        "schedule": _schedule_status(),
    }


def _iso(value):
    return value.isoformat(sep=" ") if value else None


def _schedule_status():
    st = scheduler.status()
    row = db.query_one(
        "SELECT COUNT(*) AS n, MAX(published_at) AS last_published, MAX(fetched_at) AS last_fetched "
        "FROM fx_quotes WHERE source = %s",
        (QUOTE_SOURCE,),
    ) or {}
    return {
        **st,
        "next_run": _iso(st["next_run"]),
        "last_attempt": _iso(st["last_attempt"]),
        "quote_count": int(row.get("n") or 0),
        "last_published": _iso(row.get("last_published")),
        "last_fetched": _iso(row.get("last_fetched")),
    }


@router.put("/config")
def set_config(
    source: Optional[str] = Query(default=None),
    auto_fetch: Optional[bool] = Query(default=None),
    schedule: Optional[bool] = Query(default=None, description="每小时抓中行牌价的开关"),
):
    if source is not None:
        if source not in LIVE_PROVIDERS:
            raise HTTPException(status_code=400, detail=f"未知汇率源：{source}")
        settings_store.set(SETTING_SOURCE, source)
    if auto_fetch is not None:
        settings_store.set(SETTING_AUTO, auto_fetch)
    if schedule is not None:
        scheduler.set_enabled(schedule)
    return get_config()


@router.get("/quotes")
def quotes(
    date: Optional[dt.date] = Query(default=None, description="只看这一天（按发布时间）"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=200),
):
    """定时抓下来的中行牌价，新的在前。"""
    where, params = "source = %s", [QUOTE_SOURCE]
    if date:
        where += " AND published_at >= %s AND published_at < %s"
        params += [date, date + dt.timedelta(days=1)]
    total = int(db.query_scalar(f"SELECT COUNT(*) AS n FROM fx_quotes WHERE {where}", params, default=0) or 0)
    columns = list(QUOTE_COLUMNS.values())
    rows = db.query(
        f"SELECT id, published_at, fetched_at, {', '.join(columns)} FROM fx_quotes WHERE {where} "
        "ORDER BY published_at DESC LIMIT %s OFFSET %s",
        [*params, page_size, (page - 1) * page_size],
    )
    return {
        "total": total,
        "items": [
            {
                "id": r["id"],
                "published_at": _iso(r["published_at"]),
                "fetched_at": _iso(r["fetched_at"]),
                **{c: (float(r[c]) if r[c] is not None else None) for c in columns},
            }
            for r in rows
        ],
    }


@router.get("/quotes/trend")
def quotes_trend(days: int = Query(default=90, ge=1, le=3650)):
    """汇率页的走势线：只读定时抓下来的中行牌价、取当前选中的那一列，逐次发布一个点。

    不读 fx_rates：那里一天一个价、中行缺的日子还混着 ECB，画出来的线和「今日汇率」
    不是同一个口径，换了牌价列也看不出差别。只读本地，不打网络。"""
    column = QUOTE_COLUMNS.get(live_source())
    if not column:
        return {"source": live_source(), "items": []}
    since = dt.datetime.now() - dt.timedelta(days=days)
    rows = db.query(
        f"SELECT published_at, {column} AS rate FROM fx_quotes "
        f"WHERE source = %s AND published_at >= %s AND {column} IS NOT NULL ORDER BY published_at",
        (QUOTE_SOURCE, since),
    )
    return {
        "source": live_source(),
        "items": [{"time": _iso(r["published_at"]), "rate": float(r["rate"])} for r in rows],
    }


@router.post("/quotes/fetch")
def fetch_quote_now():
    """立即抓一次。抓完叫醒定时线程重新排期，下一次定时就从这次往后数一小时。"""
    try:
        result = scheduler.run_once()
    except FxError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    scheduler.wake()
    return {
        "published_at": _iso(result["published_at"]),
        "inserted": result["inserted"],
        "schedule": _schedule_status(),
    }
