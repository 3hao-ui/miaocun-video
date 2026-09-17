"""集中配置与业务常量（迭代六）。

- 密钥类（jwt_secret / stripe_*）只存 backend/config.json（已 gitignore），不入库、不提交；
- jwt_secret 缺失时自动生成并回写 config.json，保证重启后旧 token 仍有效；
- 价格/时长/额度等非机密常量以模块常量固定，前端不可篡改（金额一律服务端为准）。
"""

import json
import secrets
import threading
from pathlib import Path

CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"

_LOCK = threading.Lock()

# ---- 业务常量（非机密，服务端权威）----
VIP_PRICE_CENTS = 990          # ¥9.9
VIP_CURRENCY = "cny"
VIP_DAYS = 30                  # 一次性购买开通 30 天
FREE_SUMMARY_PER_DAY = 3       # 免费用户每日 AI 总结次数
JWT_ALG = "HS256"
JWT_TTL_SECONDS = 7 * 24 * 3600  # 7 天


def read_config() -> dict:
    if CONFIG_FILE.is_file():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def _write_config(cfg: dict) -> None:
    CONFIG_FILE.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def jwt_secret() -> str:
    """读取 JWT 密钥；缺失则生成 64-hex 并持久化到 config.json。"""
    with _LOCK:
        cfg = read_config()
        secret = str(cfg.get("jwt_secret") or "").strip()
        if secret:
            return secret
        secret = secrets.token_hex(32)
        cfg["jwt_secret"] = secret
        try:
            _write_config(cfg)
        except OSError:
            pass  # 只读环境退化为进程内密钥（重启后 token 失效，可接受）
        return secret


def stripe_secret_key() -> str | None:
    key = str(read_config().get("stripe_secret_key") or "").strip()
    return key or None


def stripe_webhook_secret() -> str | None:
    key = str(read_config().get("stripe_webhook_secret") or "").strip()
    return key or None
