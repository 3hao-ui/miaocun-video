"""SQLite 数据层（迭代六：账号 + 支付 + 每日额度）。

设计约束：
- 每次操作开独立连接（app 用多线程跑下载/总结，避免跨线程共享 sqlite 连接）；
- WAL 模式提升并发读；表结构 IF NOT EXISTS，首次调用 init_db() 建表；
- VIP 判定统一走 vip_expires_at（epoch 秒）> now，不用单独布尔位，天然支持到期。
"""

import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

DB_FILE = Path(__file__).resolve().parent.parent / "app.db"

# 每日额度按本地日期计数（YYYY-MM-DD）
def _today() -> str:
    return time.strftime("%Y-%m-%d", time.localtime())


@contextmanager
def connect():
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id             TEXT PRIMARY KEY,
    email          TEXT UNIQUE NOT NULL,
    password_hash  TEXT NOT NULL,
    created_at     REAL NOT NULL,
    vip_expires_at REAL
);
CREATE TABLE IF NOT EXISTS orders (
    id                    TEXT PRIMARY KEY,
    user_id               TEXT NOT NULL,
    stripe_session_id     TEXT UNIQUE,
    stripe_payment_intent TEXT,
    amount                INTEGER NOT NULL,
    currency              TEXT NOT NULL,
    status                TEXT NOT NULL,
    created_at            REAL NOT NULL,
    paid_at               REAL
);
CREATE TABLE IF NOT EXISTS usage (
    user_id TEXT NOT NULL,
    day     TEXT NOT NULL,
    feature TEXT NOT NULL,
    count   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day, feature)
);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders (user_id);
"""


def init_db() -> None:
    with connect() as conn:
        conn.executescript(_SCHEMA)


# ---------------------------------------------------------------------------
# users
# ---------------------------------------------------------------------------

def create_user(email: str, password_hash: str) -> dict:
    uid = uuid.uuid4().hex
    now = time.time()
    with connect() as conn:
        conn.execute(
            "INSERT INTO users (id, email, password_hash, created_at, vip_expires_at) "
            "VALUES (?, ?, ?, ?, NULL)",
            (uid, email.lower(), password_hash, now),
        )
    return {"id": uid, "email": email.lower(), "created_at": now, "vip_expires_at": None}


def get_user_by_email(email: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email = ?", (email.lower(),)
        ).fetchone()
    return dict(row) if row else None


def get_user_by_id(uid: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    return dict(row) if row else None


def extend_vip(user_id: str, days: int) -> float:
    """在「当前到期时间与现在的较大值」基础上叠加 days 天，返回新的到期 epoch。

    叠加而非覆盖：VIP 未到期时再次购买顺延，避免用户损失已付时长。
    """
    now = time.time()
    with connect() as conn:
        row = conn.execute(
            "SELECT vip_expires_at FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        base = now
        if row and row["vip_expires_at"]:
            base = max(now, row["vip_expires_at"])
        new_expiry = base + days * 86400
        conn.execute(
            "UPDATE users SET vip_expires_at = ? WHERE id = ?", (new_expiry, user_id)
        )
    return new_expiry


def is_vip(user: dict | None) -> bool:
    if not user:
        return False
    exp = user.get("vip_expires_at")
    return bool(exp) and exp > time.time()


# ---------------------------------------------------------------------------
# orders（状态机 pending → paid，幂等）
# ---------------------------------------------------------------------------

def create_order(
    user_id: str,
    amount: int,
    currency: str,
    stripe_session_id: str,
    stripe_payment_intent: str | None = None,
) -> dict:
    oid = uuid.uuid4().hex
    now = time.time()
    with connect() as conn:
        conn.execute(
            "INSERT INTO orders (id, user_id, stripe_session_id, stripe_payment_intent, "
            "amount, currency, status, created_at, paid_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, NULL)",
            (oid, user_id, stripe_session_id, stripe_payment_intent, amount, currency, now),
        )
    return {"id": oid, "user_id": user_id, "status": "pending", "created_at": now}


def get_order_by_session(stripe_session_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE stripe_session_id = ?", (stripe_session_id,)
        ).fetchone()
    return dict(row) if row else None


def mark_order_paid(stripe_session_id: str, payment_intent: str | None = None) -> dict | None:
    """幂等地把订单置为 paid。返回 (transitioned, order)。

    仅当订单存在且当前不是 paid 时才迁移（状态机禁止回退/重复处理）；
    已 paid 的重复回调直接返回 transitioned=False，由调用方回 200。
    """
    now = time.time()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE stripe_session_id = ?", (stripe_session_id,)
        ).fetchone()
        if not row:
            return {"transitioned": False, "order": None}
        order = dict(row)
        if order["status"] == "paid":
            return {"transitioned": False, "order": order}
        conn.execute(
            "UPDATE orders SET status = 'paid', paid_at = ?, "
            "stripe_payment_intent = COALESCE(?, stripe_payment_intent) "
            "WHERE stripe_session_id = ?",
            (now, payment_intent, stripe_session_id),
        )
        order["status"] = "paid"
        order["paid_at"] = now
        return {"transitioned": True, "order": order}


def list_orders(user_id: str, limit: int = 20) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# usage（每日额度：reserve-on-create + refund-on-error）
# ---------------------------------------------------------------------------

def get_usage(user_id: str, feature: str, day: str | None = None) -> int:
    day = day or _today()
    with connect() as conn:
        row = conn.execute(
            "SELECT count FROM usage WHERE user_id = ? AND day = ? AND feature = ?",
            (user_id, day, feature),
        ).fetchone()
    return row["count"] if row else 0


def incr_usage(user_id: str, feature: str, delta: int = 1, day: str | None = None) -> int:
    day = day or _today()
    with connect() as conn:
        conn.execute(
            "INSERT INTO usage (user_id, day, feature, count) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (user_id, day, feature) DO UPDATE SET count = count + ?",
            (user_id, day, feature, max(0, delta), delta),
        )
        row = conn.execute(
            "SELECT count FROM usage WHERE user_id = ? AND day = ? AND feature = ?",
            (user_id, day, feature),
        ).fetchone()
    return row["count"] if row else 0


def decr_usage(user_id: str, feature: str, day: str | None = None) -> int:
    """失败退还额度；夹到 0 以上，避免负数。"""
    day = day or _today()
    with connect() as conn:
        conn.execute(
            "INSERT INTO usage (user_id, day, feature, count) VALUES (?, ?, ?, 0) "
            "ON CONFLICT (user_id, day, feature) "
            "DO UPDATE SET count = CASE WHEN count > 0 THEN count - 1 ELSE 0 END",
            (user_id, day, feature),
        )
        row = conn.execute(
            "SELECT count FROM usage WHERE user_id = ? AND day = ? AND feature = ?",
            (user_id, day, feature),
        ).fetchone()
    return row["count"] if row else 0
