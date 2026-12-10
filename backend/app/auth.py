"""账号认证（迭代六）：bcrypt 密码 + JWT 签发/校验 + FastAPI 依赖。

- 密码永不明文存储；bcrypt 自带盐，校验用 checkpw；
- JWT 载荷只放 user_id 与过期时间，不含敏感信息；
- get_current_user 依赖从 Authorization: Bearer <token> 解析当前用户，
  未登录返回 None（由调用方决定是 401 还是匿名放行），token 无效抛 401。
"""

import re
import sqlite3
import time

import bcrypt
import jwt
from fastapi import HTTPException, Request

from app import db, settings

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD = 6
MAX_PASSWORD = 72  # bcrypt 只用前 72 字节
_DUMMY_HASH = bcrypt.hashpw(b"dummy-timing-guard", bcrypt.gensalt()).decode("utf-8")


class AuthError(HTTPException):
    pass


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_token(user_id: str) -> str:
    now = int(time.time())
    payload = {"sub": user_id, "iat": now, "exp": now + settings.JWT_TTL_SECONDS}
    return jwt.encode(payload, settings.jwt_secret(), algorithm=settings.JWT_ALG)


def decode_token(token: str) -> str | None:
    """返回 user_id；token 无效/过期返回 None。"""
    try:
        payload = jwt.decode(token, settings.jwt_secret(), algorithms=[settings.JWT_ALG])
    except jwt.PyJWTError:
        return None
    sub = payload.get("sub")
    return sub if isinstance(sub, str) else None


def register(email: str, password: str) -> dict:
    email = (email or "").strip().lower()
    password = password or ""
    if not EMAIL_RE.match(email):
        raise AuthError(400, "请输入合法的邮箱地址")
    if len(password) < MIN_PASSWORD:
        raise AuthError(400, f"密码至少 {MIN_PASSWORD} 位")
    if len(password) > MAX_PASSWORD:
        raise AuthError(400, f"密码最多 {MAX_PASSWORD} 位")
    if db.get_user_by_email(email):
        raise AuthError(409, "该邮箱已注册，请直接登录")
    try:
        user = db.create_user(email, hash_password(password))
    except sqlite3.IntegrityError as exc:
        raise AuthError(409, "该邮箱已注册，请直接登录") from exc
    return user


def login(email: str, password: str) -> dict:
    email = (email or "").strip().lower()
    user = db.get_user_by_email(email)
    # 用户不存在也走一次 bcrypt 校验，避免通过响应时间枚举邮箱
    if not user:
        verify_password(password or "", _DUMMY_HASH)
        raise AuthError(401, "邮箱或密码错误")
    if not verify_password(password or "", user["password_hash"]):
        raise AuthError(401, "邮箱或密码错误")
    return user


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
        return token or None
    return None


def get_current_user(request: Request) -> dict | None:
    """解析当前登录用户；未带 token 返回 None，token 无效抛 401。"""
    token = bearer_token(request)
    if not token:
        return None
    user_id = decode_token(token)
    if not user_id:
        raise AuthError(401, "登录状态无效或已过期，请重新登录")
    user = db.get_user_by_id(user_id)
    if not user:
        raise AuthError(401, "账号不存在，请重新登录")
    return user


def require_user(request: Request) -> dict:
    user = get_current_user(request)
    if not user:
        raise AuthError(401, "请先登录后再使用")
    return user


def public_user(user: dict) -> dict:
    """对外返回的用户视图（绝不含 password_hash）。"""
    return {
        "id": user["id"],
        "email": user["email"],
        "vip": db.is_vip(user),
        "vip_expires_at": user.get("vip_expires_at"),
        "created_at": user.get("created_at"),
    }
