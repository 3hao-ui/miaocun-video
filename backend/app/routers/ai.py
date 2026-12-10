"""AI 总结（含 SSE 流式推送）、字幕三格式提取、思维导图、流式对话与历史记录路由。"""

import json
import threading
import time
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app import auth, db, douyin_fallback, security, settings, state, summarizer
from app.services import media

router = APIRouter()


class SummarizeRequest(BaseModel):
    url: str
    title: str | None = None
    platform: str | None = None
    thumbnail: str | None = None
    duration: str | None = None


class SubtitleRequest(BaseModel):
    url: str


class MindmapRequest(BaseModel):
    url: str
    title: str | None = None


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    url: str
    title: str | None = None
    messages: list[ChatMessage] = []


def summary_remaining(user: dict, vip: bool) -> int | None:
    """免费用户返回今日剩余 AI 总结次数；VIP 返回 None（无限）。"""
    if vip:
        return None
    return max(0, settings.FREE_SUMMARY_PER_DAY - db.get_usage(user["id"], "summary"))


def mindmap_remaining(user: dict, vip: bool) -> int | None:
    """免费用户返回今日剩余思维导图次数；VIP 返回 None（无限）。"""
    if vip:
        return None
    return max(0, settings.FREE_MINDMAP_PER_DAY - db.get_usage(user["id"], "mindmap"))


def run_summarize(
    task_id: str,
    url: str,
    title: str,
    refund_user_id: str | None = None,
    cache_key: str | None = None,
    history_meta: dict | None = None,
) -> None:
    task = state.TASKS[task_id]
    key = cache_key or security.canonical_cache_key(url)
    with state.SUMMARIZE_SEM:
        task["status"] = "summarizing"
        try:
            cues, lang = summarizer.get_subtitles_cached(url, state.TEMP_DIR, key)
            transcript = summarizer.build_transcript(cues)
            result = summarizer.summarize_video(title, transcript)
            result["lang"] = lang
            now = time.time()
            md_text = summarizer.summary_json_to_markdown(title, result)
            state.cache_set(state.SUMMARY_CACHE, key, (now, result))
            state.cache_set(state.SUMMARY_MD_CACHE, key, (now, {"markdown": md_text, "lang": lang}))
            if history_meta and history_meta.get("user_id"):
                db.upsert_history(
                    user_id=history_meta["user_id"],
                    url=url,
                    canonical_url=key,
                    title=title,
                    platform=history_meta.get("platform"),
                    thumbnail=history_meta.get("thumbnail"),
                    duration=history_meta.get("duration"),
                    summary_md=md_text,
                )
            task.update(status="done", percent=100.0, summary=result, finished_at=now)
        except Exception as exc:
            if refund_user_id:
                db.decr_usage(refund_user_id, "summary")
            task.update(status="error", error=str(exc), finished_at=time.time())


def _sse_frame(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/api/summarize")
def summarize(req: SummarizeRequest, request: Request):
    url = media.validate_url(req.url)
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持 AI 总结")

    user = auth.require_user(request)
    vip = db.is_vip(user)

    cache_key = security.canonical_cache_key(url)
    cached = state.SUMMARY_CACHE.get(cache_key)
    cache_hit = bool(cached and time.time() - cached[0] <= state.SUMMARY_CACHE_TTL)

    if not vip:
        reserved, _ = db.reserve_usage(user["id"], "summary", settings.FREE_SUMMARY_PER_DAY)
        if not reserved:
            raise HTTPException(
                429,
                f"今日免费 AI 总结额度（{settings.FREE_SUMMARY_PER_DAY} 次）已用完，"
                "开通 VIP 可无限次使用",
            )

    task_id = uuid.uuid4().hex[:12]
    title = (req.title or "").strip() or "未命名视频"
    history_meta = {
        "user_id": user["id"],
        "platform": req.platform,
        "thumbnail": req.thumbnail,
        "duration": req.duration,
    }
    task = {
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
    state.record_task(task_id, task)

    if cache_hit:
        task.update(status="done", percent=100.0, summary=cached[1], finished_at=time.time())
        db.upsert_history(
            user_id=user["id"],
            url=url,
            canonical_url=cache_key,
            title=title,
            platform=req.platform,
            thumbnail=req.thumbnail,
            duration=req.duration,
            summary_md=summarizer.summary_json_to_markdown(title, cached[1]),
        )
        return {"task_id": task_id, "cached": True, "remaining": summary_remaining(user, vip)}

    refund_user_id = None if vip else user["id"]
    threading.Thread(
        target=run_summarize,
        args=(task_id, url, title, refund_user_id, cache_key, history_meta),
        daemon=True,
    ).start()
    return {"task_id": task_id, "cached": False, "remaining": summary_remaining(user, vip)}


@router.post("/api/summarize/stream")
def summarize_stream(req: SummarizeRequest, request: Request):
    url = media.validate_url(req.url)
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持 AI 总结")

    user = auth.require_user(request)
    vip = db.is_vip(user)
    if not vip:
        reserved, _ = db.reserve_usage(user["id"], "summary", settings.FREE_SUMMARY_PER_DAY)
        if not reserved:
            raise HTTPException(
                429,
                f"今日免费 AI 总结额度（{settings.FREE_SUMMARY_PER_DAY} 次）已用完，"
                "开通 VIP 可无限次使用",
            )

    remaining = summary_remaining(user, vip)
    refund_user_id = None if vip else user["id"]
    title = (req.title or "").strip() or "未命名视频"
    cache_key = security.canonical_cache_key(url)

    def _save_history(md_text: str) -> None:
        db.upsert_history(
            user_id=user["id"],
            url=url,
            canonical_url=cache_key,
            title=title,
            platform=req.platform,
            thumbnail=req.thumbnail,
            duration=req.duration,
            summary_md=md_text,
        )

    def event_generator():
        now = time.time()
        md_hit = state.SUMMARY_MD_CACHE.get(cache_key)
        if md_hit and now - md_hit[0] <= state.SUMMARY_CACHE_TTL:
            cached_md = md_hit[1]
            _save_history(cached_md["markdown"])
            yield _sse_frame(
                "meta",
                {"cached": True, "lang": cached_md.get("lang"), "remaining": remaining},
            )
            yield _sse_frame("delta", {"text": cached_md["markdown"]})
            yield _sse_frame(
                "done",
                {
                    "markdown": cached_md["markdown"],
                    "lang": cached_md.get("lang"),
                    "cached": True,
                    "remaining": remaining,
                },
            )
            return

        json_hit = state.SUMMARY_CACHE.get(cache_key)
        if json_hit and now - json_hit[0] <= state.SUMMARY_CACHE_TTL:
            md_text = summarizer.summary_json_to_markdown(title, json_hit[1])
            lang = json_hit[1].get("lang")
            state.cache_set(state.SUMMARY_MD_CACHE, cache_key, (now, {"markdown": md_text, "lang": lang}))
            _save_history(md_text)
            yield _sse_frame("meta", {"cached": True, "lang": lang, "remaining": remaining})
            yield _sse_frame("delta", {"text": md_text})
            yield _sse_frame(
                "done",
                {"markdown": md_text, "lang": lang, "cached": True, "remaining": remaining},
            )
            return

        refunded = False
        try:
            with state.SUMMARIZE_SEM:
                yield _sse_frame("status", {"message": "正在提取视频字幕…"})
                cues, lang = summarizer.get_subtitles_cached(url, state.TEMP_DIR, cache_key)
                transcript = summarizer.build_transcript(cues)
                yield _sse_frame("meta", {"cached": False, "lang": lang, "remaining": remaining})

                chunks: list[str] = []
                for kind, payload in summarizer.stream_summarize_video(title, transcript):
                    if kind == "status":
                        yield _sse_frame("status", {"message": payload})
                    elif kind == "delta":
                        chunks.append(payload)
                        yield _sse_frame("delta", {"text": payload})

                full_md = summarizer._strip_fence("".join(chunks))
                if not full_md:
                    raise RuntimeError("AI 未返回有效总结内容")
                if not full_md.lstrip().startswith("#"):
                    full_md = f"# {title}\n\n{full_md}"
                state.cache_set(
                    state.SUMMARY_MD_CACHE,
                    cache_key,
                    (time.time(), {"markdown": full_md, "lang": lang}),
                )
                _save_history(full_md)
                yield _sse_frame(
                    "done",
                    {
                        "markdown": full_md,
                        "lang": lang,
                        "cached": False,
                        "remaining": remaining,
                    },
                )
        except BaseException as exc:
            if refund_user_id and not refunded:
                db.decr_usage(refund_user_id, "summary")
                refunded = True
            if isinstance(exc, Exception):
                yield _sse_frame("error", {"message": str(exc)})
            else:
                raise

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def run_subtitle(task_id: str, url: str, cache_key: str | None = None) -> None:
    task = state.TASKS[task_id]
    key = cache_key or security.canonical_cache_key(url)
    try:
        task["status"] = "fetching"
        cues, lang = summarizer.get_subtitles_cached(url, state.TEMP_DIR, key)
        srt = summarizer.build_srt(cues)
        vtt = summarizer.build_vtt(cues)
        txt = summarizer.build_txt(cues)
        task.update(
            status="done",
            percent=100.0,
            subtitle={
                "lang": lang,
                "format": "srt",
                "content": srt,
                "vtt": vtt,
                "txt": txt,
                "lines": len(cues),
            },
            finished_at=time.time(),
        )
    except Exception as exc:
        task.update(status="error", error=str(exc), finished_at=time.time())


@router.post("/api/subtitle")
def subtitle(req: SubtitleRequest, request: Request):
    media.check_rate_limit(request, "subtitle", 20, 60)
    url = media.validate_url(req.url)
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持字幕下载")

    task_id = uuid.uuid4().hex[:12]
    cache_key = security.canonical_cache_key(url)
    state.record_task(
        task_id,
        {
            "id": task_id,
            "url": url,
            "type": "subtitle",
            "status": "queued",
            "percent": 0.0,
            "subtitle": None,
            "error": None,
            "created_at": time.time(),
            "finished_at": None,
        },
    )
    threading.Thread(target=run_subtitle, args=(task_id, url, cache_key), daemon=True).start()
    return {"task_id": task_id}


def run_mindmap(
    task_id: str,
    url: str,
    title: str,
    refund_user_id: str | None = None,
    cache_key: str | None = None,
) -> None:
    task = state.TASKS[task_id]
    key = cache_key or security.canonical_cache_key(url)
    with state.SUMMARIZE_SEM:
        task["status"] = "summarizing"
        try:
            cues, lang = summarizer.get_subtitles_cached(url, state.TEMP_DIR, key)
            transcript = summarizer.build_transcript(cues)
            markdown = summarizer.build_mindmap_markdown(title, transcript)
            result = {"markdown": markdown, "lang": lang}
            state.cache_set(state.MINDMAP_CACHE, key, (time.time(), result))
            task.update(status="done", percent=100.0, mindmap=result, finished_at=time.time())
        except Exception as exc:
            if refund_user_id:
                db.decr_usage(refund_user_id, "mindmap")
            task.update(status="error", error=str(exc), finished_at=time.time())


@router.post("/api/mindmap")
def mindmap(req: MindmapRequest, request: Request):
    media.check_rate_limit(request, "mindmap", 20, 60)
    url = media.validate_url(req.url)
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持思维导图")

    user = auth.require_user(request)
    vip = db.is_vip(user)
    if not vip:
        reserved, _ = db.reserve_usage(user["id"], "mindmap", settings.FREE_MINDMAP_PER_DAY)
        if not reserved:
            raise HTTPException(
                429,
                f"今日免费思维导图额度（{settings.FREE_MINDMAP_PER_DAY} 次）已用完，"
                "开通 VIP 可无限次使用",
            )

    task_id = uuid.uuid4().hex[:12]
    title = (req.title or "").strip() or "未命名视频"
    task = {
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
    state.record_task(task_id, task)

    cache_key = security.canonical_cache_key(url)
    cached = state.MINDMAP_CACHE.get(cache_key)
    if cached and time.time() - cached[0] <= state.MINDMAP_CACHE_TTL:
        task.update(status="done", percent=100.0, mindmap=cached[1], finished_at=time.time())
        return {"task_id": task_id, "cached": True, "remaining": mindmap_remaining(user, vip)}

    refund_user_id = None if vip else user["id"]
    threading.Thread(
        target=run_mindmap, args=(task_id, url, title, refund_user_id, cache_key), daemon=True
    ).start()
    return {"task_id": task_id, "cached": False, "remaining": mindmap_remaining(user, vip)}


def _chat_transcript(url: str, cache_key: str | None = None) -> str:
    now = time.time()
    key = cache_key or security.canonical_cache_key(url)
    cached = state.CHAT_TRANSCRIPT_CACHE.get(key)
    if cached and now - cached[0] <= state.CHAT_TRANSCRIPT_TTL:
        return cached[1]
    cues, _lang = summarizer.get_subtitles_cached(url, state.TEMP_DIR, key)
    transcript = summarizer.build_transcript(cues)
    state.cache_set(state.CHAT_TRANSCRIPT_CACHE, key, (now, transcript))
    return transcript


def _cached_summary_for_chat(cache_key: str) -> dict | None:
    cached_summary = state.SUMMARY_CACHE.get(cache_key)
    if cached_summary:
        return cached_summary[1]
    md_cached = state.SUMMARY_MD_CACHE.get(cache_key)
    if md_cached:
        return {"markdown": md_cached[1].get("markdown", "")}
    return None


@router.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    user = auth.require_user(request)
    if not db.is_vip(user):
        raise HTTPException(403, "AI 对话追问为 VIP 权益，请先开通 VIP")
    url = media.validate_url(req.url)
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持 AI 对话")
    history = [m.model_dump() for m in req.messages]
    if not history or history[-1].get("role") != "user":
        raise HTTPException(400, "请至少提供一条用户提问")
    title = (req.title or "").strip() or "未命名视频"

    cache_key = security.canonical_cache_key(url)
    with state.SUMMARIZE_SEM:
        try:
            transcript = _chat_transcript(url, cache_key)
        except Exception as exc:
            raise HTTPException(422, f"获取字幕失败：{exc}")
        summary = _cached_summary_for_chat(cache_key)
        reply = summarizer.chat_with_context(title, transcript, summary, history)
    return {"reply": reply}


@router.post("/api/chat/stream")
def chat_stream(req: ChatRequest, request: Request):
    user = auth.require_user(request)
    if not db.is_vip(user):
        raise HTTPException(403, "AI 对话追问为 VIP 权益，请先开通 VIP")
    url = media.validate_url(req.url)
    if douyin_fallback.is_douyin_url(url):
        raise HTTPException(422, "抖音视频没有可提取的字幕，暂不支持 AI 对话")
    history = [m.model_dump() for m in req.messages]
    if not history or history[-1].get("role") != "user":
        raise HTTPException(400, "请至少提供一条用户提问")
    title = (req.title or "").strip() or "未命名视频"
    cache_key = security.canonical_cache_key(url)

    def event_generator():
        try:
            with state.SUMMARIZE_SEM:
                transcript = _chat_transcript(url, cache_key)
                summary = _cached_summary_for_chat(cache_key)
                chunks: list[str] = []
                for delta in summarizer.stream_chat_with_context(title, transcript, summary, history):
                    chunks.append(delta)
                    yield _sse_frame("delta", {"text": delta})
                reply = "".join(chunks).strip()
                if not reply:
                    raise RuntimeError("AI 未返回有效回答")
                yield _sse_frame("done", {"reply": reply})
        except Exception as exc:
            yield _sse_frame("error", {"message": str(exc)})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/history")
def list_user_history(request: Request):
    user = auth.require_user(request)
    return {"items": db.list_history(user["id"])}


@router.delete("/api/history/{item_id}")
def delete_user_history(item_id: str, request: Request):
    user = auth.require_user(request)
    if not db.delete_history(user["id"], item_id):
        raise HTTPException(404, "历史记录不存在")
    return {"ok": True}
