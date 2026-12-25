# -*- coding: utf-8 -*-
"""显卡回收参考价：定时抓 cdgpu.cn（成都显卡一号店）首页的「显卡回收参考价」看板。

这是一家店**收货**的价（成色良好、无拆修），不是售价，与品牌型号字典里的预计售价
（``catalog.py``）不是一回事，所以只存、只看，不往字典里写——要不要拿它当估价参考由人定。

为什么定时抓、而且永久保存：对方只公开「今天」的报价，每条带一个 ``validUntil``，过了
那天页面上就不再显示；它自己的「历史」链接指的是另一份零售行情，不是这份回收价。
不自己存，回头就查不到上个月 4090 收多少。

取数走 ``/api/prices``（首页那张看板就是它画的），不解析 HTML：首页是 SPA，HTML 里没有数。
校验照着对方前端的写法（``useGpuPrices`` 那段）：

- ``source`` 是 ``data-hub:mina-buyback`` 时，``status`` 为 withdrawn / expired 表示**这会儿没有
  报价**（撤下或过期），按空看板处理、不算失败；不是 ready 也不是这两个就当接口坏了。
  ``erp-open-api:market-quotes`` 是它的另一个来源，没有 status。别的 source 一律拒收。
- ``validUntil`` 早于**北京时间**的今天的条目丢掉（对方页面也不显示）。凌晨店里还没更新时
  整张看板都会被滤空，那一轮就什么也不写，看板停在上一次。
- 报价是字符串，``8xxx`` 这种带 x 的是下限（页面上写「起」），x 按 0 折成数。

存法：一行是一个型号的**一段价**。价没变只把那一行的 ``last_seen_at`` 推到这次抓取时间，
变了才插新行——每小时抓一次、价一天变一两回，逐次存满就是一堆一模一样的行。
同一次抓取写进去的 ``last_seen_at`` 是同一个值，所以「当前看板」= ``last_seen_at`` 等于
最大值的那些行，看板上撤掉的型号自然不在里面。认型号用归一化的键（大写、去掉空格符号、
带上显存），对方哪天把 RTX4090 改写成 RTX 4090 也接得上同一段历史。

定时循环是与中行牌价共用的 ``src.periodic.PeriodicJob``，开关在回收行情页上。
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

import requests

from src import db
from src.periodic import PeriodicJob

log = logging.getLogger(__name__)

SOURCE = "cdgpu"
SOURCE_URL = "https://cdgpu.cn/"
API_URL = "https://cdgpu.cn/api/prices"
TIMEOUT = 12
SETTING_ENABLED = "buyback_schedule"
INTERVAL = dt.timedelta(hours=1)
RETRY = dt.timedelta(minutes=10)

_ACCEPTED_SOURCES = ("data-hub:mina-buyback", "erp-open-api:market-quotes")
_EMPTY_STATUSES = ("withdrawn", "expired")
_BEIJING = dt.timezone(dt.timedelta(hours=8))
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Referer": SOURCE_URL,
}


class BuybackError(RuntimeError):
    """对方接口不可用（网络不通、返回格式不对）。"""


def _model_key(name: str, vram: Optional[str]) -> str:
    return re.sub(r"[^A-Z0-9一-鿿]", "", f"{name}{vram or ''}".upper())


def _vram(value: Any) -> Optional[str]:
    """只认「24GB」这样的写法，别的（空串、「—」）当没有，与对方页面一致。"""
    text = str(value or "").strip()
    return text if re.search(r"\d+(?:\.\d+)?\s*(?:GB|G|TB)\b", text, re.I) else None


def parse_price(text: str) -> Tuple[Optional[Decimal], bool]:
    """``"24000"`` → (24000, False)；``"8xxx"`` → (8000, True)；解析不出 → (None, …)。"""
    raw = str(text).strip().lower()
    is_floor = "x" in raw
    digits = re.sub(r"[^\d.]", "", raw.replace("x", "0"))
    try:
        value = Decimal(digits)
    except (InvalidOperation, ValueError):
        return None, is_floor
    return (value if value > 0 else None), is_floor


def label(name: str) -> str:
    """RTX5090DV2 → RTX 5090 D V2，照对方页面的显示规则。"""
    s = re.sub(r"^NVIDIA\s+", "", name, flags=re.I)
    s = re.sub(r"\b(RTX|GTX|RX)(?=\d)", r"\1 ", s, flags=re.I)
    s = re.sub(r"(\d)(Ti|SUPER|D)(?=\b|V2)", r"\1 \2", s, flags=re.I)
    s = re.sub(r"D\s*V2", "D V2", s, flags=re.I)
    s = re.sub(r"\bTI\b", "Ti", s)
    return s.strip()


def series(name: str, category: Optional[str]) -> str:
    """看板分组：rtx50 / rtx40 / rtx30 / other / professional，同对方页面。"""
    e = re.sub(r"\s+", "", name.upper())
    if category == "ai" or re.search(r"QUADRO|TESLA|RTXA\d|RTXPRO|RTX\d{4}ADA|RTXADA\d|PRO\d{4}", e):
        return "professional"
    for gen in ("50", "40", "30"):
        if re.search(rf"RTX{gen}\d{{2}}", e):
            return f"rtx{gen}"
    return "other"


def fetch_board() -> Dict[str, Any]:
    """请求一次对方接口，返回 ``{"status": ..., "items": [...]}``（已过滤、已去重）。"""
    try:
        resp = requests.get(API_URL, headers=_HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise BuybackError(f"回收价接口不可用：{exc}") from exc
    if not isinstance(payload, dict) or not payload.get("success") or not isinstance(payload.get("prices"), list):
        raise BuybackError("回收价接口返回格式不对")
    source, status = payload.get("source"), payload.get("status")
    if source not in _ACCEPTED_SOURCES:
        raise BuybackError(f"回收价接口来源不认识：{source}")
    if source == "data-hub:mina-buyback":
        if status in _EMPTY_STATUSES:
            return {"status": status, "items": []}
        if status != "ready":
            raise BuybackError(f"回收价接口状态异常：{status}")

    today = dt.datetime.now(_BEIJING).date()
    items: Dict[str, Dict[str, Any]] = {}
    for p in payload["prices"]:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str) or not isinstance(p.get("basePrice"), str):
            continue
        name = p["name"].strip()
        valid_until = None
        if p.get("validUntil") is not None:
            try:
                valid_until = dt.date.fromisoformat(str(p["validUntil"]))
            except ValueError:
                continue
            if valid_until < today:
                continue
        vram = _vram((p.get("specs") or {}).get("vram"))
        key = _model_key(name, vram)
        if not name or not key or key in items:
            continue
        price, is_floor = parse_price(p["basePrice"])
        items[key] = {
            "model": key,
            "name": name,
            "vram": vram,
            "category": (str(p["category"])[:16] if p.get("category") else None),
            "price_text": p["basePrice"].strip()[:32],
            "price": price,
            "is_floor": is_floor,
            "trend": (str(p["trend"])[:16] if p.get("trend") else None),
            "valid_until": valid_until,
        }
    return {"status": status or "ready", "items": list(items.values())}


def record_snapshot() -> Dict[str, Any]:
    """抓一次并落库。返回 ``{fetched_at, status, count, changed}``；``changed`` 是这次新开了
    几段价（新型号或改了价）。看板为空（撤下 / 过期 / 全被滤掉）时什么也不写。"""
    board = fetch_board()
    now = dt.datetime.now().replace(microsecond=0)
    changed = 0
    if board["items"]:
        with db.transaction() as cur:
            cur.execute(
                "SELECT b.id, b.model, b.price_text FROM buyback_prices b "
                "JOIN (SELECT MAX(id) AS id FROM buyback_prices WHERE source = %s GROUP BY model) m "
                "ON m.id = b.id",
                (SOURCE,),
            )
            latest = {r["model"]: r for r in cur.fetchall()}
            for it in board["items"]:
                prev = latest.get(it["model"])
                if prev and prev["price_text"] == it["price_text"]:
                    cur.execute(
                        "UPDATE buyback_prices SET name = %s, vram = %s, category = %s, trend = %s, "
                        "valid_until = %s, last_seen_at = %s WHERE id = %s",
                        (it["name"], it["vram"], it["category"], it["trend"], it["valid_until"], now, prev["id"]),
                    )
                    continue
                cur.execute(
                    "INSERT INTO buyback_prices (source, model, name, vram, category, price_text, price, "
                    "is_floor, trend, valid_until, first_seen_at, last_seen_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (SOURCE, it["model"], it["name"], it["vram"], it["category"], it["price_text"], it["price"],
                     int(it["is_floor"]), it["trend"], it["valid_until"], now, now),
                )
                changed += 1
    return {"fetched_at": now, "status": board["status"], "count": len(board["items"]), "changed": changed}


def last_fetched() -> Optional[dt.datetime]:
    return db.query_scalar(
        "SELECT MAX(last_seen_at) AS t FROM buyback_prices WHERE source = %s", (SOURCE,)
    )


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    return value.isoformat()


def _num(value: Any) -> Optional[float]:
    return float(value) if value is not None else None


def serialize(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "model": row["model"],
        "name": row["name"],
        "label": label(row["name"]),
        "series": series(row["name"], row["category"]),
        "vram": row["vram"],
        "category": row["category"],
        "price_text": row["price_text"],
        "price": _num(row["price"]),
        "is_floor": bool(row["is_floor"]),
        "trend": row["trend"],
        "valid_until": _iso(row["valid_until"]),
        "first_seen_at": _iso(row["first_seen_at"]),
        "last_seen_at": _iso(row["last_seen_at"]),
    }


def board() -> Dict[str, Any]:
    """最近一次抓到的整张看板，每个型号带上上一段价（``prev_price``），页面据此标涨跌。"""
    last = last_fetched()
    if not last:
        return {"fetched_at": None, "items": []}
    rows = db.query(
        "SELECT * FROM buyback_prices WHERE source = %s AND last_seen_at = %s ORDER BY id",
        (SOURCE, last),
    )
    prev: Dict[str, Dict[str, Any]] = {}
    models = [r["model"] for r in rows]
    if models:
        # 被新价顶掉的那一段不会再被推 last_seen_at，所以「早于这次」的最大 id 就是上一段
        for r in db.query(
            "SELECT p.model, p.price, p.price_text, p.last_seen_at FROM buyback_prices p "
            "JOIN (SELECT MAX(id) AS id FROM buyback_prices WHERE source = %s AND last_seen_at < %s "
            f"AND model IN ({', '.join(['%s'] * len(models))}) GROUP BY model) m ON m.id = p.id",
            (SOURCE, last, *models),
        ):
            prev[r["model"]] = r
    items = []
    for r in rows:
        item = serialize(r)
        p = prev.get(r["model"])
        item["prev_price"] = _num(p["price"]) if p else None
        item["prev_price_text"] = p["price_text"] if p else None
        items.append(item)
    return {"fetched_at": _iso(last), "items": items}


def history(model: str) -> List[Dict[str, Any]]:
    """一个型号的全部价段，旧的在前。"""
    rows = db.query(
        "SELECT * FROM buyback_prices WHERE source = %s AND model = %s ORDER BY id",
        (SOURCE, model),
    )
    return [serialize(r) for r in rows]


def _log_result(result: Dict[str, Any]) -> None:
    if result["changed"]:
        log.info("回收行情：%d 个型号，%d 个价有变化", result["count"], result["changed"])
    elif not result["count"]:
        log.info("回收行情：对方这会儿没有有效报价（%s），看板保持上一次", result["status"])


job = PeriodicJob(
    label="抓回收行情",
    setting_key=SETTING_ENABLED,
    interval=INTERVAL,
    retry=RETRY,
    run=record_snapshot,
    last_run=last_fetched,
    on_result=_log_result,
)
