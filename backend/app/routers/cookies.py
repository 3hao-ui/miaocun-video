"""运营者 Cookies 管理路由（限本机或 X-Admin-Token 访问）。"""

import hmac
import time

import yt_dlp
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app import settings, state, summarizer
from app.services import media

router = APIRouter()

LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")


class CookieUploadRequest(BaseModel):
    content: str


class CookieVerifyRequest(BaseModel):
    url: str


def _require_local(request: Request) -> None:
    expected = settings.admin_token()
    provided = (request.headers.get("x-admin-token") or "").strip()
    if expected and provided and hmac.compare_digest(provided, expected):
        return

    host = request.client.host if request.client else ""
    if host not in LOCAL_HOSTS:
        raise HTTPException(403, "运营者工具仅限本机（localhost）或持有管理员令牌访问")

    if request.headers.get("forwarded"):
        raise HTTPException(403, "运营者工具仅限本机（localhost）或持有管理员令牌访问")

    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip and real_ip not in LOCAL_HOSTS:
        raise HTTPException(403, "运营者工具仅限本机（localhost）或持有管理员令牌访问")

    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        if not hops or any(h not in LOCAL_HOSTS for h in hops):
            raise HTTPException(403, "运营者工具仅限本机（localhost）或持有管理员令牌访问")


def _parse_netscape_cookies(content: str) -> tuple[int, list[str]]:
    """解析 Netscape cookies.txt 文本，返回 (有效 cookie 数, 去重域名列表)。"""
    count = 0
    domains: set[str] = set()
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) >= 7:
            count += 1
            domains.add(fields[0].lstrip("."))
    return count, sorted(domains)


def _cookie_status() -> dict:
    if not state.COOKIE_FILE.exists():
        return {"exists": False, "count": 0, "domains": [], "mtime": None}
    try:
        content = state.COOKIE_FILE.read_text(encoding="utf-8", errors="ignore")
        stat = state.COOKIE_FILE.stat()
    except OSError:
        return {"exists": False, "count": 0, "domains": [], "mtime": None}
    count, domains = _parse_netscape_cookies(content)
    return {
        "exists": True,
        "count": count,
        "domains": domains,
        "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime)),
    }


@router.get("/api/cookies/status")
def cookies_status(request: Request):
    _require_local(request)
    return _cookie_status()


@router.post("/api/cookies/upload")
def upload_cookies(req: CookieUploadRequest, request: Request):
    _require_local(request)
    content = req.content or ""
    if not content.strip():
        raise HTTPException(400, "内容为空")
    count, _domains = _parse_netscape_cookies(content)
    if count == 0:
        raise HTTPException(
            400,
            "未识别到有效 cookie 行，请确认是 Netscape 格式 cookies.txt"
            "（可用浏览器扩展「Get cookies.txt LOCALLY」导出）",
        )
    if not content.endswith("\n"):
        content += "\n"
    state.COOKIE_FILE.write_text(content, encoding="utf-8")
    state.COOKIE_STATE["current"] = None
    return _cookie_status()


@router.post("/api/cookies/clear")
def clear_cookies(request: Request):
    _require_local(request)
    if state.COOKIE_FILE.exists():
        state.COOKIE_FILE.unlink()
    state.COOKIE_STATE["current"] = None
    return _cookie_status()


@router.post("/api/cookies/verify")
def verify_cookies(req: CookieVerifyRequest, request: Request):
    """用当前 cookies.txt 实测能否解锁字幕（运营者上传后立即确认生效）。"""
    _require_local(request)
    url = media.validate_url(req.url)
    opts = media.base_opts()
    opts["skip_download"] = True
    opts["writesubtitles"] = True
    opts["writeautomaticsub"] = True
    media.apply_proxy(opts, url)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        raise HTTPException(422, f"验证失败：{exc}")

    def _langs_with_tracks(d: dict | None) -> set[str]:
        return {lang for lang, fmts in (d or {}).items() if fmts}

    available = _langs_with_tracks(info.get("subtitles")) | _langs_with_tracks(
        info.get("automatic_captions")
    )
    available -= {"danmaku", "live_chat"}
    langs = sorted(available)
    matched = next((w for w in summarizer.LANG_PRIORITY if w in available), None)
    return {
        "ok": True,
        "title": info.get("title"),
        "cookies_active": state.COOKIE_FILE.exists(),
        "has_subtitle": bool(available),
        "subtitle_langs": langs,
        "matched_lang": matched,
    }
