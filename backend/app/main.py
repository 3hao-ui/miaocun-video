import json
import os
import re
import shutil
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import imageio_ffmpeg
import yt_dlp
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import auth
from app import db
from app import douyin_fallback
from app import payments
from app import settings
from app import summarizer

BASE_DIR = Path(__file__).resolve().parent.parent
TEMP_DIR = BASE_DIR / "temp"
TEMP_DIR.mkdir(exist_ok=True)

# yt-dlp 只识别 ffmpeg_location 目录下名为 ffmpeg[.exe] 的二进制，
# 而 imageio-ffmpeg 的文件名带版本后缀，故链接一份标准名字出来。
FFMPEG_BIN_DIR = BASE_DIR / "ffmpeg_bin"
FFMPEG_BIN_DIR.mkdir(exist_ok=True)
_ffmpeg_src = Path(imageio_ffmpeg.get_ffmpeg_exe())
_ffmpeg_dst = FFMPEG_BIN_DIR / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
if not _ffmpeg_dst.exists():
    try:
        os.link(_ffmpeg_src, _ffmpeg_dst)
    except OSError:
        shutil.copy2(_ffmpeg_src, _ffmpeg_dst)
FFMPEG_DIR = str(FFMPEG_BIN_DIR)
COOKIE_FILE = BASE_DIR / "cookies.txt"

TASK_TTL_SECONDS = 30 * 60
MAX_CONCURRENT_DOWNLOADS = 2

TASKS: dict[str, dict] = {}
TASKS_LOCK = threading.Lock()
DOWNLOAD_SEM = threading.Semaphore(MAX_CONCURRENT_DOWNLOADS)

app = FastAPI(title="万能视频下载")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

db.init_db()  # 账号/订单/额度表，首次启动自动建表

# 本机系统代理(127.0.0.1:65532)时开时关；requests(Stripe) 与 urllib(DeepSeek) 会自动读取
# 系统代理，代理一关/异常即 SSL EOF 导致「创建支付会话失败」。API 类外联直连实测可用，
# 故强制 bypass 系统代理走直连；视频下载仍由 apply_proxy 按域名显式指定代理，不受影响。
os.environ["NO_PROXY"] = "*"
os.environ["no_proxy"] = "*"
urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))


class ParseRequest(BaseModel):
    url: str


class DownloadRequest(BaseModel):
    url: str
    quality: str = "best"


COOKIE_STATE: dict = {"current": None}
BROWSER_CANDIDATES = ("firefox", "edge", "chrome")
AUTH_ERROR_KEYS = ("cookies", "not a bot", "sign in", "login", "log in", "authentication")


def cookie_opts() -> dict:
    current = COOKIE_STATE["current"]
    if current is None:
        return {"cookiefile": str(COOKIE_FILE)} if COOKIE_FILE.exists() else {}
    if current[0] == "browser":
        return {"cookiesfrombrowser": (current[1],)}
    return {"cookiefile": str(COOKIE_FILE)}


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
    COOKIE_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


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


def extract_info_unlocked(url: str, list_subtitles: bool = False) -> dict:
    def build_opts() -> dict:
        opts = base_opts()
        opts["skip_download"] = True
        if list_subtitles:
            # B站等提取器仅在 writesubtitles/listsubtitles 开启时才列字幕轨
            # （yt-dlp BiliBiliIE.extract_subtitles 门控），否则 subtitles 恒为空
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
        if COOKIE_FILE.exists():
            candidates.append(("file",))
        candidates += [("browser", name) for name in BROWSER_CANDIDATES]
        last = exc
        for source in candidates:
            COOKIE_STATE["current"] = source
            opts = build_opts()
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                if source[0] == "browser":
                    persist_cookie_jar(getattr(ydl, "cookiejar", None) or [])
                    COOKIE_STATE["current"] = None
                return info
            except Exception as retry_exc:
                last = retry_exc
        COOKIE_STATE["current"] = None
        raise RuntimeError(f"{exc}；自动读取浏览器 cookies 也未成功（{last}）")


def normalize_url(url: str) -> str:
    m = re.search(r"//(?:www\.)?douyin\.com/[^?#]*\?(?:[^#]*&)?modal_id=(\d+)", url)
    if m:
        return f"https://www.douyin.com/video/{m.group(1)}"
    return url


# 本机实测：部分网络下外国平台直连不通、必须走系统代理；国内平台直连更快更稳，故按域名区分
PROXY_HOST_SUFFIXES = (
    "youtube.com", "youtu.be", "googlevideo.com", "x.com", "twitter.com",
    "vimeo.com", "instagram.com", "tiktok.com",
)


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


@app.get("/api/health")
def health():
    return {"ok": True, "yt-dlp": yt_dlp.version.__version__}


@app.post("/api/parse")
def parse(req: ParseRequest):
    url = normalize_url(req.url.strip())
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "请输入合法的 http(s) 视频链接")
    try:
        info = extract_info_unlocked(url, list_subtitles=True)
    except Exception as exc:
        if douyin_fallback.is_douyin_url(url):
            fallback = douyin_fallback.parse_douyin(url)
            if fallback:
                return fallback
        msg = f"解析失败：{exc}"
        if is_auth_error(str(exc)):
            msg += "（该平台需要登录态：已尝试自动读取本机浏览器 cookies；若仍失败，请关闭已登录该平台的浏览器后重试一次，解锁成功后 cookies 会自动保存到 backend/cookies.txt 长期生效）"
        raise HTTPException(422, msg)

    heights: dict[int, dict] = {}
    direct: list[dict] = []
    has_audio = False
    for fmt in info.get("formats") or []:
        has_video = fmt.get("vcodec") not in (None, "none")
        has_audio = has_audio or fmt.get("acodec") not in (None, "none")
        height = fmt.get("height")
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        if has_video and fmt.get("acodec") not in (None, "none") and fmt.get("url"):
            direct.append(
                {
                    "height": height or 0,
                    "label": f"{height}P 直链" if height else "原画直链",
                    "ext": fmt.get("ext") or "mp4",
                    "size": size,
                    "url": fmt["url"],
                }
            )
        if has_video and height:
            entry = heights.setdefault(
                height,
                {"key": str(height), "label": f"{height}P", "height": height, "size": None},
            )
            if size and (entry["size"] is None or size > entry["size"]):
                entry["size"] = size
    qualities = sorted(heights.values(), key=lambda q: q["height"], reverse=True)
    for q in qualities:
        q["size"] = human_size(q["size"])
    qualities.insert(0, {"key": "best", "label": "最高画质", "height": None, "size": None})
    if has_audio:
        qualities.append({"key": "audio", "label": "仅音频 MP3", "height": None, "size": None})
    direct.sort(key=lambda d: d["height"], reverse=True)
    if not direct and info.get("url"):
        direct.append(
            {
                "height": 0,
                "label": "原画直链",
                "ext": info.get("ext") or "mp4",
                "size": info.get("filesize"),
                "url": info["url"],
            }
        )
    for d in direct:
        d["size"] = human_size(d["size"])

    return {
        "title": info.get("title") or "未命名视频",
        "uploader": info.get("uploader") or info.get("channel"),
        "duration": human_duration(info.get("duration")),
        "thumbnail": info.get("thumbnail"),
        "platform": info.get("extractor_key") or info.get("extractor"),
        "has_subtitle": bool(info.get("subtitles") or info.get("automatic_captions")),
        "qualities": qualities,
        "direct": direct,
    }


def run_download(
    task_id: str,
    url: str,
    quality: str,
    target_url: str | None = None,
    extra_headers: dict | None = None,
) -> None:
    task = TASKS[task_id]
    with DOWNLOAD_SEM:
        task_dir = TEMP_DIR / task_id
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


@app.post("/api/download")
def download(req: DownloadRequest):
    url = normalize_url(req.url.strip())
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "请输入合法的 http(s) 视频链接")
    task_id = uuid.uuid4().hex[:12]
    target_url = url
    extra_headers = None
    if douyin_fallback.is_douyin_url(url) and COOKIE_STATE["current"] is None:
        fallback = douyin_fallback.parse_douyin(url)
        if fallback:
            target_url = fallback["direct"][0]["url"]
            extra_headers = {
                "Referer": "https://www.douyin.com/",
                "User-Agent": douyin_fallback.CHROME_UA,
            }
    with TASKS_LOCK:
        TASKS[task_id] = {
            "id": task_id,
            "url": url,
            "quality": req.quality,
            "status": "queued",
            "percent": 0.0,
            "speed": None,
            "eta": None,
            "filename": None,
            "size": None,
            "error": None,
            "created_at": time.time(),
            "finished_at": None,
        }
    threading.Thread(
        target=run_download,
        args=(task_id, url, req.quality, target_url, extra_headers),
        daemon=True,
    ).start()
    return {"task_id": task_id}


@app.get("/api/tasks/{task_id}")
def task_status(task_id: str):
    with TASKS_LOCK:
        task = TASKS.get(task_id)
    if not task:
        raise HTTPException(404, "任务不存在或已过期")
    return task


@app.get("/api/file/{task_id}")
def task_file(task_id: str):
    with TASKS_LOCK:
        task = TASKS.get(task_id)
    if not task or task["status"] != "done" or not task["filename"]:
        raise HTTPException(409, "文件尚未准备好")
    path = TEMP_DIR / task_id / task["filename"]
    if not path.is_file():
        raise HTTPException(410, "文件已被清理，请重新下载")
    return FileResponse(path, filename=task["filename"], media_type="application/octet-stream")


def cleanup_loop() -> None:
    while True:
        time.sleep(60)
        now = time.time()
        with TASKS_LOCK:
            expired = [
                tid
                for tid, t in TASKS.items()
                if t.get("finished_at") and now - t["finished_at"] > TASK_TTL_SECONDS
            ]
            for tid in expired:
                del TASKS[tid]
        for tid in expired:
            shutil.rmtree(TEMP_DIR / tid, ignore_errors=True)
        for child in TEMP_DIR.iterdir():
            if child.is_dir() and now - child.stat().st_mtime > TASK_TTL_SECONDS:
                shutil.rmtree(child, ignore_errors=True)


threading.Thread(target=cleanup_loop, daemon=True).start()


# ---------------------------------------------------------------------------
# AI 视频总结（一期精简版）：字幕 → DeepSeek 结构化总结；纯新增，不影响下载链路
# ---------------------------------------------------------------------------

SUMMARIZE_SEM = threading.Semaphore(1)  # LLM 调用串行，控成本防并发超支
SUMMARY_CACHE: dict[str, tuple[float, dict]] = {}  # url -> (完成时间, 总结结果)
SUMMARY_CACHE_TTL = 60 * 60


class SummarizeRequest(BaseModel):
    url: str
    title: str | None = None  # 前端把 parse 拿到的标题带上，省一次元数据提取


def run_summarize(task_id: str, url: str, title: str, refund_user_id: str | None = None) -> None:
    task = TASKS[task_id]
    workdir = TEMP_DIR / f"sum_{task_id}"
    with SUMMARIZE_SEM:
        task["status"] = "summarizing"
        try:
            workdir.mkdir(exist_ok=True)
            cues, lang = summarizer.fetch_subtitles(url, workdir)
            transcript = summarizer.build_transcript(cues)
            result = summarizer.summarize_video(title, transcript)
            result["lang"] = lang
            SUMMARY_CACHE[url] = (time.time(), result)
            task.update(
                status="done", percent=100.0, summary=result, finished_at=time.time()
            )
        except Exception as exc:
            if refund_user_id:
                db.decr_usage(refund_user_id, "summary")  # 失败退还当日额度
            task.update(status="error", error=str(exc), finished_at=time.time())
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


def _summary_remaining(user: dict, vip: bool) -> int | None:
    """免费用户返回今日剩余 AI 总结次数；VIP 返回 None（无限）。"""
    if vip:
        return None
    return max(0, settings.FREE_SUMMARY_PER_DAY - db.get_usage(user["id"], "summary"))


@app.post("/api/summarize")
def summarize(req: SummarizeRequest, request: Request):
    url = normalize_url(req.url.strip())
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "请输入合法的 http(s) 视频链接")
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持 AI 总结")

    user = auth.require_user(request)  # 未登录 401：AI 总结强制登录
    vip = db.is_vip(user)

    cached = SUMMARY_CACHE.get(url)
    cache_hit = bool(cached and time.time() - cached[0] <= SUMMARY_CACHE_TTL)

    # 免费用户按日限次：每次总结都计一次（含命中缓存的秒出），
    # 否则可借 1h 缓存对同一视频无限免费总结；预扣额度，任务失败时 run_summarize 退还（VIP 无限）
    if not vip:
        used = db.get_usage(user["id"], "summary")
        if used >= settings.FREE_SUMMARY_PER_DAY:
            raise HTTPException(
                429,
                f"今日免费 AI 总结额度（{settings.FREE_SUMMARY_PER_DAY} 次）已用完，"
                "开通 VIP 可无限次使用",
            )
        db.incr_usage(user["id"], "summary")  # 预扣，失败时 run_summarize 退还

    task_id = uuid.uuid4().hex[:12]
    title = (req.title or "").strip() or "未命名视频"
    with TASKS_LOCK:
        TASKS[task_id] = {
            "id": task_id,
            "url": url,
            "type": "summary",
            "status": "queued",
            "percent": 0.0,
            "summary": None,
            "error": None,
            "created_at": time.time(),
            "finished_at": None,
        }
    task = TASKS[task_id]

    if cache_hit:
        task.update(status="done", percent=100.0, summary=cached[1], finished_at=time.time())
        return {"task_id": task_id, "cached": True, "remaining": _summary_remaining(user, vip)}

    refund_user_id = None if vip else user["id"]
    threading.Thread(
        target=run_summarize, args=(task_id, url, title, refund_user_id), daemon=True
    ).start()
    return {"task_id": task_id, "cached": False, "remaining": _summary_remaining(user, vip)}


# ---------------------------------------------------------------------------
# 第一批 A：字幕下载 + 在线阅读。复用 summarizer 字幕链路，生成 SRT 文本回传
# 前端拿到 content 后既可页面内阅读，也可用 Blob 直接下载，无需额外文件端点
# ---------------------------------------------------------------------------

class SubtitleRequest(BaseModel):
    url: str


def run_subtitle(task_id: str, url: str) -> None:
    task = TASKS[task_id]
    workdir = TEMP_DIR / f"sub_{task_id}"
    try:
        task["status"] = "fetching"
        workdir.mkdir(exist_ok=True)
        cues, lang = summarizer.fetch_subtitles(url, workdir)
        srt = summarizer.build_srt(cues)
        task.update(
            status="done",
            percent=100.0,
            subtitle={"lang": lang, "format": "srt", "content": srt, "lines": len(cues)},
            finished_at=time.time(),
        )
    except Exception as exc:
        task.update(status="error", error=str(exc), finished_at=time.time())
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


@app.post("/api/subtitle")
def subtitle(req: SubtitleRequest):
    url = normalize_url(req.url.strip())
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "请输入合法的 http(s) 视频链接")
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持字幕下载")

    task_id = uuid.uuid4().hex[:12]
    with TASKS_LOCK:
        TASKS[task_id] = {
            "id": task_id,
            "url": url,
            "type": "subtitle",
            "status": "queued",
            "percent": 0.0,
            "subtitle": None,
            "error": None,
            "created_at": time.time(),
            "finished_at": None,
        }
    threading.Thread(target=run_subtitle, args=(task_id, url), daemon=True).start()
    return {"task_id": task_id}


# ---------------------------------------------------------------------------
# 第一批 C：思维导图。独立于 /api/summarize，纯新增；LLM 调用复用 SUMMARIZE_SEM 串行
# ---------------------------------------------------------------------------

MINDMAP_CACHE: dict[str, tuple[float, dict]] = {}  # url -> (完成时间, 思维导图结果)
MINDMAP_CACHE_TTL = 60 * 60


class MindmapRequest(BaseModel):
    url: str
    title: str | None = None


def run_mindmap(task_id: str, url: str, title: str) -> None:
    task = TASKS[task_id]
    workdir = TEMP_DIR / f"map_{task_id}"
    with SUMMARIZE_SEM:
        task["status"] = "summarizing"
        try:
            workdir.mkdir(exist_ok=True)
            cues, lang = summarizer.fetch_subtitles(url, workdir)
            transcript = summarizer.build_transcript(cues)
            markdown = summarizer.build_mindmap_markdown(title, transcript)
            result = {"markdown": markdown, "lang": lang}
            MINDMAP_CACHE[url] = (time.time(), result)
            task.update(status="done", percent=100.0, mindmap=result, finished_at=time.time())
        except Exception as exc:
            task.update(status="error", error=str(exc), finished_at=time.time())
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


@app.post("/api/mindmap")
def mindmap(req: MindmapRequest):
    url = normalize_url(req.url.strip())
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "请输入合法的 http(s) 视频链接")
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持思维导图")

    task_id = uuid.uuid4().hex[:12]
    title = (req.title or "").strip() or "未命名视频"
    with TASKS_LOCK:
        TASKS[task_id] = {
            "id": task_id,
            "url": url,
            "type": "mindmap",
            "status": "queued",
            "percent": 0.0,
            "mindmap": None,
            "error": None,
            "created_at": time.time(),
            "finished_at": None,
        }
    task = TASKS[task_id]

    cached = MINDMAP_CACHE.get(url)
    if cached and time.time() - cached[0] <= MINDMAP_CACHE_TTL:
        task.update(status="done", percent=100.0, mindmap=cached[1], finished_at=time.time())
        return {"task_id": task_id, "cached": True}

    threading.Thread(target=run_mindmap, args=(task_id, url, title), daemon=True).start()
    return {"task_id": task_id, "cached": False}


# ---------------------------------------------------------------------------
# 第二批 D：AI 对话追问（VIP 权益，迭代六由兑换码门控改为账号 VIP 门控）。
# 多轮、无状态：每次带全量 history，
# 上下文 = 压缩字幕稿（1h 缓存）+ 已有总结（读 SUMMARY_CACHE，不修改）
# ---------------------------------------------------------------------------

CHAT_TRANSCRIPT_CACHE: dict[str, tuple[float, str]] = {}  # url -> (时间, 字幕稿)
CHAT_TRANSCRIPT_TTL = 60 * 60


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    url: str
    title: str | None = None
    messages: list[ChatMessage] = []


def _chat_transcript(url: str, workdir_parent: Path) -> str:
    now = time.time()
    cached = CHAT_TRANSCRIPT_CACHE.get(url)
    if cached and now - cached[0] <= CHAT_TRANSCRIPT_TTL:
        return cached[1]
    workdir = workdir_parent / f"chat_{uuid.uuid4().hex[:8]}"
    try:
        workdir.mkdir(parents=True, exist_ok=True)
        cues, _lang = summarizer.fetch_subtitles(url, workdir)
        transcript = summarizer.build_transcript(cues)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    CHAT_TRANSCRIPT_CACHE[url] = (now, transcript)
    return transcript


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    user = auth.require_user(request)  # 未登录 401
    if not db.is_vip(user):
        raise HTTPException(403, "AI 对话追问为 VIP 权益，请先开通 VIP")
    url = normalize_url(req.url.strip())
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "请输入合法的 http(s) 视频链接")
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持 AI 对话")
    history = [m.model_dump() for m in req.messages]
    if not history or history[-1].get("role") != "user":
        raise HTTPException(400, "请至少提供一条用户提问")
    title = (req.title or "").strip() or "未命名视频"

    with SUMMARIZE_SEM:
        try:
            transcript = _chat_transcript(url, TEMP_DIR)
        except Exception as exc:
            raise HTTPException(422, f"获取字幕失败：{exc}")
        cached_summary = SUMMARY_CACHE.get(url)
        summary = cached_summary[1] if cached_summary else None
        reply = summarizer.chat_with_context(title, transcript, summary, history)
    return {"reply": reply}


# ---------------------------------------------------------------------------
# 迭代四：运营者 Cookies 上传页（限 localhost）。自动读取浏览器 cookies 失败时
# （App-Bound 加密 / cookie 库锁定）的手动兜底：运营者用浏览器扩展导出
# Netscape 格式 cookies.txt，在本机页面上传，落盘 backend/cookies.txt 长期生效。
# 安全：所有 /api/cookies/* 仅允许本机访问；status 只返回数量/域名/时间，绝不返回 cookie 值。
# 注意：若未来套 nginx 等反向代理，request.client.host 会变成代理本机 IP，
#       需改用 X-Forwarded-For 校验或独立内网端口（当前单机 uvicorn 部署无此问题）。
# ---------------------------------------------------------------------------

LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")


def _require_local(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in LOCAL_HOSTS:
        raise HTTPException(403, "运营者工具仅限本机（localhost）访问")


def _parse_netscape_cookies(content: str) -> tuple[int, list[str]]:
    """解析 Netscape cookies.txt 文本，返回 (有效 cookie 数, 去重域名列表)。

    只统计与脱敏，绝不返回 cookie 名/值，避免运营者登录态经接口泄露。
    有效行 = 去注释/空行后含 ≥7 个制表符分隔字段（domain…value）。
    """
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
    if not COOKIE_FILE.exists():
        return {"exists": False, "count": 0, "domains": [], "mtime": None}
    try:
        content = COOKIE_FILE.read_text(encoding="utf-8", errors="ignore")
        stat = COOKIE_FILE.stat()
    except OSError:
        return {"exists": False, "count": 0, "domains": [], "mtime": None}
    count, domains = _parse_netscape_cookies(content)
    return {
        "exists": True,
        "count": count,
        "domains": domains,
        "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime)),
    }


class CookieUploadRequest(BaseModel):
    content: str


class CookieVerifyRequest(BaseModel):
    url: str


@app.get("/api/cookies/status")
def cookies_status(request: Request):
    _require_local(request)
    return _cookie_status()


@app.post("/api/cookies/upload")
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
    COOKIE_FILE.write_text(content, encoding="utf-8")
    # 清掉可能残留的「浏览器来源」状态，确保后续请求走新上传的 cookies.txt
    COOKIE_STATE["current"] = None
    return _cookie_status()


@app.post("/api/cookies/clear")
def clear_cookies(request: Request):
    _require_local(request)
    if COOKIE_FILE.exists():
        COOKIE_FILE.unlink()
    COOKIE_STATE["current"] = None
    return _cookie_status()


@app.post("/api/cookies/verify")
def verify_cookies(req: CookieVerifyRequest, request: Request):
    """用当前 cookies.txt 实测能否解锁字幕（运营者上传后立即确认生效）。

    刻意不走 extract_info_unlocked：其 auth 错误回退会自动读浏览器 cookies 并
    落盘，可能覆盖运营者刚上传的文件。这里只用 base_opts()（含 cookie_opts）直连一次。
    """
    _require_local(request)
    url = normalize_url(req.url.strip())
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "请输入合法的 http(s) 视频链接")
    opts = base_opts()
    opts["skip_download"] = True
    opts["writesubtitles"] = True
    opts["writeautomaticsub"] = True
    apply_proxy(opts, url)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        raise HTTPException(422, f"验证失败：{exc}")

    def _langs_with_tracks(d: dict | None) -> set[str]:
        # 某些提取器会列出全部语言但 formats 为空，需过滤掉这类假阳性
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
        "cookies_active": COOKIE_FILE.exists(),
        "has_subtitle": bool(available),
        "subtitle_langs": langs,
        "matched_lang": matched,
    }


# ---------------------------------------------------------------------------
# 迭代六：账号体系（邮箱+密码，JWT）+ Stripe 支付（一次性 Checkout，VIP 30 天）
# 纯新增端点；密码 bcrypt、金额服务端权威、webhook 验签+幂等（见 app/auth.py、app/payments.py）
# ---------------------------------------------------------------------------

class RegisterRequest(BaseModel):
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


@app.post("/api/register")
def register(req: RegisterRequest):
    user = auth.register(req.email, req.password)
    return {"token": auth.create_token(user["id"]), "user": auth.public_user(user)}


@app.post("/api/login")
def login(req: LoginRequest):
    user = auth.login(req.email, req.password)
    return {"token": auth.create_token(user["id"]), "user": auth.public_user(user)}


@app.get("/api/me")
def me(request: Request):
    """未登录返回 {logged_in: false}（200，便于前端静默探测）；登录返回账号+VIP+额度。"""
    user = auth.get_current_user(request)
    if not user:
        return {"logged_in": False}
    vip = db.is_vip(user)
    return {
        "logged_in": True,
        "user": auth.public_user(user),
        "vip": vip,
        "summary_remaining": _summary_remaining(user, vip),
        "free_summary_per_day": settings.FREE_SUMMARY_PER_DAY,
    }


@app.get("/api/orders")
def orders(request: Request):
    user = auth.require_user(request)
    return {"orders": db.list_orders(user["id"])}


@app.post("/api/checkout")
def checkout(request: Request):
    """为当前登录用户创建 Stripe 一次性支付会话，返回托管支付页 URL。"""
    user = auth.require_user(request)
    try:
        session = payments.create_checkout_session(
            user, request.headers.get("origin"), request.headers.get("referer")
        )
    except payments.PaymentError as exc:
        raise HTTPException(503, str(exc))
    return session


@app.post("/api/webhooks/stripe")
async def stripe_webhook(request: Request):
    """Stripe 回调：必须用原始 body 验签（不能用解析后的 JSON）。"""
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")
    try:
        result = payments.handle_webhook(payload, sig_header)
    except payments.PaymentError as exc:
        raise HTTPException(400, str(exc))
    return {"received": True, **result}
