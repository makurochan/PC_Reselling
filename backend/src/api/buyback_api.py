# -*- coding: utf-8 -*-
"""回收行情：cdgpu.cn 显卡回收参考价的看板、单个型号的价段历史与定时抓取开关。

规则（存法、校验、为什么不写进品牌型号字典）在 ``src/buyback.py`` 的 docstring。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from src import buyback
from src.auth import require_auth

router = APIRouter(prefix="/buyback", tags=["buyback"], dependencies=[Depends(require_auth)])


def _iso(value):
    return value.isoformat(sep=" ") if value else None


def _schedule_status() -> Dict[str, Any]:
    st = buyback.job.status()
    result = st["last_result"]
    return {
        **st,
        "next_run": _iso(st["next_run"]),
        "last_attempt": _iso(st["last_attempt"]),
        # 只给页面说明「上次抓到了什么」：抓到空看板（对方撤下 / 过期）不是失败，但得让人知道
        "last_result": {
            "fetched_at": _iso(result["fetched_at"]),
            "status": result["status"],
            "count": result["count"],
            "changed": result["changed"],
        } if result else None,
    }


@router.get("/board")
def get_board():
    """最近一次抓到的看板。只读本地，不打网络。"""
    return {
        **buyback.board(),
        "source_url": buyback.SOURCE_URL,
        "schedule": _schedule_status(),
    }


@router.get("/history")
def get_history(model: str = Query(..., max_length=80)):
    """一个型号的全部价段，旧的在前。``model`` 是看板行上的归一化键。"""
    return {"model": model, "items": buyback.history(model)}


@router.put("/config")
def set_config(schedule: Optional[bool] = Query(default=None, description="每小时抓回收行情的开关")):
    if schedule is not None:
        buyback.job.set_enabled(schedule)
    return {"schedule": _schedule_status()}


@router.post("/fetch")
def fetch_now():
    """立即抓一次。抓完叫醒定时线程重新排期，下一次定时就从这次往后数一小时。"""
    try:
        result = buyback.job.run_once()
    except buyback.BuybackError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    buyback.job.wake()
    return {
        "count": result["count"],
        "changed": result["changed"],
        "status": result["status"],
        **get_board(),
    }
