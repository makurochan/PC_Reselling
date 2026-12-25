# -*- coding: utf-8 -*-
"""PC Reselling Manager 后端入口。

启动顺序：读 conf.ini → 建库建表 → 注册路由 → 挂前端。建表放在 lifespan 里而不是
模块顶层，是为了让 MySQL 没起来的时候错误信息出现在启动日志里，而不是变成一个
import 期的堆栈——那种报错完全指不出「是数据库连不上」。
"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

# 冻结成 exe 后 sys.path 里没有 backend 目录，src.* 的导入会失败
if getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(sys.executable)))
else:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 打包成 windowed（无 CMD 黑框）后进程根本没有 stdout/stderr，print 与 logging 会写到 None 上。
# 所以先分配一个隐藏控制台接住所有输出，再开运行窗口把它显示出来——双击 exe 看到的是那个窗口，
# 点 X 可以选「收入任务栏」（见 src/log_window.py + src/tray.py）。
# 位置很关键：必须赶在下面的 logging.basicConfig() 之前，那一句会把当时的 sys.stderr 绑进
# StreamHandler，晚一步接管的话窗口里一行日志都不会有。仅 Windows 冻结态生效。
# onefile 的解压目录挂久了会被清理掏空（见 src/meipass_lock.py），所以占住它排在一切之前；
# 清上次的残留必须在占住之后，它靠「活着的实例都占着文件」来分辨死活。
# 失败也不拦着启动——大不了回到没占住时的样子。
_bundle_locked = _bundle_swept = 0
_bundle_in_place = True
if getattr(sys, "frozen", False) and sys.platform == "win32":
    try:
        from src.meipass_lock import bundle_in_place, lock_bundle, sweep_stale

        _bundle_locked = lock_bundle()
        _bundle_swept = sweep_stale()
        _bundle_in_place = bundle_in_place()
    except Exception:  # noqa: BLE001
        pass

if getattr(sys, "frozen", False) and sys.platform == "win32":
    try:
        from src.console_win import setup_hidden_console
        from src.log_window import start as start_log_window

        setup_hidden_console()
        start_log_window()
    except Exception:  # noqa: BLE001
        pass  # 外壳起不来无所谓，服务本身照跑

from src import conf  # noqa: E402
from src.api import router as api_router  # noqa: E402
from src.web_static import mount_spa, register_health  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("pc_reselling")
if _bundle_locked:
    log.info("已占住解压目录里的 %d 个文件，系统清理删不掉：%s", _bundle_locked, getattr(sys, "_MEIPASS", ""))
if not _bundle_in_place:
    log.warning(
        "解压目录没落在 exe 旁边的 runtime 里，而是跟着当前工作目录跑了：%s"
        " —— 多半是升级 PyInstaller 后 _PYI_ARCHIVE_FILE 没了，见 src/meipass_lock.py",
        getattr(sys, "_MEIPASS", ""),
    )
if _bundle_swept:
    log.info("已清掉 %d 份上次没退干净留下的解压目录", _bundle_swept)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from src import schema

    # conf.ini 不存在时自动生成一份不含注释的默认配置，让首次运行不至于连文件都没有。
    if conf.ensure_conf_file():
        log.warning("已生成默认 conf.ini：%s —— 请填写 [mysql] 的连接信息后重启", conf.conf_path())

    cfg = conf.mysql_config()
    log.info("配置文件：%s", conf.conf_path())
    log.info("MySQL：%s@%s:%s/%s", cfg["user"], cfg["host"], cfg["port"], cfg["database"])
    try:
        schema.init()
        log.info("数据库就绪")
    except Exception as exc:  # noqa: BLE001
        # 不在这里退出进程：/api/health 仍要能应答，前端才能显示一个像样的
        # 「数据库连不上」提示，而不是一个浏览器级的连接被拒绝页面。
        log.error("数据库初始化失败：%s", exc)
        log.error("请检查 conf.ini 的 [mysql] 配置，修好后访问 /api/v1/system/database/reconnect 重连")

    # 库没连上也照样起：线程自己每 10 分钟重试，库修好重连之后不用重启就接上了
    from src import buyback
    from src.fx import scheduler as fx_scheduler

    fx_scheduler.start()
    buyback.job.start("pcr-buyback-schedule")
    yield
    fx_scheduler.stop()
    buyback.job.stop()
    from src import db

    db.reset_pool()


_ENABLE_DOCS = (os.environ.get("PC_RESELLING_ENABLE_DOCS") or "").strip().lower() in ("1", "true", "yes")

app = FastAPI(
    title="PC Reselling Manager",
    version="1.0.0",
    lifespan=lifespan,
    # /docs 默认关闭：局域网里它是一份未认证可读的完整路由与参数清单。
    # 需要时设 PC_RESELLING_ENABLE_DOCS=1。
    docs_url="/docs" if _ENABLE_DOCS else None,
    redoc_url="/redoc" if _ENABLE_DOCS else None,
    openapi_url="/openapi.json" if _ENABLE_DOCS else None,
)

# 认证走 Authorization Bearer 而非 Cookie，所以默认允许任意来源但**关闭凭证**——
# 「通配 origin + allow_credentials」是明确危险的组合，这里从结构上避开它。
# 需要锁定来源时设 PC_RESELLING_CORS_ORIGINS="https://host:9911"（逗号分隔）。
_cors_env = (os.environ.get("PC_RESELLING_CORS_ORIGINS") or "").strip()
if _cors_env:
    _origins = [o.strip() for o in _cors_env.split(",") if o.strip()]
    _allow_credentials = True
else:
    _origins = ["*"]
    _allow_credentials = False

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 压缩响应。打包后前端 dist 由这个进程托管，而 StaticFiles 不会压缩：手机首次打开要
# 下约 2.7MB（JS 2.3MB + CSS 0.36MB），gzip 之后约 820KB——同一条网络上三倍多的差距，
# 在手机流量上就是「等一会儿」和「以为没反应」的区别。
# 局域网里这点 CPU 无所谓，外网访问时省下的时间远超过它。
# minimum_size 用默认的 500 字节：比这更小的响应压完往往还更大（gzip 有固定头部），
# 而接口返回的 JSON 大多也就几百字节到几十 KB，该压的都会被压到。
app.add_middleware(GZipMiddleware, minimum_size=500)

app.include_router(api_router)
register_health(app)
mount_spa(app)  # 必须最后挂：根路径兜底会吃掉其余未匹配路由


if __name__ == "__main__":
    from src.server import run

    run(app)
