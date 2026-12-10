"""FastAPI 应用装配入口（含 lifespan、结构化请求日志与 X-Request-ID 追踪）。"""

import logging
import os
import time
import urllib.request
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app import db, settings, state
from app.routers import ai, auth as auth_router, cookies, media as media_router
from app.routers.cookies import _require_local
from app.services import media as media_service

logger = logging.getLogger("miaocun")
if not logger.handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

# 强制 API 外联绕过本机系统代理，直连 LLM / Stripe
os.environ["NO_PROXY"] = "*"
os.environ["no_proxy"] = "*"
urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    media_service.start_cleanup_thread()
    yield


app = FastAPI(title="万能视频下载", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins(),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    rid = (request.headers.get("x-request-id") or "").strip() or uuid.uuid4().hex[:12]
    start = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - start) * 1000
    response.headers["X-Request-ID"] = rid
    logger.info(
        "%s %s -> %s (%.1fms) rid=%s",
        request.method,
        request.url.path,
        response.status_code,
        elapsed_ms,
        rid,
    )
    return response


app.include_router(media_router.router)
app.include_router(ai.router)
app.include_router(auth_router.router)
app.include_router(cookies.router)

# 兼容导出（保持测试及外部引用平滑迁移）
TASKS = state.TASKS
TASKS_LOCK = state.TASKS_LOCK
SUBTITLE_CACHE = state.SUBTITLE_CACHE
SUMMARY_CACHE = state.SUMMARY_CACHE
SUMMARY_MD_CACHE = state.SUMMARY_MD_CACHE
MINDMAP_CACHE = state.MINDMAP_CACHE
CHAT_TRANSCRIPT_CACHE = state.CHAT_TRANSCRIPT_CACHE
COOKIE_STATE = state.COOKIE_STATE
RATE_LIMITER = state.RATE_LIMITER
COOKIE_FILE = state.COOKIE_FILE

__all__ = [
    "app",
    "state",
    "TASKS",
    "TASKS_LOCK",
    "SUBTITLE_CACHE",
    "SUMMARY_CACHE",
    "SUMMARY_MD_CACHE",
    "MINDMAP_CACHE",
    "CHAT_TRANSCRIPT_CACHE",
    "COOKIE_STATE",
    "RATE_LIMITER",
    "COOKIE_FILE",
    "_require_local",
]
