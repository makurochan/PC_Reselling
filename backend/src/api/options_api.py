# -*- coding: utf-8 -*-
"""枚举与字典：状态、分类、币种、品牌、型号（含预计售价）、规格（内存容量与它的价表）、购买平台，
以及归属人 / 出资人的候选。

枚举的中日英三套文案在**前端** i18n 里，后端只发 key。理由：加一门语言不该需要
改后端并重启；而后端发中文、前端再翻译，等于同一份文案维护两遍。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from src import buyback, cards, db, people
from src.auth import require_auth
from src.schema import (
    CARD_STATUSES,
    CATALOG_CATEGORIES,
    PRICED_CATEGORIES,
    SPEC_PRICED_CATEGORIES,
    CURRENCIES,
    DEVICE_PART_TYPES,
    FUND_DRAW_CATEGORIES,
    FUND_SOURCES,
    MEDIA_CATEGORIES,
    POOL_CURRENCY,
)

router = APIRouter(prefix="/options", tags=["options"], dependencies=[Depends(require_auth)])


class BrandPayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    category: str = "gpu"
    sort_order: int = 0


class PlatformPayload(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    sort_order: int = 0


class ModelPayload(BaseModel):
    # 型号独立于品牌，按部件类型分（RTX 4090 / i9-13900K）。原来还有个「默认显存」，显存那一栏
    # 改成核心编号之后就没意义了——核心编号是一张卡一个，给不出按型号的默认值。
    name: str = Field(min_length=1, max_length=128)
    category: str = "gpu"
    # 预计售价：人民币、单件（见 src.catalog）
    expected_price: Optional[Decimal] = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    sort_order: int = 0
    # 建的同时绑定回收行情（看板卡片上的「加入型号」），预计售价随即取行情价，上面那个价不用
    buyback_model: Optional[str] = Field(default=None, max_length=80)


class ModelBindingPayload(BaseModel):
    """绑定的回收行情型号键（看板行上的 model）；None 表示解绑，解绑后价留着当前值、可以手改。"""
    buyback_model: Optional[str] = Field(default=None, max_length=80)


class ModelPricePayload(BaseModel):
    # 只改价不改名：货上存的是名字，改名等于让用过它的货全部和字典断开（见 src.catalog）
    expected_price: Optional[Decimal] = Field(default=None, ge=0, max_digits=14, decimal_places=2)


class ModelFlagsPayload(BaseModel):
    """置顶 / 可选两个开关，只给了的才改。和改价分开一个接口：改价那边 None 表示清掉价，
    混在一起的话只想拨个开关也得把价原样带回来。"""
    is_pinned: Optional[bool] = None
    is_selectable: Optional[bool] = None


class SpecPayload(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    category: str = "ram"
    sort_order: int = 0


class SpecPricePayload(BaseModel):
    """型号 × 规格这一格的预计售价；None 表示清掉这一格。"""
    model_id: int = Field(gt=0)
    spec_id: int = Field(gt=0)
    expected_price: Optional[Decimal] = Field(default=None, ge=0, max_digits=14, decimal_places=2)


def _category(value: str) -> str:
    value = (value or "").strip()
    if value not in CATALOG_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"未知的部件类型：{value}")
    return value


# 置顶 / 可选只影响录入下拉（前端 meta.pickableModelsOf）：「品牌型号」页照样列出全部，
# 关掉「可选」也不动已经录了这个型号的货——货上存的是名字，与删字典同一个道理
_MODEL_COLUMNS = "id, category, name, expected_price, is_pinned, is_selectable, buyback_model, sort_order"


def _model_out(row: Dict[str, Any]) -> Dict[str, Any]:
    price = row.get("expected_price")
    return {
        **row,
        "expected_price": float(price) if price is not None else None,
        "is_pinned": bool(row.get("is_pinned")),
        "is_selectable": bool(row.get("is_selectable", True)),
    }


@router.get("/enums")
def enums():
    return {
        "statuses": CARD_STATUSES,
        "media_categories": MEDIA_CATEGORIES,
        "device_part_types": DEVICE_PART_TYPES,
        # 品牌 / 型号字典的分类（= 部件类型），顺序即「品牌型号」页的标签页顺序
        "catalog_categories": CATALOG_CATEGORIES,
        # 其中哪几类估预计售价（目前只有显卡），别的类型在页面上不摆预计售价
        "priced_categories": PRICED_CATEGORIES,
        # 其中价由型号 × 规格一起定的（内存）：规格只能下拉选，价在「品牌型号」页按格子填
        "spec_priced_categories": SPEC_PRICED_CATEGORIES,
        # 购买平台不在这里：它已经是字典表，走 /options/platforms
        "currencies": CURRENCIES,
        "fund_sources": FUND_SOURCES,
        "fund_draw_categories": FUND_DRAW_CATEGORIES,
        "pool_currency": POOL_CURRENCY,
    }


@router.get("/brands")
def list_brands():
    """全部类型的品牌，带 category，前端按类型分开用（meta.brandsOf）。"""
    return {
        "items": db.query(
            "SELECT id, category, name, sort_order FROM gpu_brands ORDER BY category, sort_order, name"
        )
    }


@router.post("/brands")
def create_brand(payload: BrandPayload):
    name = payload.name.strip()
    category = _category(payload.category)
    existing = db.query_one(
        "SELECT id, category, name, sort_order FROM gpu_brands WHERE category = %s AND name = %s",
        (category, name))
    if existing:
        # 重复添加不报错，把已有的那条还回去——用户根本不需要知道刚才发生过一次重复
        return existing
    # 不指定顺序就排到这一类的最后，理由同购买平台：新加的不该插进列表中间
    sort_order = payload.sort_order or int(db.query_scalar(
        "SELECT COALESCE(MAX(sort_order), -1) + 1 AS n FROM gpu_brands WHERE category = %s",
        (category,), default=0) or 0)
    brand_id = db.insert(
        "INSERT INTO gpu_brands (category, name, sort_order) VALUES (%s, %s, %s)",
        (category, name, sort_order))
    return {"id": brand_id, "category": category, "name": name, "sort_order": sort_order}


@router.delete("/brands/{brand_id}")
def delete_brand(brand_id: int):
    """只删字典，不碰已经录进去的货（理由同购买平台，见 delete_platform）。"""
    db.execute("DELETE FROM gpu_brands WHERE id = %s", (brand_id,))
    return {"ok": True}


@router.get("/models")
def list_models():
    """全部类型的型号，带 category 与预计售价。录入下拉与「品牌型号」页用的是同一份。"""
    rows = db.query(
        f"SELECT {_MODEL_COLUMNS} FROM gpu_models "
        "ORDER BY category, sort_order, name"
    )
    return {"items": [_model_out(r) for r in rows]}


@router.post("/models")
def create_model(payload: ModelPayload):
    name = payload.name.strip()
    category = _category(payload.category)
    existing = db.query_one(
        f"SELECT {_MODEL_COLUMNS} FROM gpu_models "
        "WHERE category = %s AND name = %s", (category, name))
    if payload.buyback_model and category != "gpu":
        raise HTTPException(status_code=400, detail="只有显卡型号能绑定回收行情")
    if existing:
        # 字典里已经有同名的：看板上点「加入型号」时就是把它绑上
        return _bind(existing["id"], payload.buyback_model) if payload.buyback_model else _model_out(existing)
    model_id = db.insert(
        "INSERT INTO gpu_models (category, name, expected_price, sort_order) VALUES (%s, %s, %s, %s)",
        (category, name, payload.expected_price, payload.sort_order),
    )
    if payload.buyback_model:
        return _bind(model_id, payload.buyback_model)
    return _model_out({"id": model_id, "category": category, "name": name,
                       "expected_price": payload.expected_price, "is_pinned": False, "is_selectable": True,
                       "buyback_model": None, "sort_order": payload.sort_order})


@router.put("/models/{model_id}")
def update_model_price(model_id: int, payload: ModelPricePayload):
    """改预计售价。不触发任何重算：预计利润是读的时候现算的，不落库。
    绑定了回收行情的不许改：价每次抓取都会被行情覆盖，手改了也留不住（src/buyback.py）。"""
    bound = db.query_scalar("SELECT buyback_model FROM gpu_models WHERE id = %s", (model_id,))
    if bound:
        raise HTTPException(status_code=400, detail="这个型号绑定了回收行情，预计售价自动跟随；要手填请先解绑")
    if not db.execute("UPDATE gpu_models SET expected_price = %s WHERE id = %s",
                      (payload.expected_price, model_id)):
        # 值没变时 affected rows 也是 0，再确认一下是不是真的不存在
        if not db.query_one("SELECT id FROM gpu_models WHERE id = %s", (model_id,)):
            raise HTTPException(status_code=404, detail="型号不存在")
    row = db.query_one(
        f"SELECT {_MODEL_COLUMNS} FROM gpu_models WHERE id = %s",
        (model_id,))
    return _model_out(row)


def _bind(model_id: int, key: Optional[str]) -> Dict[str, Any]:
    """绑定 / 解绑回收行情。绑定时当场把预计售价改成行情的最新价，不等下一次抓取；
    行情里这会儿查不到这个型号就拒绝，免得绑上一个永远不会来价的键。"""
    row = db.query_one("SELECT category FROM gpu_models WHERE id = %s", (model_id,))
    if not row:
        raise HTTPException(status_code=404, detail="型号不存在")
    key = (key or "").strip() or None
    if key is None:
        db.execute("UPDATE gpu_models SET buyback_model = NULL WHERE id = %s", (model_id,))
    else:
        if row["category"] != "gpu":
            raise HTTPException(status_code=400, detail="只有显卡型号能绑定回收行情")
        quote = buyback.latest_quote(key)
        if not quote:
            raise HTTPException(status_code=400, detail=f"回收行情里没有这个型号：{key}")
        if quote["price"] is not None:
            db.execute("UPDATE gpu_models SET buyback_model = %s, expected_price = %s WHERE id = %s",
                       (key, quote["price"], model_id))
        else:
            db.execute("UPDATE gpu_models SET buyback_model = %s WHERE id = %s", (key, model_id))
    return _model_out(db.query_one(f"SELECT {_MODEL_COLUMNS} FROM gpu_models WHERE id = %s", (model_id,)))


@router.put("/models/{model_id}/binding")
def update_model_binding(model_id: int, payload: ModelBindingPayload):
    return _bind(model_id, payload.buyback_model)


@router.put("/models/{model_id}/flags")
def update_model_flags(model_id: int, payload: ModelFlagsPayload):
    """拨置顶 / 可选开关。"""
    sets, params = [], []
    for column in ("is_pinned", "is_selectable"):
        value = getattr(payload, column)
        if value is not None:
            sets.append(f"{column} = %s")
            params.append(int(value))
    if sets:
        db.execute(f"UPDATE gpu_models SET {', '.join(sets)} WHERE id = %s", (*params, model_id))
    row = db.query_one(f"SELECT {_MODEL_COLUMNS} FROM gpu_models WHERE id = %s", (model_id,))
    if not row:
        raise HTTPException(status_code=404, detail="型号不存在")
    return _model_out(row)


@router.delete("/models/{model_id}")
def delete_model(model_id: int):
    db.execute("DELETE FROM gpu_models WHERE id = %s", (model_id,))
    return {"ok": True}


def _spec_category(value: str) -> str:
    value = _category(value)
    if value not in SPEC_PRICED_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"这一类没有规格字典：{value}")
    return value


@router.get("/specs")
def list_specs():
    """全部规格（目前只有内存容量），带 category，前端经 meta.specsOf 按类型取。"""
    return {
        "items": db.query(
            "SELECT id, category, name, sort_order FROM catalog_specs ORDER BY category, sort_order, id"
        )
    }


@router.post("/specs")
def create_spec(payload: SpecPayload):
    name = payload.name.strip()
    category = _spec_category(payload.category)
    existing = db.query_one(
        "SELECT id, category, name, sort_order FROM catalog_specs WHERE category = %s AND name = %s",
        (category, name))
    if existing:
        return existing
    # 排到最后，理由同品牌。容量有天然的大小顺序，但规格不止容量这一种，不在这里猜
    sort_order = payload.sort_order or int(db.query_scalar(
        "SELECT COALESCE(MAX(sort_order), -1) + 1 AS n FROM catalog_specs WHERE category = %s",
        (category,), default=0) or 0)
    spec_id = db.insert(
        "INSERT INTO catalog_specs (category, name, sort_order) VALUES (%s, %s, %s)",
        (category, name, sort_order))
    return {"id": spec_id, "category": category, "name": name, "sort_order": sort_order}


@router.delete("/specs/{spec_id}")
def delete_spec(spec_id: int):
    """只删字典（连同这一列的价格，外键级联），已录的部件上的容量原样留着。"""
    db.execute("DELETE FROM catalog_specs WHERE id = %s", (spec_id,))
    return {"ok": True}


@router.get("/spec-prices")
def list_spec_prices():
    """型号 × 规格的价表，只有填了价的格子。"""
    rows = db.query("SELECT model_id, spec_id, expected_price FROM catalog_spec_prices")
    return {"items": [{**r, "expected_price": float(r["expected_price"])} for r in rows]}


@router.put("/spec-prices")
def set_spec_price(payload: SpecPricePayload):
    """填 / 改 / 清一格。不触发任何重算，理由同 update_model_price。"""
    model = db.query_one("SELECT category FROM gpu_models WHERE id = %s", (payload.model_id,))
    spec = db.query_one("SELECT category FROM catalog_specs WHERE id = %s", (payload.spec_id,))
    if not model or not spec:
        raise HTTPException(status_code=404, detail="型号或规格不存在")
    # 跨类型配对（显卡型号 × 内存容量）查价时永远对不上，存进去只是一条死数据
    if model["category"] != spec["category"]:
        raise HTTPException(status_code=400, detail="型号与规格不属于同一类")
    if payload.expected_price is None:
        db.execute("DELETE FROM catalog_spec_prices WHERE model_id = %s AND spec_id = %s",
                   (payload.model_id, payload.spec_id))
    else:
        db.execute(
            "INSERT INTO catalog_spec_prices (model_id, spec_id, expected_price) VALUES (%s, %s, %s) "
            "ON DUPLICATE KEY UPDATE expected_price = VALUES(expected_price)",
            (payload.model_id, payload.spec_id, payload.expected_price))
    return {
        "model_id": payload.model_id, "spec_id": payload.spec_id,
        "expected_price": float(payload.expected_price) if payload.expected_price is not None else None,
    }


@router.get("/models/stock")
def model_stock(category: str = Query(...)):
    """某一类下每个型号**手上还没处理**的货：几件、单卡的成本合计。

    「品牌型号」页拿它和预计售价现算预计收入 / 预计利润——价格边敲边算，不必每敲一位
    就请求一次。单卡有自己的成本，能估利润；整机里的部件没有单件成本（总价不往部件上摊，
    见 src.devices），只算件数与预计收入。草稿不算。名字按小写归并，与 catalog.lookup 一致。
    按规格定价的类型（内存）另给 ``specs``：这个型号下每种规格各几件（小写名字 → 件数，
    没选规格的记在空串下），页面按格子里的价逐个乘。
    """
    category = _category(category)
    by_spec = category in SPEC_PRICED_CATEGORIES
    stock: Dict[str, Dict[str, Any]] = {}

    def slot(model: Any) -> Dict[str, Any]:
        return stock.setdefault(str(model).strip().lower(), {
            "cards": 0, "parts": 0, "cards_cost_cny": Decimal("0"), "cards_cost_incomplete": False,
            "specs": {},
        })

    if category == "gpu":
        for row in db.query(
            "SELECT * FROM cards WHERE is_draft = 0 AND model IS NOT NULL AND TRIM(model) <> ''"
        ):
            if cards.is_settled(row):
                continue
            item = slot(row["model"])
            item["cards"] += 1
            cost = cards.compute_money(row)["cost_total_cny"]
            if cost is None:
                item["cards_cost_incomplete"] = True
            else:
                item["cards_cost_cny"] += Decimal(str(cost))
    for row in db.query(
        "SELECT p.model, p.spec, p.quantity, p.sale_amount, p.status FROM device_parts p "
        "JOIN devices d ON d.id = p.device_id "
        "WHERE d.is_draft = 0 AND p.part_type = %s AND p.model IS NOT NULL AND TRIM(p.model) <> ''",
        (category,),
    ):
        if cards.is_settled(row):
            continue
        item = slot(row["model"])
        qty = int(row.get("quantity") or 1)
        item["parts"] += qty
        if by_spec:
            spec = str(row.get("spec") or "").strip().lower()
            item["specs"][spec] = item["specs"].get(spec, 0) + qty

    return {"items": {
        key: {
            "cards": v["cards"],
            "parts": v["parts"],
            # 缺汇率的卡成本折不出来：合计给 None，页面显示「—」而不是一个偏低的成本
            "cards_cost_cny": None if v["cards_cost_incomplete"] else float(v["cards_cost_cny"]),
            "specs": v["specs"],
        }
        for key, v in stock.items()
    }}


@router.get("/platforms")
def list_platforms():
    """购买平台字典。和品牌一样是用户自己维护的清单，不是写死的枚举。"""
    return {
        "items": db.query(
            "SELECT id, name, sort_order FROM source_platforms ORDER BY sort_order, name"
        )
    }


@router.post("/platforms")
def create_platform(payload: PlatformPayload):
    name = payload.name.strip()
    existing = db.query_one(
        "SELECT id, name, sort_order FROM source_platforms WHERE name = %s", (name,)
    )
    if existing:
        # 重复添加不报错，把已有那条还回去——与品牌 / 型号同一套处理
        return existing
    # 不指定顺序就排到最后。内置的三个占了 0/1/2，新加的若也用 0，排序时会按名字插到
    # 它们中间——刚加完的平台出现在列表当中，看着像加错了地方。
    sort_order = payload.sort_order or int(
        db.query_scalar("SELECT COALESCE(MAX(sort_order), -1) + 1 AS n FROM source_platforms", default=0) or 0
    )
    platform_id = db.insert(
        "INSERT INTO source_platforms (name, sort_order) VALUES (%s, %s)",
        (name, sort_order),
    )
    return {"id": platform_id, "name": name, "sort_order": sort_order}


@router.delete("/platforms/{platform_id}")
def delete_platform(platform_id: int):
    """删平台只动字典，不碰已经录进卡片 / 整机的那个值。

    那些行上存的是平台名字符串，字典里没有它了也照常显示、照常统计——删掉的含义是
    「以后不再从这儿买」，不是「过去那些交易不算数」。
    """
    db.execute("DELETE FROM source_platforms WHERE id = %s", (platform_id,))
    return {"ok": True}


@router.get("/people")
def list_people():
    """归属人 / 出资人的候选：用户系统里的全部账号（见 src.people）。

    所有登录的人都能读（各处下拉都要用），只给 id / 显示名 / 用户名 / 是否启用，不含任何
    登录相关的字段。停用的人也在里面：历史货上的归属人要靠它显示名字，挑不挑由前端决定。
    加人、改名在「系统配置 → 用户」，那里是管理员才能进的。
    """
    return {"items": people.candidates()}


@router.get("/used-brands")
def used_brands():
    """卡片表里**实际出现过**的品牌，给列表页的筛选下拉用。

    和 /brands 的区别：那个是可选清单（含还没买过的品牌），这个是已有数据。
    筛选下拉里列一堆筛出来必定为空的选项，只会让人以为系统坏了。
    """
    rows = db.query(
        "SELECT brand, COUNT(*) AS count FROM cards "
        "WHERE brand IS NOT NULL AND brand <> '' GROUP BY brand ORDER BY count DESC, brand"
    )
    return {"items": rows}
