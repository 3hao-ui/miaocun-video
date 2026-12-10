"""媒体解析、代理适配、FFmpeg 链接、Cookie 读取与下载调度服务。"""

import os
import re
import shutil
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import imageio_ffmpeg
import yt_dlp
from fastapi import HTTPException, Request

from app import security, settings, state

# yt-dlp 只识别 ffmpeg_location 目录下名为 ffmpeg[.exe] 的二进制，
# 而 imageio-ffmpeg 的文件名带版本后缀，故链接一份标准名字出来。
FFMPEG_BIN_DIR = state.BASE_DIR / "ffmpeg_bin"
FFMPEG_BIN_DIR.mkdir(exist_ok=True)
_ffmpeg_src = Path(imageio_ffmpeg.get_ffmpeg_exe())
_ffmpeg_dst = FFMPEG_BIN_DIR / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
if not _ffmpeg_dst.exists():
    try:
        os.link(_ffmpeg_src, _ffmpeg_dst)
    except OSError:
        shutil.copy2(_ffmpeg_src, _ffmpeg_dst)
FFMPEG_DIR = str(FFMPEG_BIN_DIR)

BROWSER_CANDIDATES = ("firefox", "edge", "chrome")
AUTH_ERROR_KEYS = ("cookies", "not a bot", "sign in", "login", "log in", "authentication")

# 本机实测：部分网络下外国平台直连不通、必须走系统代理；国内平台直连更快更稳，故按域名区分
PROXY_HOST_SUFFIXES = (
    "youtube.com",
    "youtu.be",
    "googlevideo.com",
    "x.com",
    "twitter.com",
    "vimeo.com",
    "instagram.com",
    "tiktok.com",
)

_CLEANUP_STARTED = False
_CLEANUP_LOCK = threading.Lock()


def cookie_opts() -> dict:
    current = state.COOKIE_STATE["current"]
    if current is None:
        return {"cookiefile": str(state.COOKIE_FILE)} if state.COOKIE_FILE.exists() else {}
    if current[0] == "browser":
        return {"cookiesfrombrowser": (current[1],)}
    return {"cookiefile": str(state.COOKIE_FILE)}


def is_auth_error(message: str) -> bool:
    low = message.lower()
    return any(key in low for key in AUTH_ERROR_KEYS)


def persist_cookie_jar(jar) -> None:
    lines = ["# Netscape HTTP Cookie File"]
    for c in jar:
        include_sub = "TRUE" if c.domain.startswith(".") else "FALSE"
        secure = "TRUE" if c.secure else "FALSE"
        lines.append(
            f"{c.domain}\t{include_sub}\t{c.path}\t{secure}\t{c.expires or 0}\t{c.name}\t{c.value}"
        )
    state.COOKIE_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def base_opts() -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "ffmpeg_location": FFMPEG_DIR,
        "socket_timeout": 20,
        # 部分平台 CDN 边缘节点偶发 503，靠重试 + 重试间隔兜底
        "retries": 10,
        "fragment_retries": 10,
        "retry_sleep": {"http": 3, "fragment": 3},
    }
    opts.update(cookie_opts())
    return opts


def system_proxy() -> str | None:
    proxies = urllib.request.getproxies()
    return proxies.get("https") or proxies.get("http") or None


def needs_system_proxy(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == s or host.endswith("." + s) for s in PROXY_HOST_SUFFIXES)


def apply_proxy(opts: dict, url: str) -> None:
    if needs_system_proxy(url):
        proxy = system_proxy()
        if proxy:
            opts["proxy"] = proxy


_URL_IN_TEXT_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.IGNORECASE)


def extract_first_url(text: str) -> str:
    """从分享口令文案中智能提取第一个 http(s) URL 并剥离尾部标点。"""
    raw = (text or "").strip()
    if not raw:
        return ""
    match = _URL_IN_TEXT_RE.search(raw)
    if not match:
        return raw
    return match.group(0).rstrip(".,;:!?，。；：！？")


def normalize_url(url: str) -> str:
    m = re.search(r"//(?:www\.)?douyin\.com/[^?#]*\?(?:[^#]*&)?modal_id=(\d+)", url)
    if m:
        return f"https://www.douyin.com/video/{m.group(1)}"
    return url


def validate_url(raw_url: str) -> str:
    extracted = extract_first_url(raw_url)
    url = normalize_url(extracted)
    try:
        return security.validate_public_url(url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def check_rate_limit(request: Request, scope: str, limit: int, window_seconds: int) -> None:
    ip = security.client_ip(request)
    if not state.RATE_LIMITER.allow(f"{scope}:{ip}", limit, window_seconds):
        raise HTTPException(429, "请求过于频繁，请稍后再试")


def extract_info_unlocked(url: str, list_subtitles: bool = False) -> dict:
    def build_opts() -> dict:
        opts = base_opts()
        opts["skip_download"] = True
        if list_subtitles:
            # B站等提取器仅在 writesubtitles/listsubtitles 开启时才列字幕轨
            opts["writesubtitles"] = True
            opts["writeautomaticsub"] = True
        apply_proxy(opts, url)
        return opts

    opts = build_opts()
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)
    except Exception as exc:
        if not is_auth_error(str(exc)):
            raise
        candidates = []
        if state.COOKIE_FILE.exists():
            candidates.append(("file",))
        candidates += [("browser", name) for name in BROWSER_CANDIDATES]
        last = exc
        for source in candidates:
            state.COOKIE_STATE["current"] = source
            opts = build_opts()
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                if source[0] == "browser":
                    persist_cookie_jar(getattr(ydl, "cookiejar", None) or [])
                    state.COOKIE_STATE["current"] = None
                return info
            except Exception as retry_exc:
                last = retry_exc
        state.COOKIE_STATE["current"] = None
        raise RuntimeError(f"{exc}；自动读取浏览器 cookies 也未成功（{last}）")


def format_selector(quality: str) -> str:
    if quality == "audio":
        return "ba/b"
    if quality == "best":
        return "bv*+ba/b"
    height = int(quality)
    return f"bv*[height<={height}]+ba/b[height<={height}]/b"


def human_size(num: float | None) -> str | None:
    if not num:
        return None
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024:
            return f"{num:.1f}{unit}"
        num /= 1024
    return f"{num:.1f}TB"


def human_duration(seconds: float | None) -> str | None:
    if not seconds:
        return None
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def run_download(
    task_id: str,
    url: str,
    quality: str,
    target_url: str | None = None,
    extra_headers: dict | None = None,
) -> None:
    task = state.TASKS[task_id]
    with state.DOWNLOAD_SEM:
        task_dir = state.TEMP_DIR / task_id
        task_dir.mkdir(exist_ok=True)
        task["status"] = "downloading"

        def hook(d: dict) -> None:
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                task["percent"] = round(done / total * 100, 1) if total else 0.0
                task["speed"] = human_size(d.get("speed")) + "/s" if d.get("speed") else None
                task["eta"] = human_duration(d.get("eta"))
            elif d["status"] == "finished":
                task["percent"] = 100.0
                task["status"] = "merging"

        opts = base_opts()
        opts.update(
            {
                "format": format_selector(quality),
                "outtmpl": str(task_dir / "%(title).80s.%(ext)s"),
                "merge_output_format": "mp4",
                "progress_hooks": [hook],
                "max_filesize": settings.max_download_bytes(),
                # 并发分片会触发部分平台 CDN 503，串行更稳
                "concurrent_fragment_downloads": 1,
            }
        )
        if quality == "audio":
            opts["postprocessors"] = [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
            ]
        if extra_headers:
            opts["http_headers"] = extra_headers
        apply_proxy(opts, target_url or url)
        try:
            for attempt in (1, 2):
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        ydl.download([target_url or url])
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(3)
                    for stale in task_dir.iterdir():
                        if stale.is_file():
                            stale.unlink()
            files = [f for f in task_dir.iterdir() if f.is_file()]
            if not files:
                raise RuntimeError("未生成文件")
            target = max(files, key=lambda f: f.stat().st_size)
            task.update(
                status="done",
                percent=100.0,
                filename=target.name,
                size=human_size(target.stat().st_size),
                finished_at=time.time(),
            )
        except Exception as exc:
            shutil.rmtree(task_dir, ignore_errors=True)
            task.update(status="error", error=str(exc), finished_at=time.time())


def cleanup_loop() -> None:
    while True:
        time.sleep(60)
        now = time.time()
        with state.TASKS_LOCK:
            expired = [
                tid
                for tid, t in state.TASKS.items()
                if t.get("finished_at") and now - t["finished_at"] > state.TASK_TTL_SECONDS
            ]
            for tid in expired:
                del state.TASKS[tid]
        for tid in expired:
            shutil.rmtree(state.TEMP_DIR / tid, ignore_errors=True)
        for child in state.TEMP_DIR.iterdir():
            if child.is_dir() and now - child.stat().st_mtime > state.TASK_TTL_SECONDS:
                shutil.rmtree(child, ignore_errors=True)


def start_cleanup_thread() -> None:
    global _CLEANUP_STARTED
    with _CLEANUP_LOCK:
        if _CLEANUP_STARTED:
            return
        threading.Thread(target=cleanup_loop, daemon=True).start()
        _CLEANUP_STARTED = True
