"""媒体解析与下载路由。"""

import threading
import time
import uuid

import yt_dlp
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import douyin_fallback, state
from app.services import media

router = APIRouter()


class ParseRequest(BaseModel):
    url: str


class DownloadRequest(BaseModel):
    url: str
    quality: str = "best"


@router.get("/api/health")
def health():
    with state.TASKS_LOCK:
        active_tasks = sum(
            1 for t in state.TASKS.values() if t.get("status") not in ("done", "error")
        )
    return {
        "ok": True,
        "yt-dlp": yt_dlp.version.__version__,
        "uptime_seconds": max(0, int(time.time() - state.APP_STARTED_AT)),
        "active_tasks": active_tasks,
        "subtitle_cache_size": len(state.SUBTITLE_CACHE),
        "cache_stats": dict(state.CACHE_STATS),
    }


@router.post("/api/parse")
def parse(req: ParseRequest, request: Request):
    media.check_rate_limit(request, "parse", 30, 60)
    url = media.validate_url(req.url)
    try:
        info = media.extract_info_unlocked(url, list_subtitles=True)
    except Exception as exc:
        if douyin_fallback.is_douyin_url(url):
            fallback = douyin_fallback.parse_douyin(url)
            if fallback:
                return fallback
        msg = f"解析失败：{exc}"
        if media.is_auth_error(str(exc)):
            msg += (
                "（该平台需要登录态：已尝试自动读取本机浏览器 cookies；"
                "若仍失败，请关闭已登录该平台的浏览器后重试一次，"
                "解锁成功后 cookies 会自动保存到 backend/cookies.txt 长期生效）"
            )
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
        q["size"] = media.human_size(q["size"])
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
        d["size"] = media.human_size(d["size"])

    return {
        "title": info.get("title") or "未命名视频",
        "uploader": info.get("uploader") or info.get("channel"),
        "duration": media.human_duration(info.get("duration")),
        "thumbnail": info.get("thumbnail"),
        "platform": info.get("extractor_key") or info.get("extractor"),
        "has_subtitle": bool(info.get("subtitles") or info.get("automatic_captions")),
        "qualities": qualities,
        "direct": direct,
    }


@router.post("/api/download")
def download(req: DownloadRequest, request: Request):
    media.check_rate_limit(request, "download", 15, 60)
    url = media.validate_url(req.url)
    task_id = uuid.uuid4().hex[:12]
    target_url = url
    extra_headers = None
    if douyin_fallback.is_douyin_url(url) and state.COOKIE_STATE["current"] is None:
        fallback = douyin_fallback.parse_douyin(url)
        if fallback:
            target_url = fallback["direct"][0]["url"]
            extra_headers = {
                "Referer": "https://www.douyin.com/",
                "User-Agent": douyin_fallback.CHROME_UA,
            }
    state.record_task(
        task_id,
        {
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
        },
    )
    threading.Thread(
        target=media.run_download,
        args=(task_id, url, req.quality, target_url, extra_headers),
        daemon=True,
    ).start()
    return {"task_id": task_id}


@router.get("/api/tasks/{task_id}")
def task_status(task_id: str):
    with state.TASKS_LOCK:
        task = state.TASKS.get(task_id)
    if not task:
        raise HTTPException(404, "任务不存在或已过期")
    return task


@router.get("/api/file/{task_id}")
def task_file(task_id: str):
    with state.TASKS_LOCK:
        task = state.TASKS.get(task_id)
    if not task or task["status"] != "done" or not task["filename"]:
        raise HTTPException(409, "文件尚未准备好")
    path = state.TEMP_DIR / task_id / task["filename"]
    if not path.is_file():
        raise HTTPException(410, "文件已被清理，请重新下载")
    return FileResponse(path, filename=task["filename"], media_type="application/octet-stream")
