"""秒存视频运维自检 CLI：检查依赖版本、配置键完整性、cookies 过期、SQLite 与线上接口。

用法：
    python backend/scripts/healthcheck.py
    python backend/scripts/healthcheck.py --live-url https://your-domain.com
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.metadata
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

REQUIRED_PACKAGES = (
    "fastapi",
    "uvicorn",
    "yt-dlp",
    "imageio-ffmpeg",
    "playwright",
    "stripe",
    "bcrypt",
    "PyJWT",
)

IMPORTANT_COOKIES = ("SESSDATA", "bili_jct", "DedeUserID")


def check_packages() -> list[dict]:
    results = []
    today = dt.date.today()
    for pkg in REQUIRED_PACKAGES:
        try:
            ver = importlib.metadata.version(pkg)
            warn = None
            if pkg == "yt-dlp":
                parts = ver.split(".")
                if len(parts) >= 3 and all(p.isdigit() for p in parts[:3]):
                    rel_date = dt.date(int(parts[0]), int(parts[1]), int(parts[2]))
                    age_days = (today - rel_date).days
                    if age_days > 60:
                        warn = f"已发布 {age_days} 天，建议执行 pip install -U yt-dlp"
            results.append({"name": pkg, "version": ver, "ok": True, "warn": warn})
        except importlib.metadata.PackageNotFoundError:
            results.append({"name": pkg, "version": None, "ok": False, "warn": "未安装"})
    return results


def check_config(config_path: Path) -> dict:
    if not config_path.is_file():
        return {"exists": False, "configured": [], "missing": ["config.json 不存在"]}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"exists": True, "error": str(exc), "configured": [], "missing": []}

    keys = (
        "deepseek_api_key",
        "stripe_secret_key",
        "stripe_webhook_secret",
        "stripe_publishable_key",
        "jwt_secret",
        "allowed_origins",
        "admin_token",
    )
    configured = []
    missing = []
    for k in keys:
        val = data.get(k)
        has_val = bool(val) if not isinstance(val, str) else bool(val.strip())
        if has_val:
            configured.append(k)
        else:
            missing.append(k)
    return {"exists": True, "configured": configured, "missing": missing}


def analyze_cookies(cookie_path: Path, now: float | None = None) -> dict:
    """解析 Netscape cookies.txt 并检测关键字段与过期状态（绝不返回 cookie 明文）。"""
    now = time.time() if now is None else now
    if not cookie_path.is_file():
        return {
            "exists": False,
            "total": 0,
            "expired": 0,
            "domains": [],
            "expired_important": [],
            "missing_important": list(IMPORTANT_COOKIES),
        }

    total = 0
    expired = 0
    domains: set[str] = set()
    seen_important: dict[str, int] = {}

    for raw in cookie_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) < 7:
            continue
        total += 1
        domains.add(fields[0].lstrip("."))
        try:
            exp = int(fields[4])
        except ValueError:
            exp = 0
        is_expired = exp > 0 and exp < now
        if is_expired:
            expired += 1
        name = fields[5]
        if name in IMPORTANT_COOKIES:
            seen_important[name] = exp

    expired_important = [
        name for name, exp in seen_important.items() if exp > 0 and exp < now
    ]
    missing_important = [name for name in IMPORTANT_COOKIES if name not in seen_important]

    return {
        "exists": True,
        "total": total,
        "expired": expired,
        "domains": sorted(domains),
        "expired_important": sorted(expired_important),
        "missing_important": missing_important,
    }


def _mask_email(email: str) -> str:
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    head = local[:2] if len(local) > 2 else local[:1]
    return f"{head}***@{domain}"


def check_database(db_path: Path, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    if not db_path.is_file():
        return {"exists": False}

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        paid_orders = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE status = 'paid'"
        ).fetchone()[0]
        vip_rows = conn.execute(
            "SELECT email, vip_expires_at FROM users WHERE vip_expires_at IS NOT NULL"
        ).fetchall()
    finally:
        conn.close()

    active_vips = []
    expired_vips = []
    for row in vip_rows:
        exp = float(row["vip_expires_at"])
        item = {
            "email": _mask_email(row["email"]),
            "expires_at": time.strftime("%Y-%m-%d", time.localtime(exp)),
        }
        if exp > now:
            active_vips.append(item)
        else:
            expired_vips.append(item)

    return {
        "exists": True,
        "users": users,
        "orders": orders,
        "paid_orders": paid_orders,
        "active_vips": active_vips,
        "expired_vips": expired_vips,
    }


def check_live_url(base_url: str) -> dict:
    base = base_url.rstrip("/")
    out = {}
    for path in ("/api/health", "/api/cookies/status"):
        req = urllib.request.Request(base + path, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                out[path] = {"status": resp.status}
        except urllib.error.HTTPError as exc:
            out[path] = {"status": exc.code}
        except Exception as exc:
            out[path] = {"error": str(exc)}
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="秒存视频运维自检工具")
    parser.add_argument("--live-url", help="可选：检测线上站点 /api/health 与 /api/cookies/status")
    args = parser.parse_args()

    print(f"[Python] {sys.version.split()[0]}")
    print("\n=== 1. 依赖版本检查 ===")
    for item in check_packages():
        status = f"v{item['version']}" if item["ok"] else "MISSING"
        warn = f"  [!] {item['warn']}" if item["warn"] else ""
        print(f"  - {item['name']}: {status}{warn}")

    print("\n=== 2. config.json 键检查（不含密钥值）===")
    cfg = check_config(BACKEND_DIR / "config.json")
    if not cfg["exists"]:
        print("  [!] backend/config.json 不存在，请从 config.example.json 复制配置")
    elif "error" in cfg:
        print(f"  [!] 读取失败: {cfg['error']}")
    else:
        print(f"  - 已配置: {', '.join(cfg['configured']) or '无'}")
        print(f"  - 未配置: {', '.join(cfg['missing']) or '无'}")

    print("\n=== 3. cookies.txt 状态与过期检查 ===")
    ck = analyze_cookies(BACKEND_DIR / "cookies.txt")
    if not ck["exists"]:
        print("  [!] backend/cookies.txt 不存在（B 站 AI 字幕将无法获取）")
    else:
        print(
            f"  - 有效/总数: {ck['total'] - ck['expired']}/{ck['total']} "
            f"· 域名: {', '.join(ck['domains']) or '无'}"
        )
        if ck["expired_important"]:
            print(f"  [!] 关键 cookie 已过期: {', '.join(ck['expired_important'])}（请按部署文档换新）")
        if ck["missing_important"]:
            print(f"  [i] 未检测到 B 站关键 cookie: {', '.join(ck['missing_important'])}")

    print("\n=== 4. SQLite 数据库体检 ===")
    db_info = check_database(BACKEND_DIR / "app.db")
    if not db_info["exists"]:
        print("  - backend/app.db 尚未创建（首次启动后端时自动建表）")
    else:
        print(
            f"  - 用户数: {db_info['users']} · 订单总数: {db_info['orders']} "
            f"· 已支付: {db_info['paid_orders']}"
        )
        print(f"  - 有效 VIP: {len(db_info['active_vips'])} · 已过期 VIP: {len(db_info['expired_vips'])}")
        for v in db_info["expired_vips"]:
            print(f"    [!] 已过期 VIP: {v['email']} (到期于 {v['expires_at']})")

    if args.live_url:
        print(f"\n=== 5. 线上端点探测 ({args.live_url}) ===")
        live = check_live_url(args.live_url)
        for path, res in live.items():
            print(f"  - {path}: {res}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
