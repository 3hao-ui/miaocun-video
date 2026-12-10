"""后端运行期共享状态与路径常量（集中管理，避免路由拆分后的循环依赖）。"""

import threading
import time
from pathlib import Path

from app import security

BASE_DIR = Path(__file__).resolve().parent.parent
TEMP_DIR = BASE_DIR / "temp"
TEMP_DIR.mkdir(exist_ok=True)

COOKIE_FILE = BASE_DIR / "cookies.txt"

TASK_TTL_SECONDS = 30 * 60
MAX_CONCURRENT_DOWNLOADS = 2
MAX_TASKS = 500
MAX_CACHE_ENTRIES = 300

SUBTITLE_CACHE_TTL = 60 * 60
SUMMARY_CACHE_TTL = 60 * 60
MINDMAP_CACHE_TTL = 60 * 60
CHAT_TRANSCRIPT_TTL = 60 * 60

APP_STARTED_AT = time.time()

TASKS: dict[str, dict] = {}
TASKS_LOCK = threading.Lock()
DOWNLOAD_SEM = threading.Semaphore(MAX_CONCURRENT_DOWNLOADS)
SUMMARIZE_SEM = threading.Semaphore(1)
SUBTITLE_LOCK = threading.Lock()
SUBTITLE_KEY_LOCKS: dict[str, threading.Lock] = {}

SUBTITLE_CACHE: dict[str, tuple[float, list[tuple[float, str]], str]] = {}
SUMMARY_CACHE: dict[str, tuple[float, dict]] = {}
SUMMARY_MD_CACHE: dict[str, tuple[float, dict]] = {}
MINDMAP_CACHE: dict[str, tuple[float, dict]] = {}
CHAT_TRANSCRIPT_CACHE: dict[str, tuple[float, str]] = {}
CACHE_STATS: dict[str, int] = {"subtitle_hits": 0, "subtitle_misses": 0}

COOKIE_STATE: dict = {"current": None}
RATE_LIMITER = security.RateLimiter()


def cache_set(cache: dict, key: str, value, max_entries: int = MAX_CACHE_ENTRIES) -> None:
    """有界缓存写入：超限时按插入顺序淘汰最旧键，防止常驻内存膨胀。"""
    if key in cache:
        cache.pop(key, None)
    cache[key] = value
    while len(cache) > max_entries:
        oldest = next(iter(cache))
        cache.pop(oldest, None)


def record_task(task_id: str, task_data: dict) -> None:
    """写入任务并控制 TASKS 上限（超限时优先淘汰最旧的已完成任务）。"""
    with TASKS_LOCK:
        if len(TASKS) >= MAX_TASKS:
            finished = [
                (t.get("finished_at") or t.get("created_at") or 0.0, tid)
                for tid, t in TASKS.items()
                if t.get("status") in ("done", "error")
            ]
            finished.sort()
            for _, tid in finished[: max(1, len(TASKS) - MAX_TASKS + 1)]:
                TASKS.pop(tid, None)
        TASKS[task_id] = task_data


def reset_runtime_state() -> None:
    """清理内存任务、缓存、Cookie 运行态与限流窗口（供测试隔离使用）。"""
    with TASKS_LOCK:
        TASKS.clear()
    SUBTITLE_CACHE.clear()
    SUBTITLE_KEY_LOCKS.clear()
    SUMMARY_CACHE.clear()
    SUMMARY_MD_CACHE.clear()
    MINDMAP_CACHE.clear()
    CHAT_TRANSCRIPT_CACHE.clear()
    CACHE_STATS["subtitle_hits"] = 0
    CACHE_STATS["subtitle_misses"] = 0
    COOKIE_STATE["current"] = None
    RATE_LIMITER.reset()
