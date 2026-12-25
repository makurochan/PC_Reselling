# -*- coding: utf-8 -*-
"""回收行情：cdgpu.cn 显卡回收参考价的看板、单个型号每次抓取的价与定时抓取开关。

没有「立即获取」：只靠定时线程抓（启动时库里一次都没有就马上抓一次），开关在系统配置里。

规则（存法、校验、为什么不写进品牌型号字典）在 ``src/buyback.py`` 的 docstring。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query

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
        "last_fetched": _iso(buyback.last_fetched()),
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
    """最近一次有报价的看板。只读本地库，不打对方的网；今日汇率按汇率页同一套取（缓存里没有才联网）。"""
    return {
        **buyback.board(),
        "source_url": buyback.SOURCE_URL,
    }


@router.get("/history")
def get_history(model: str = Query(..., max_length=80)):
    """一个型号在每一次抓取里的价，旧的在前。``model`` 是看板行上的归一化键。"""
    return {"model": model, "items": buyback.history(model)}


@router.get("/config")
def get_config():
    """定时抓取的开关与状态，在「系统配置 → 回收行情」里显示。"""
    return {"schedule": _schedule_status()}


@router.put("/config")
def set_config(schedule: Optional[bool] = Query(default=None, description="每 6 小时抓回收行情的开关")):
    if schedule is not None:
        buyback.job.set_enabled(schedule)
    return {"schedule": _schedule_status()}
