"""抖音免 Cookie 解析回退。

原理：无头浏览器打开抖音网页，由抖音自有前端 JS 在其匿名会话内完成签名请求，
捕获页面自身发出的 aweme/detail 接口响应，提取无水印播放地址。
不逆向签名算法、不使用用户 Cookie、不依赖第三方解析服务。
"""

import asyncio
import re
import threading
import time

from playwright.async_api import async_playwright

from app import settings

CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
WAIT_SECONDS = 30
CACHE_TTL_SECONDS = 10 * 60
_CACHE: dict[str, tuple[float, dict]] = {}
_DOUYIN_SEM = threading.Semaphore(settings.MAX_CONCURRENT_DOUYIN)


def is_douyin_url(url: str) -> bool:
    return "douyin.com" in url


def extract_aweme_id(url: str) -> str | None:
    m = re.search(r"douyin\.com/(?:video|note)/(\d+)", url)
    return m.group(1) if m else None


def _is_short_douyin_url(url: str) -> bool:
    return bool(re.search(r"v\.douyin\.com/[A-Za-z0-9]+", url))


def _human_duration(ms: int | None) -> str | None:
    if not ms:
        return None
    seconds = int(ms) // 1000
    m, s = divmod(seconds, 60)
    return f"{m}:{s:02d}"


async def _capture(target_url: str) -> dict | None:
    captured: dict = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            ctx = await browser.new_context(
                user_agent=CHROME_UA,
                viewport={"width": 1280, "height": 800},
                locale="zh-CN",
            )
            page = await ctx.new_page()

            async def on_response(resp):
                if captured or "aweme/detail" not in resp.url:
                    return
                try:
                    body = await resp.json()
                except Exception:
                    return
                item = body.get("aweme_detail") or {}
                video = item.get("video") or {}
                play = (video.get("play_addr") or {}).get("url_list") or []
                if play:
                    captured.update(
                        desc=item.get("desc"),
                        duration=video.get("duration") or item.get("duration"),
                        cover=(video.get("cover") or {}).get("url_list", [""])[0],
                        play=play[0],
                    )

            page.on("response", on_response)
            await page.goto(
                target_url,
                wait_until="domcontentloaded",
                timeout=45000,
            )
            for _ in range(WAIT_SECONDS):
                if captured:
                    break
                await page.wait_for_timeout(1000)
        finally:
            await browser.close()
    return captured or None


def parse_douyin(url: str) -> dict | None:
    aweme_id = extract_aweme_id(url)
    if aweme_id:
        cache_key = aweme_id
        target_url = f"https://www.douyin.com/video/{aweme_id}"
    elif _is_short_douyin_url(url):
        cache_key = url.split("#", 1)[0]
        target_url = cache_key
    else:
        return None
    hit = _CACHE.get(cache_key)
    if hit and time.time() - hit[0] < CACHE_TTL_SECONDS:
        return hit[1]
    with _DOUYIN_SEM:
        hit = _CACHE.get(cache_key)
        if hit and time.time() - hit[0] < CACHE_TTL_SECONDS:
            return hit[1]
        try:
            result = asyncio.run(_capture(target_url))
        except Exception:
            return None
    if not result:
        return None
    payload = {
        "title": result.get("desc") or "抖音视频",
        "uploader": None,
        "duration": _human_duration(result.get("duration")),
        "thumbnail": result.get("cover") or None,
        "platform": "Douyin",
        "qualities": [{"key": "best", "label": "无水印原画", "height": None, "size": None}],
        "direct": [
            {
                "height": 0,
                "label": "无水印直链",
                "ext": "mp4",
                "size": None,
                "url": result["play"],
                # 抖音 CDN 校验 Referer/UA，浏览器新标签页带不上头，真直链不可行
                "needs_headers": True,
            }
        ],
    }
    _CACHE[cache_key] = (time.time(), payload)
    return payload
