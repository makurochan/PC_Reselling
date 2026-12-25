# -*- coding: utf-8 -*-
"""后台定时任务的循环骨架：中行牌价（fx/scheduler.py）与回收行情（buyback.py）共用一份。

两个任务的节奏要求一模一样，抄两份的下场是某天只修了其中一份的重试逻辑。几个取舍：

- **下一次什么时候跑，按库里最后一次成功的时间算**（``last_run``），不按进程启动时间：
  一天重启好几次（开发热重载、改配置重开 exe）的话，按启动算就会每次启动都跑一遍。
- **开关存在 app_settings**，线程每轮都重读；页面上改了开关就 ``wake()`` 一下，
  不用等到下一轮才生效。关着的时候线程不退出，只是一直睡着等被叫醒。
- **失败了隔 ``retry`` 再试**，而不是等满一个周期：断网一会儿就丢一整轮不划算；
  但也不能立刻重试，对方挂了的时候那是在刷它的页面。
- 任务在这条线程里同步跑（requests + PyMySQL 都是阻塞的），不碰 asyncio 事件循环，
  所以慢了也拖不住接口。
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
from typing import Any, Callable, Dict, Optional

from src import settings_store

log = logging.getLogger(__name__)


class PeriodicJob:
    """一条跟着 FastAPI lifespan 起停的后台线程。

    ``run`` 抓一次并返回结果（失败就抛）；``last_run`` 返回库里最后一次成功的时间，
    没有记录返回 None（马上跑）；``on_result`` 只给定时那一路记日志用。
    """

    def __init__(
        self,
        *,
        label: str,
        setting_key: str,
        interval: dt.timedelta,
        retry: dt.timedelta,
        run: Callable[[], Any],
        last_run: Callable[[], Optional[dt.datetime]],
        on_result: Optional[Callable[[Any], None]] = None,
        default_enabled: bool = True,
    ):
        self.label = label
        self.setting_key = setting_key
        self.interval = interval
        self.retry = retry
        self._run = run
        self._last_run = last_run
        self._on_result = on_result
        self._default_enabled = default_enabled
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # 只给页面显示用，进程重启就清零；真正的记录在各自的表里
        self._state: Dict[str, Any] = {
            "next_run": None, "last_error": None, "last_attempt": None, "last_result": None,
        }

    def enabled(self) -> bool:
        return settings_store.get_bool(self.setting_key, default=self._default_enabled)

    def set_enabled(self, value: bool) -> None:
        settings_store.set(self.setting_key, value)
        self.wake()

    def wake(self) -> None:
        """开关变了或刚手动跑过，让线程马上重新算一次下回什么时候跑。"""
        self._wake.set()

    def status(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled(),
            "running": bool(self._thread and self._thread.is_alive()),
            "interval_minutes": int(self.interval.total_seconds() // 60),
            "next_run": self._state["next_run"],
            "last_attempt": self._state["last_attempt"],
            "last_error": self._state["last_error"],
            "last_result": self._state["last_result"],
        }

    def run_once(self) -> Any:
        """跑一次。定时线程和页面上的「立即获取」共用，失败照样抛给调用方。"""
        self._state["last_attempt"] = dt.datetime.now().replace(microsecond=0)
        try:
            result = self._run()
        except Exception as exc:
            self._state["last_error"] = str(exc)
            raise
        self._state["last_error"] = None
        self._state["last_result"] = result
        return result

    def _delay_from_last(self) -> Optional[float]:
        """关着返回 None（无限期睡），否则返回离下一次该跑还有几秒。"""
        if not self.enabled():
            return None
        last = self._last_run()
        if not last:
            return 0.0
        return max(0.0, (last + self.interval - dt.datetime.now()).total_seconds())

    def _loop(self) -> None:
        retry_min = int(self.retry.total_seconds() // 60)
        try:
            delay = self._delay_from_last()
        except Exception as exc:  # noqa: BLE001  库还没连上，过一会儿再看
            log.warning("定时%s：读不到上次的时间，%d 分钟后重试：%s", self.label, retry_min, exc)
            delay = self.retry.total_seconds()

        while not self._stop.is_set():
            self._state["next_run"] = (
                (dt.datetime.now() + dt.timedelta(seconds=delay)).replace(microsecond=0)
                if delay is not None else None
            )
            woken = self._wake.wait(delay)
            if self._stop.is_set():
                break
            if woken:
                self._wake.clear()
                try:
                    delay = self._delay_from_last()
                except Exception:  # noqa: BLE001
                    delay = self.retry.total_seconds()
                continue
            # 睡到点了，但期间开关可能在别处（直接改库）被关掉
            try:
                if not self.enabled():
                    delay = None
                    continue
                result = self.run_once()
            except Exception as exc:  # noqa: BLE001  断网、对方改版、库断了都走这里，线程不能死
                log.warning("定时%s失败，%d 分钟后重试：%s", self.label, retry_min, exc)
                delay = self.retry.total_seconds()
                continue
            if self._on_result:
                try:
                    self._on_result(result)
                except Exception:  # noqa: BLE001  记日志出错不该让线程死掉
                    pass
            delay = self.interval.total_seconds()

    def start(self, thread_name: str) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._wake.clear()
        self._thread = threading.Thread(target=self._loop, name=thread_name, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
