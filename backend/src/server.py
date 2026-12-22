# -*- coding: utf-8 -*-
"""Uvicorn 启动。后端只监听普通 HTTP，需要 HTTPS 就在前面放 nginx。

打包成 exe（冻结态）时这里还顺带把桌面外壳装起来：托盘图标 + 运行窗口的退出回调，
见 _start_desktop_shell。开发态一概不装。
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time

import uvicorn
from fastapi import FastAPI

from src import conf

log = logging.getLogger(__name__)


# 热重载时由监视进程设给工作子进程：子进程继承了 PC_RESELLING_RELOAD=1，不认这个就会再套一层监视。
_RELOAD_WORKER_ENV = "PC_RESELLING_RELOAD_WORKER"


def _reload_enabled() -> bool:
    # 热重载只在开发时开：设 PC_RESELLING_RELOAD=1（start.bat 会设）。打包成 exe 后
    # 冻结态不能用 reload（会重新 spawn 自身导致递归/找不到模块），所以冻结时强制关闭。
    if getattr(sys, "frozen", False):
        return False
    if os.environ.get(_RELOAD_WORKER_ENV):
        return False
    return (os.environ.get("PC_RESELLING_RELOAD") or "").strip().lower() in ("1", "true", "yes")


def _enable_windows_console_ansi() -> None:
    """在 Windows 控制台开启 VT 处理，让 uvicorn 日志的颜色码正常渲染，
    而不是显示成 ``[32m...[0m`` 这样的乱码（打包成 exe 后在 CMD 里跑尤其明显）。
    只开 VT，不改代码页，避免影响中文输出。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        for handle_id in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING)
    except Exception:  # noqa: BLE001
        pass


def run(app: FastAPI) -> None:
    """启动服务。开了热重载时本进程只负责盯文件，服务由它拉起的工作子进程来跑。"""
    _enable_windows_console_ansi()
    cfg = conf.server_config()

    if _reload_enabled():
        log.info("后端启动（热重载已开启）：http://%s:%s", cfg["host"], cfg["port"])
        _supervise_reload()
        return

    log.info("后端启动：http://%s:%s", cfg["host"], cfg["port"])
    _serve(
        app,
        dict(
            host=cfg["host"],
            port=cfg["port"],
            log_level="info",
            # 前置 nginx 时要让后端认得 X-Forwarded-Proto / X-Forwarded-For，
            # 否则日志里的客户端 IP 全是 127.0.0.1。
            proxy_headers=True,
            forwarded_allow_ips="127.0.0.1",
        ),
    )


def _supervise_reload() -> None:
    """热重载：盯着 backend 下的 .py，一有改动就停掉工作子进程、重新拉一个。

    不用 uvicorn 自带的 reload：它在 Windows 上靠 ``os.kill(pid, CTRL_C_EVENT)`` 停旧进程，
    而 Ctrl+C 事件没法只发给一个进程，同一个控制台里的全都会收到。start.bat 让前后端共用
    一个控制台，于是每改一次后端，Vite 跟着被 Ctrl+C 掉，cmd 还弹「终止批处理操作吗(Y/N)?」。

    这里把子进程放进它自己的进程组（CREATE_NEW_PROCESS_GROUP），停它用 CTRL_BREAK_EVENT——
    这个事件能只发给一个进程组，uvicorn 也把 SIGBREAK 当停机信号，照样走优雅停机。
    代价是子进程不再响应控制台的 Ctrl+C，所以手动 Ctrl+C 时由这里负责把它停掉。

    子进程启动失败（比如改出了语法错误）时这里不退，等下一次改动再拉，跟 uvicorn 的行为一致。
    """
    from watchfiles import PythonFilter, watch

    from src.app_paths import backend_root

    root = str(backend_root())
    # orig_argv 连解释器参数（-X utf8 之类）一起带上，子进程与手敲的启动命令完全一致。
    cmd = [sys.executable, *sys.orig_argv[1:]]
    env = dict(os.environ, **{_RELOAD_WORKER_ENV: "1"})
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0

    def _spawn() -> subprocess.Popen:
        return subprocess.Popen(cmd, env=env, creationflags=flags)

    worker = _spawn()
    try:
        for changes in watch(root, watch_filter=PythonFilter()):
            names = sorted({os.path.relpath(path, root) for _, path in changes})
            log.info("检测到改动，重启后端：%s", "、".join(names))
            _stop_worker(worker)
            worker = _spawn()
    except KeyboardInterrupt:
        pass
    finally:
        _stop_worker(worker)


def _stop_worker(worker: subprocess.Popen) -> None:
    if worker.poll() is not None:
        return
    worker.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM)
    try:
        # 比 _serve 的 timeout_graceful_shutdown 多留几秒；真卡住了就硬杀，否则新进程绑不上端口。
        worker.wait(timeout=10)
    except subprocess.TimeoutExpired:
        worker.kill()
        worker.wait()


def _serve(app: FastAPI, options: dict) -> None:
    """非热重载路径：自己建 uvicorn.Server，而不是图省事用 uvicorn.run()。

    uvicorn.run() 把 Server 实例藏在函数里，外面拿不到 should_exit，也就没法从托盘菜单
    触发优雅停机——而 windowed 打包之后，托盘和运行窗口是仅有的退出入口。
    """
    config = uvicorn.Config(
        app,
        # 优雅停机上限：在途请求（比如一次慢查询）不该把停机卡住，否则点了「退出程序」
        # 托盘图标已经消失、进程却还占着端口赖在后台。
        timeout_graceful_shutdown=5,
        **options,
    )
    server = uvicorn.Server(config)
    _start_desktop_shell(server)
    server.run()

    # 冻结态：优雅停机后 Tk / pystray / 连接池这些后台线程未必全退干净，直接结束进程。
    if getattr(sys, "frozen", False):
        os._exit(0)


def _start_desktop_shell(server: uvicorn.Server) -> None:
    """冻结态（Windows）挂上托盘图标，并把「退出程序」接到优雅停机上。

    开发态直接跳过：命令行里跑着的时候 Ctrl+C 就是退出，再弹一个托盘图标只会碍事。
    """
    if not (getattr(sys, "frozen", False) and sys.platform == "win32"):
        return

    def _quit() -> None:
        # 先摘掉托盘图标再停机：停机要好几秒，图标该立刻消失，否则看着像点了没反应。
        try:
            from src.tray import stop_tray

            stop_tray()
        except Exception:  # noqa: BLE001
            pass
        server.should_exit = True

        # 看门狗兜底：万一停机彻底卡死（主循环停不下来），到点强制结束进程——
        # 托盘图标都没了还有个进程占着 9910，下次启动会直接报端口被占用。
        def _watchdog() -> None:
            time.sleep(8)
            os._exit(0)

        threading.Thread(target=_watchdog, daemon=True).start()

    try:
        from src.log_window import set_on_quit

        set_on_quit(_quit)
    except Exception:  # noqa: BLE001
        pass

    try:
        from src.tray import start_tray

        if not start_tray(on_quit=_quit):
            log.warning("系统托盘未启动（pystray / Pillow 缺失？），程序继续运行")
    except Exception:  # noqa: BLE001
        log.warning("系统托盘启动失败，程序继续运行", exc_info=True)
