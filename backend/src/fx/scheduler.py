# -*- coding: utf-8 -*-
"""定时抓中行牌价：每小时一次，可以在汇率页上关掉。

为什么要定时抓而不是用到时才取：中行**只公开实时牌价**，没抓到的那个钟点就永远没了。
抓到的整行存进 fx_quotes 永久保留（service.record_boc_snapshot）。

循环本身（按库里最后一次的 fetched_at 排期、开关存 app_settings、失败 10 分钟后重试）
是与回收行情共用的 ``src.periodic.PeriodicJob``，取舍写在那份 docstring 里。
这里只登记「抓什么」和「上次是什么时候」。
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Dict

from src import db
from src.fx.service import QUOTE_SOURCE, record_boc_snapshot
from src.periodic import PeriodicJob

log = logging.getLogger(__name__)

SETTING_ENABLED = "fx_boc_schedule"
INTERVAL = dt.timedelta(hours=1)
RETRY = dt.timedelta(minutes=10)


def _last_run():
    return db.query_scalar(
        "SELECT MAX(fetched_at) AS t FROM fx_quotes WHERE source = %s", (QUOTE_SOURCE,)
    )


def _log_result(result: Dict[str, Any]) -> None:
    if result["inserted"]:
        log.info("已存中行牌价：%s 发布", result["published_at"])


_job = PeriodicJob(
    label="抓牌价",
    setting_key=SETTING_ENABLED,
    interval=INTERVAL,
    retry=RETRY,
    run=record_boc_snapshot,
    last_run=_last_run,
    on_result=_log_result,
)


def enabled() -> bool:
    return _job.enabled()


def set_enabled(value: bool) -> None:
    _job.set_enabled(value)


def wake() -> None:
    _job.wake()


def status() -> Dict[str, Any]:
    # last_result 里是 datetime，汇率页用的是 fx_quotes 里查出来的发布时间，不往外发
    st = _job.status()
    st.pop("last_result", None)
    return st


def run_once() -> Dict[str, Any]:
    """抓一次。定时线程和页面上的「立即获取」共用，失败照样抛 FxError 给调用方。"""
    return _job.run_once()


def start() -> None:
    _job.start("pcr-fx-schedule")


def stop() -> None:
    _job.stop()
