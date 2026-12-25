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
  整张看板都会被滤空。
- 报价是字符串，``8xxx`` 这种带 x 的是下限（页面上写「起」），x 按 0 折成数。

存法：**每次抓取存一份完整快照**——``buyback_fetches`` 一次一行，``buyback_quotes`` 是那一次
看板上的每个型号，价没变也照存。哪一次看到了什么就是什么，回头能原样翻出任何一次的看板。
6 小时一次、二十来个型号，一年也就三万来行，不值得为省空间去做「没变就不存」。
抓到空看板（撤下 / 过期 / 全被滤掉）也记一行抓取（``item_count=0``），页面默认显示的是
**最近一次有报价的**那份，并标出最新一次是空的。认型号用归一化的键（大写、去掉空格符号、
带上显存），对方哪天把 RTX4090 改写成 RTX 4090 也接得上同一条历史。

**绑定型号、自动预计售价**：品牌型号字典里的显卡型号可以绑定一个行情型号（``gpu_models.buyback_model``
存的是这里的归一化键）。绑了的型号，预计售价就是行情的最新价——绑定那一刻写一次，之后每次抓到报价
在同一个事务里再写一次（``_sync_bound_prices``），所以 ``catalog.price_map`` 和前端读的仍是
``expected_price`` 这一列，估价那一整套不用知道行情的存在。绑定期间不许手改价（``options_api``
挡着），要手填先解绑。用店家的收货价当预计售价是用户定的口径；带 x 的下限价按下限计。这次报价里
没有这个型号（撤下了）或解析不出价时不动，留着上一次的价。

日元价值按**今天**的汇率现折（``fx.convert``，口径与全站一致），不落库：这是给人对照日站
价格看的，不是哪一天发生的交易，翻看旧快照时也按今天的汇率折。取不到汇率就给 None，不当零。

定时循环是与中行牌价共用的 ``src.periodic.PeriodicJob``，开关在「系统配置 → 回收行情」里。
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

import requests

from src import db
from src.fx import FxError, convert, get_rate
from src.periodic import PeriodicJob

log = logging.getLogger(__name__)

SOURCE = "cdgpu"
SOURCE_URL = "https://cdgpu.cn/"
API_URL = "https://cdgpu.cn/api/prices"
TIMEOUT = 12
SETTING_ENABLED = "buyback_schedule"
INTERVAL = dt.timedelta(hours=6)
RETRY = dt.timedelta(minutes=10)
SPARK_DAYS = 30  # 看板每行走势小图画多少天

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
    """抓一次，整张看板存成一份快照。返回 ``{fetched_at, status, count, changed}``；``changed`` 是
    与上一次有报价的抓取相比新出现或改了价的型号数。空看板也记一行抓取，只是没有报价行。"""
    board = fetch_board()
    now = dt.datetime.now().replace(microsecond=0)
    items = board["items"]
    with db.transaction() as cur:
        changed = 0
        if items:
            cur.execute(
                "SELECT q.model, q.price_text FROM buyback_quotes q JOIN "
                "(SELECT id FROM buyback_fetches WHERE source = %s AND item_count > 0 "
                "ORDER BY id DESC LIMIT 1) f ON f.id = q.fetch_id",
                (SOURCE,),
            )
            prev = {r["model"]: r["price_text"] for r in cur.fetchall()}
            changed = sum(1 for it in items if prev.get(it["model"]) != it["price_text"])
        cur.execute(
            "INSERT INTO buyback_fetches (source, fetched_at, status, item_count, changed_count) "
            "VALUES (%s, %s, %s, %s, %s)",
            (SOURCE, now, board["status"][:16], len(items), changed),
        )
        fetch_id = cur.lastrowid
        if items:
            cur.executemany(
                "INSERT INTO buyback_quotes (fetch_id, model, name, vram, category, price_text, price, "
                "is_floor, trend, valid_until) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [(fetch_id, it["model"], it["name"], it["vram"], it["category"], it["price_text"], it["price"],
                  int(it["is_floor"]), it["trend"], it["valid_until"]) for it in items],
            )
            _sync_bound_prices(cur, fetch_id)
    return {"fetched_at": now, "status": board["status"], "count": len(items), "changed": changed}


def _sync_bound_prices(cur, fetch_id: int) -> None:
    """把这次抓到的价写进绑定了行情的型号的预计售价。和存快照同一个事务：快照存进去了
    价却没跟上（或者反过来）的话，型号表上的价和看板对不上。"""
    cur.execute(
        "UPDATE gpu_models m JOIN buyback_quotes q ON q.model = m.buyback_model AND q.fetch_id = %s "
        "SET m.expected_price = q.price WHERE q.price IS NOT NULL",
        (fetch_id,),
    )


def latest_quote(model: str) -> Optional[Dict[str, Any]]:
    """这个行情型号在最近一次有报价的抓取里的那一行，没有就 None。绑定时用它校验并取价。"""
    return db.query_one(
        "SELECT q.model, q.name, q.price FROM buyback_quotes q JOIN "
        "(SELECT id FROM buyback_fetches WHERE source = %s AND item_count > 0 ORDER BY id DESC LIMIT 1) f "
        "ON f.id = q.fetch_id WHERE q.model = %s",
        (SOURCE, model),
    )


def last_fetched() -> Optional[dt.datetime]:
    return db.query_scalar(
        "SELECT MAX(fetched_at) AS t FROM buyback_fetches WHERE source = %s", (SOURCE,)
    )


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    return value.isoformat()


def _num(value: Any) -> Optional[float]:
    return float(value) if value is not None else None


def _serialize_fetch(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    return {
        "id": row["id"],
        "fetched_at": _iso(row["fetched_at"]),
        "status": row["status"],
        "item_count": int(row["item_count"]),
        "changed_count": int(row["changed_count"]),
    }


def _today_rate() -> Optional[Dict[str, Any]]:
    """折日元用的今日汇率，取不到就 None（日元那一列显示「—」，不当零）。"""
    try:
        r = get_rate(dt.date.today())
    except FxError as exc:
        log.warning("回收行情：取不到今日汇率，日元价值不显示：%s", exc)
        return None
    return {"rate": r["rate"], "rate_date": r["rate_date"].isoformat(), "source": r["source"], "stale": r["stale"]}


def _jpy(price: Any, fx: Optional[Dict[str, Any]]) -> Optional[float]:
    if price is None or not fx:
        return None
    value = convert(price, "CNY", "JPY", fx["rate"])
    return float(round(value)) if value is not None else None


def serialize(row: Dict[str, Any], fx: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "model": row["model"],
        "name": row["name"],
        "label": label(row["name"]),
        "series": series(row["name"], row["category"]),
        "vram": row["vram"],
        "category": row["category"],
        "price_text": row["price_text"],
        "price": _num(row["price"]),
        "price_jpy": _jpy(row["price"], fx),
        "is_floor": bool(row["is_floor"]),
        "trend": row["trend"],
        "valid_until": _iso(row["valid_until"]),
    }


def board(fetch_id: Optional[int] = None) -> Dict[str, Any]:
    """某一次抓取的整张看板；不给 ``fetch_id`` 就是最近一次有报价的那次（页面只看这个）。
    每个型号带上前一次有报价的抓取里的价（``prev_price``，页面据此标涨跌）和走势小图的点。"""
    latest = db.query_one(
        "SELECT * FROM buyback_fetches WHERE source = %s ORDER BY id DESC LIMIT 1", (SOURCE,)
    )
    if fetch_id is None:
        fetch = db.query_one(
            "SELECT * FROM buyback_fetches WHERE source = %s AND item_count > 0 ORDER BY id DESC LIMIT 1",
            (SOURCE,),
        )
    else:
        fetch = db.query_one(
            "SELECT * FROM buyback_fetches WHERE source = %s AND id = %s", (SOURCE, fetch_id)
        )
    fx = _today_rate()
    out = {"fetch": _serialize_fetch(fetch), "latest": _serialize_fetch(latest), "fx": fx, "items": []}
    if not fetch:
        return out
    rows = db.query("SELECT * FROM buyback_quotes WHERE fetch_id = %s ORDER BY id", (fetch["id"],))
    prev = {
        r["model"]: r for r in db.query(
            "SELECT q.model, q.price, q.price_text FROM buyback_quotes q JOIN "
            "(SELECT id FROM buyback_fetches WHERE source = %s AND item_count > 0 AND id < %s "
            "ORDER BY id DESC LIMIT 1) f ON f.id = q.fetch_id",
            (SOURCE, fetch["id"]),
        )
    }
    spark = _spark(fetch, [r["model"] for r in rows])
    for r in rows:
        item = serialize(r, fx)
        p = prev.get(r["model"])
        item["prev_price"] = _num(p["price"]) if p else None
        item["prev_price_text"] = p["price_text"] if p else None
        item["spark"] = spark.get(r["model"], [])
        out["items"].append(item)
    return out


def _spark(fetch: Dict[str, Any], models: List[str]) -> Dict[str, List[List[Any]]]:
    """看板每行的走势小图：这个型号在 ``SPARK_DAYS`` 天内（截到这次抓取）每次抓取的价，
    ``[时间, 价]``，旧的在前。一次查完整张看板，不逐行查。"""
    if not models:
        return {}
    since = fetch["fetched_at"] - dt.timedelta(days=SPARK_DAYS)
    out: Dict[str, List[List[Any]]] = {}
    for r in db.query(
        "SELECT q.model, q.price, f.fetched_at FROM buyback_quotes q JOIN buyback_fetches f ON f.id = q.fetch_id "
        "WHERE f.source = %s AND f.id <= %s AND f.fetched_at >= %s AND q.price IS NOT NULL "
        f"AND q.model IN ({', '.join(['%s'] * len(models))}) ORDER BY f.id",
        (SOURCE, fetch["id"], since, *models),
    ):
        out.setdefault(r["model"], []).append([_iso(r["fetched_at"]), _num(r["price"])])
    return out


def history(model: str) -> List[Dict[str, Any]]:
    """一个型号在每一次抓取里的价，旧的在前。"""
    rows = db.query(
        "SELECT q.*, f.fetched_at FROM buyback_quotes q JOIN buyback_fetches f ON f.id = q.fetch_id "
        "WHERE f.source = %s AND q.model = %s ORDER BY f.id",
        (SOURCE, model),
    )
    return [{**serialize(r), "fetched_at": _iso(r["fetched_at"])} for r in rows]


def _log_result(result: Dict[str, Any]) -> None:
    if result["count"]:
        log.info("回收行情：已存 %d 个型号，%d 个价有变化", result["count"], result["changed"])
    else:
        log.info("回收行情：对方这会儿没有有效报价（%s），已记下这次空看板", result["status"])


job = PeriodicJob(
    label="抓回收行情",
    setting_key=SETTING_ENABLED,
    interval=INTERVAL,
    retry=RETRY,
    run=record_snapshot,
    last_run=last_fetched,
    on_result=_log_result,
)
