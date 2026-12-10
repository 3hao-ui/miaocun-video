"""集中配置与业务常量（迭代六 + Phase 1 安全加固）。

- 密钥类（jwt_secret / stripe_* / admin_token）只存环境变量或 backend/config.json（已 gitignore），不入库、不提交；
- jwt_secret 缺失时自动生成并回写 config.json，保证重启后旧 token 仍有效；
- 价格/时长/额度等非机密常量以模块常量固定，前端不可篡改（金额一律服务端为准）。
"""

import json
import os
import secrets
import threading
from pathlib import Path
from urllib.parse import urlsplit

CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"

_LOCK = threading.Lock()

# ---- 业务常量（非机密，服务端权威）----
VIP_PRICE_CENTS = 990          # ¥9.9
VIP_CURRENCY = "cny"
VIP_DAYS = 30                  # 一次性购买开通 30 天
FREE_SUMMARY_PER_DAY = 3       # 免费用户每日 AI 总结次数
FREE_MINDMAP_PER_DAY = 5       # 登录免费用户每日思维导图次数（VIP 无限）
MAX_CONCURRENT_DOUYIN = 1      # 抖音无头浏览器解析并发上限
DEFAULT_MAX_DOWNLOAD_MB = 500  # 单文件最大下载体积（MB）
JWT_ALG = "HS256"
JWT_TTL_SECONDS = 7 * 24 * 3600  # 7 天

DEFAULT_ALLOWED_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "https://47.120.34.207:18080",
    "https://3hao-ui.cn",
    "https://www.3hao-ui.cn",
)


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


def _normalize_origin(raw: str) -> str | None:
    parts = urlsplit(str(raw or "").strip().rstrip("/"))
    if parts.scheme in ("http", "https") and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}"
    return None


def allowed_origins() -> list[str]:
    """返回允许的 CORS / 重定向来源白名单（ENV 优先，其次 config.json，默认内置白名单）。"""
    env_val = (os.environ.get("ALLOWED_ORIGINS") or "").strip()
    raw_items: list[str] = []
    if env_val:
        raw_items = [s for s in env_val.split(",") if s.strip()]
    else:
        cfg_val = read_config().get("allowed_origins")
        if isinstance(cfg_val, list):
            raw_items = [str(s) for s in cfg_val if str(s).strip()]
        elif isinstance(cfg_val, str) and cfg_val.strip():
            raw_items = [s for s in cfg_val.split(",") if s.strip()]

    candidates = raw_items or list(DEFAULT_ALLOWED_ORIGINS)
    out: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        norm = _normalize_origin(item)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out or ["http://localhost:5173"]


def default_base_url() -> str:
    """返回默认前端站点根 URL。"""
    origins = allowed_origins()
    return origins[0] if origins else "http://localhost:5173"


def admin_token() -> str | None:
    """读取运营者接口令牌（ENV 优先，其次 config.json）。"""
    token = (os.environ.get("ADMIN_TOKEN") or "").strip()
    if token:
        return token
    token = str(read_config().get("admin_token") or "").strip()
    return token or None


def max_download_bytes() -> int:
    """读取单文件下载大小上限（字节）。"""
    raw = read_config().get("max_download_mb")
    try:
        mb = int(raw) if raw is not None else DEFAULT_MAX_DOWNLOAD_MB
    except (TypeError, ValueError):
        mb = DEFAULT_MAX_DOWNLOAD_MB
    if mb <= 0:
        mb = DEFAULT_MAX_DOWNLOAD_MB
    return mb * 1024 * 1024


def llm_base_url() -> str:
    """读取 OpenAI 兼容接口 Base URL（ENV > config.json > 默认 DeepSeek）。"""
    return (
        (os.environ.get("LLM_BASE_URL") or "").strip()
        or str(read_config().get("llm_base_url") or "").strip()
        or "https://api.deepseek.com"
    )


def llm_chat_completions_url() -> str:
    """规范化补全 /chat/completions 端点地址（兼容根域名、/v1 或完整路径）。"""
    base = llm_base_url().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def llm_api_key() -> str | None:
    """读取 LLM API Key（优先 LLM_API_KEY / llm_api_key，兼容 DEEPSEEK_API_KEY / deepseek_api_key）。"""
    for env_key in ("LLM_API_KEY", "DEEPSEEK_API_KEY"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            return val
    cfg = read_config()
    for cfg_key in ("llm_api_key", "deepseek_api_key"):
        val = str(cfg.get(cfg_key) or "").strip()
        if val:
            return val
    return None


def llm_model() -> str:
    """读取模型名（优先 LLM_MODEL / llm_model，兼容 DEEPSEEK_MODEL / deepseek_model）。"""
    for env_key in ("LLM_MODEL", "DEEPSEEK_MODEL"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            return val
    cfg = read_config()
    for cfg_key in ("llm_model", "deepseek_model"):
        val = str(cfg.get(cfg_key) or "").strip()
        if val:
            return val
    return "deepseek-chat"


def llm_disable_thinking() -> bool:
    """仅对支持/默认开启 thinking 的推理模型显式关闭思维链，避免其他 OpenAI 兼容接口报 400。"""
    cfg = read_config()
    if "llm_disable_thinking" in cfg and cfg["llm_disable_thinking"] is not None:
        return bool(cfg["llm_disable_thinking"])
    model = llm_model().lower()
    return any(tag in model for tag in ("v4", "r1", "reasoner"))

