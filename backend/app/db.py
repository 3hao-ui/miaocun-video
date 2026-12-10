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
def connect(immediate: bool = False):
    if immediate:
        conn = sqlite3.connect(str(DB_FILE), timeout=15, isolation_level=None)
    else:
        conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    if immediate:
        conn.execute("BEGIN IMMEDIATE")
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
CREATE TABLE IF NOT EXISTS history (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL,
    url           TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    title         TEXT NOT NULL,
    platform      TEXT,
    thumbnail     TEXT,
    duration      TEXT,
    summary_md    TEXT,
    updated_at    REAL NOT NULL,
    UNIQUE (user_id, canonical_url)
);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders (user_id);
CREATE INDEX IF NOT EXISTS idx_history_user_time ON history (user_id, updated_at DESC);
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
    """幂等地把订单置为 paid。返回 {transitioned, order}。

    使用 BEGIN IMMEDIATE 单事务原子迁移，仅首次 pending/非 paid → paid 时
    transitioned=True，杜绝并发 webhook 重复发 VIP。
    """
    now = time.time()
    with connect(immediate=True) as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE stripe_session_id = ?", (stripe_session_id,)
        ).fetchone()
        if not row:
            return {"transitioned": False, "order": None}
        cur = conn.execute(
            "UPDATE orders SET status = 'paid', paid_at = ?, "
            "stripe_payment_intent = COALESCE(?, stripe_payment_intent) "
            "WHERE stripe_session_id = ? AND status != 'paid'",
            (now, payment_intent, stripe_session_id),
        )
        updated = conn.execute(
            "SELECT * FROM orders WHERE stripe_session_id = ?", (stripe_session_id,)
        ).fetchone()
        order = dict(updated) if updated else dict(row)
        return {"transitioned": cur.rowcount == 1, "order": order}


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


def reserve_usage(
    user_id: str, feature: str, limit: int, day: str | None = None
) -> tuple[bool, int]:
    """在单事务内原子检查并预扣一次当日额度，返回 (是否预扣成功, 当前计数)。"""
    day = day or _today()
    with connect(immediate=True) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO usage (user_id, day, feature, count) VALUES (?, ?, ?, 0)",
            (user_id, day, feature),
        )
        cur = conn.execute(
            "UPDATE usage SET count = count + 1 "
            "WHERE user_id = ? AND day = ? AND feature = ? AND count < ?",
            (user_id, day, feature, limit),
        )
        row = conn.execute(
            "SELECT count FROM usage WHERE user_id = ? AND day = ? AND feature = ?",
            (user_id, day, feature),
        ).fetchone()
        count = row["count"] if row else 0
    return (cur.rowcount == 1, count)


# ---------------------------------------------------------------------------
# history（登录用户视频解析与 AI 总结历史记录持久化）
# ---------------------------------------------------------------------------

def upsert_history(
    user_id: str,
    url: str,
    canonical_url: str,
    title: str,
    platform: str | None = None,
    thumbnail: str | None = None,
    duration: str | None = None,
    summary_md: str | None = None,
) -> dict:
    hid = uuid.uuid4().hex
    now = time.time()
    clean_title = (title or "").strip() or "未命名视频"
    with connect() as conn:
        conn.execute(
            "INSERT INTO history (id, user_id, url, canonical_url, title, platform, thumbnail, duration, summary_md, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (user_id, canonical_url) DO UPDATE SET "
            "url = excluded.url, "
            "title = excluded.title, "
            "platform = COALESCE(excluded.platform, history.platform), "
            "thumbnail = COALESCE(excluded.thumbnail, history.thumbnail), "
            "duration = COALESCE(excluded.duration, history.duration), "
            "summary_md = COALESCE(excluded.summary_md, history.summary_md), "
            "updated_at = excluded.updated_at",
            (hid, user_id, url, canonical_url, clean_title, platform, thumbnail, duration, summary_md, now),
        )
        row = conn.execute(
            "SELECT * FROM history WHERE user_id = ? AND canonical_url = ?",
            (user_id, canonical_url),
        ).fetchone()
    return dict(row)


def list_history(user_id: str, limit: int = 20) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM history WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_history(user_id: str, history_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM history WHERE id = ? AND user_id = ?",
            (history_id, user_id),
        )
    return cur.rowcount > 0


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
