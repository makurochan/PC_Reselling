# -*- coding: utf-8 -*-
"""用户管理（系统配置 → 用户，仅管理员）。

本系统的权限只有两档：管理员（系统配置里那些会改全局的东西）和普通用户（其余全部）。
货、资金池不按用户隔离（谁都能看、能改），但**用户就是归属人 / 出资人的名单**：货是谁的、
钱从谁的池里扣，选的都是这里的账号，库里存的是用户 id（见 src.people）。所以：

- **改用户名、改显示名随便改**，账不受影响——认人认的是 id，各处显示的名字现查。
- **显示名（没填就是用户名）在用户之间不许重复**：列表上的归属人标签、资金池的按人汇总
  只显示这个名字，两个同名的人在那些地方分不开。
- **名下还有货或钱的人删不掉**（库里的外键也是 RESTRICT），不再用了就停用：历史货照旧
  显示他的名字，只是下拉里不再出现。
- 出资人可以从来不登录：建号时不给密码（也不绑门户）就是只当名单用的人。

三条护栏，少一条都会把人锁在门外：

- **不能对自己做「停用 / 取消管理员 / 删除」**：点下去的那一刻自己的令牌就作废了，
  而能把它改回来的页面正是刚刚失去权限的这个。
- **至少留一个启用中的管理员**：否则再没有人进得了系统配置，只能去库里手改。
- **凡是「从此不该再让旧令牌进来」的改动都让 token_version +1**：重置密码、停用、
  强制下线。令牌默认永不过期（auth.py），不 +1 的话停用之前签出去的那张照样能用。

门户单点登录建的号没有本地密码（security.NO_PASSWORD），这里重置一次密码它就能两种方式登录。

**合并**（``merge``）：同一个人有了两个号（比如先手建了一个只当名单用的，后来他从门户登录
又自动建了一个），名下的货和钱分在两边，资金池也就成了两个池子。合并把被并的那个号名下的
全部东西改挂到保留的号上，再删掉被并的号：

- 搬的是 ``people.REFERENCES`` 那五列加上 ``owner_set_by``。后者不搬的话，被并的人当初改过
  归属的那些货，「改归属的人」就指向一个不存在的 id，等于没人能替他改回来。
- 保留的号自己的用户名、密码、显示名、权限一概不动——合并是「账归到一起」，不是「两份资料
  取并集」，想要被并那个号的名字，合并后在编辑里改。
- **保留哪一个由门户绑定决定，不由调用方决定**：两个都没绑门户，保留调用方选的 ``with_id``；
  只有一个绑了门户，保留绑了的那个——这个人往后从门户登录，进的必须是合并后的号，而绑定认的是
  门户的 sub，改挂绑定等于替人改绑（identity.py 不做这件事，这里也不做）。**两个都绑了门户
  的不许合并**：那是门户里的两个账号，留哪个都会让另一个下次登录时自动重建一个空号，
  这得先在门户那边理清楚。
- 被并的号随即删除，它签出去的令牌在下一个请求就 401。护栏与删除相同：不能把自己并掉，
  不能并掉最后一个启用中的管理员。
- 两个人的扣款与注资合进了同一个池子，先进先出的顺序整个变了，所以事后必须 ``funds.rebuild()``。
  货的归属人与它扣款的出资人是一起换的，二者依旧一致，不需要再逐件 sync。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from src import db, funds, people
from src.auth import USER_COLUMNS, public_user, require_admin
from src.portal_sso import identity
from src.security import NO_PASSWORD, hash_password

router = APIRouter(prefix="/users", tags=["users"], dependencies=[Depends(require_admin)])


class UserCreatePayload(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    # 不给 = 没有本地密码，只能从门户登录（先建好同名账号再让他从门户进来就是这种）
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)
    display_name: Optional[str] = Field(default=None, max_length=64)
    is_admin: bool = False


class UserUpdatePayload(BaseModel):
    username: Optional[str] = Field(default=None, min_length=1, max_length=64)
    display_name: Optional[str] = Field(default=None, max_length=64)
    is_admin: Optional[bool] = None
    is_active: Optional[bool] = None


class PasswordPayload(BaseModel):
    password: str = Field(min_length=8, max_length=128)


class MergePayload(BaseModel):
    with_id: int = Field(gt=0)   # 和路径上的 user_id 合并的那个号；谁留谁删见模块文档


def _ts(value) -> Optional[str]:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else None


def _serialize(row: dict, bound: dict) -> dict:
    return {
        **public_user(row),
        "is_active": bool(row["is_active"]),
        "portal_username": bound.get(int(row["id"])),   # None = 没绑门户
        "last_login_at": _ts(row["last_login_at"]),
        "last_active_at": _ts(row["last_active_at"]),
        "created_at": _ts(row["created_at"]),
    }


def _get(user_id: int) -> dict:
    row = db.query_one(f"SELECT {USER_COLUMNS} FROM users WHERE id = %s", (user_id,))
    if not row:
        raise HTTPException(status_code=404, detail="用户不存在")
    return row


def _one(user_id: int) -> dict:
    return _serialize(_get(user_id), identity.bound_users())


def _clean_name(raw: str) -> str:
    name = (raw or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="用户名不能为空")
    return name


def _name_taken(name: str, exclude_id: int = 0) -> bool:
    # username 列是 _ci 排序规则，Admin 与 admin 算重名——这里的判断与唯一索引同一口径
    return db.query_one("SELECT id FROM users WHERE username = %s AND id <> %s",
                        (name, exclude_id)) is not None


def _check_shown_name(username: str, display_name: Optional[str], exclude_id: int = 0) -> None:
    """显示出来的名字不能和别人撞（理由见模块文档）。与 people.shown_name 同一个口径。"""
    shown = (display_name or "").strip() or username
    other = db.query_one(
        f"SELECT username FROM users WHERE {people.SHOWN_NAME_SQL} = %s AND id <> %s LIMIT 1",
        (shown, exclude_id))
    if other:
        raise HTTPException(
            status_code=400,
            detail=f"「{shown}」已经是用户 {other['username']} 显示的名字，归属人里会分不清是谁，请换一个显示名")


def _other_admins(user_id: int) -> int:
    return int(db.query_scalar(
        "SELECT COUNT(*) AS c FROM users WHERE is_admin = 1 AND is_active = 1 AND id <> %s",
        (user_id,), default=0) or 0)


def _guard_admin_loss(row: dict, me: int, action: str) -> None:
    """row 这个人即将失去「启用中的管理员」身份时调。"""
    if int(row["id"]) == me:
        raise HTTPException(status_code=400, detail=f"不能{action}自己的账号")
    if row["is_admin"] and row["is_active"] and _other_admins(row["id"]) == 0:
        raise HTTPException(status_code=400, detail=f"这是最后一个启用中的管理员，不能{action}")


@router.get("")
def list_users():
    rows = db.query(f"SELECT {USER_COLUMNS} FROM users ORDER BY id")
    bound = identity.bound_users()
    return [_serialize(r, bound) for r in rows]


@router.post("")
def create_user(payload: UserCreatePayload):
    name = _clean_name(payload.username)
    if _name_taken(name):
        raise HTTPException(status_code=400, detail=f"用户名 {name} 已存在")
    _check_shown_name(name, payload.display_name)
    user_id = db.insert(
        "INSERT INTO users (username, password_hash, display_name, is_active, is_admin) "
        "VALUES (%s, %s, %s, 1, %s)",
        (name, hash_password(payload.password) if payload.password else NO_PASSWORD,
         (payload.display_name or "").strip() or None, 1 if payload.is_admin else 0),
    )
    return _one(user_id)


@router.put("/{user_id}")
def update_user(user_id: int, payload: UserUpdatePayload, claims: dict = Depends(require_admin)):
    row = _get(user_id)
    me = int(claims["user_id"])
    sets, params = [], []

    if payload.username is not None or payload.display_name is not None:
        # 改哪一个都可能让显示出来的名字变掉，按改完之后的样子比
        _check_shown_name(
            _clean_name(payload.username) if payload.username is not None else row["username"],
            payload.display_name if payload.display_name is not None else row["display_name"],
            user_id)
    if payload.username is not None:
        name = _clean_name(payload.username)
        if name != row["username"]:
            if _name_taken(name, user_id):
                raise HTTPException(status_code=400, detail=f"用户名 {name} 已存在")
            # 改名不作废令牌：令牌里的 username 只是展示用，认人认的是 sub（用户 id）。
            # 名下的货和钱也不用动——它们挂的同样是 id
            sets.append("username = %s")
            params.append(name)
    if payload.display_name is not None:
        sets.append("display_name = %s")
        params.append(payload.display_name.strip() or None)
    if payload.is_admin is not None and bool(payload.is_admin) != bool(row["is_admin"]):
        if not payload.is_admin:
            _guard_admin_loss(row, me, "取消管理员")
        sets.append("is_admin = %s")
        params.append(1 if payload.is_admin else 0)
    if payload.is_active is not None and bool(payload.is_active) != bool(row["is_active"]):
        if not payload.is_active:
            _guard_admin_loss(row, me, "停用")
            # 停用必须作废已签发的令牌，否则那张永不过期的票还能一直用下去
            sets.append("token_version = token_version + 1")
        sets.append("is_active = %s")
        params.append(1 if payload.is_active else 0)

    if sets:
        db.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = %s", (*params, user_id))
    return _one(user_id)


@router.post("/{user_id}/password")
def reset_password(user_id: int, payload: PasswordPayload):
    _get(user_id)
    # 与「改自己的密码」同一个道理：只换哈希不动版本号，泄露出去的令牌照样能用
    db.execute(
        "UPDATE users SET password_hash = %s, token_version = token_version + 1 WHERE id = %s",
        (hash_password(payload.password), user_id),
    )
    return _one(user_id)


@router.post("/{user_id}/revoke")
def revoke_sessions(user_id: int):
    """强制下线：这个人所有设备上的登录全部作废，下一个请求就 401。"""
    _get(user_id)
    db.execute("UPDATE users SET token_version = token_version + 1 WHERE id = %s", (user_id,))
    return _one(user_id)


@router.delete("/{user_id}")
def delete_user(user_id: int, claims: dict = Depends(require_admin)):
    row = _get(user_id)
    _guard_admin_loss(row, int(claims["user_id"]), "删除")
    # 名下有货有钱的人删了，那些货就没了主人、扣款没了池子——账会整个变样。外键也会拦，
    # 这里先拦一道，说清楚挂着什么、该怎么办
    held = people.reference_counts(user_id)
    if held:
        raise HTTPException(
            status_code=400,
            detail=f"{people.shown_name(row)} 名下还有 {'、'.join(held)}，不能删除。不再使用的话停用即可，历史账目照常显示他的名字")
    # 门户绑定随外键级联删掉
    db.execute("DELETE FROM users WHERE id = %s", (user_id,))
    return {"ok": True}


@router.post("/{user_id}/merge")
def merge_user(user_id: int, payload: MergePayload, claims: dict = Depends(require_admin)):
    """user_id 与 with_id 合成一个号：删掉的那个名下的货和钱全部改挂到留下的那个上。
    谁留谁删由门户绑定决定，规则见模块文档。"""
    if user_id == payload.with_id:
        raise HTTPException(status_code=400, detail="不能和自己合并")
    a, b = _get(user_id), _get(payload.with_id)
    bound = identity.bound_users()
    a_portal, b_portal = int(a["id"]) in bound, int(b["id"]) in bound
    if a_portal and b_portal:
        raise HTTPException(
            status_code=400,
            detail=f"{a['username']} 和 {b['username']} 都绑定了门户账号，门户用户之间不能合并")
    # 绑了门户的那个留下；都没绑就留调用方选的 with_id
    keep, drop = (a, b) if a_portal else (b, a)
    keep_id, drop_id = int(keep["id"]), int(drop["id"])
    _guard_admin_loss(drop, int(claims["user_id"]), "合并掉")
    moved = people.reference_counts(drop_id)

    with db.transaction() as cur:
        # 表名与列名只来自 people 里那两张固定的表
        for table, col, _unit in people.REFERENCES:
            cur.execute(f"UPDATE {table} SET {col} = %s WHERE {col} = %s", (keep_id, drop_id))
        for table in people.SET_BY_TABLES:
            cur.execute(f"UPDATE {table} SET owner_set_by = %s WHERE owner_set_by = %s",
                        (keep_id, drop_id))
        # 删掉的那个必定没绑门户（上面排过），没有绑定要处理
        cur.execute("DELETE FROM users WHERE id = %s", (drop_id,))

    # 两个池子合成一个，FIFO 要整体重算（资金池是全量派生数据，见 funds 模块文档）
    funds.rebuild()
    return {"user": _one(keep_id), "removed_id": drop_id, "moved": moved}
