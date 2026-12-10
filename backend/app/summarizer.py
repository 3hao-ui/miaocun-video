"""AI 视频总结：字幕获取与解析（一期精简版，链路第①②步）。

设计约束（见 docs/方案设计.md）：
- yt-dlp 只做库调用，字幕优先中文人工字幕 → B站 AI 字幕(ai-zh) → 自动字幕 → 任意语言；
- 无字幕视频抛 NoSubtitleError，由 API 层转成中文提示（一期不做 ASR 兜底）。
"""

import json
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from pathlib import Path

import yt_dlp

from app import security, settings, state

# 语言优先级：简中 → 繁中 → B站AI中文 → 英文 → 其余任意（yt-dlp 按顺序匹配可用语言）
LANG_PRIORITY = ("zh-Hans", "zh-CN", "zh-Hant", "zh-TW", "zh", "ai-zh", "yue", "en")

_TAG_RE = re.compile(r"<[^>]+>")


class NoSubtitleError(RuntimeError):
    """视频没有可用字幕（含平台自动字幕）。"""


def _ts_to_seconds(ts: str) -> float:
    ts = ts.strip().replace(",", ".")
    parts = ts.split(":")
    while len(parts) < 3:
        parts.insert(0, "0")
    h, m, s = parts[-3:]
    return int(h) * 3600 + int(m) * 60 + float(s)


def parse_subtitle_file(path: Path) -> list[tuple[float, str]]:
    """解析 VTT/SRT 为 (起始秒, 文本) 列表；去除滚动字幕的相邻重复行。"""
    raw = path.read_text(encoding="utf-8", errors="ignore")
    cues: list[tuple[float, str]] = []
    last_text: str | None = None
    for block in re.split(r"\r?\n\s*\r?\n", raw):
        lines = [ln for ln in block.splitlines() if ln.strip()]
        ts_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if ts_idx is None:
            continue
        try:
            start = _ts_to_seconds(lines[ts_idx].split("-->")[0])
        except ValueError:
            continue
        # 滚动字幕在同一 cue 内会重复文本行，逐行做相邻去重
        seen: list[str] = []
        for ln in lines[ts_idx + 1:]:
            t = _TAG_RE.sub("", ln).replace("\xa0", " ").strip()
            if t and (not seen or seen[-1] != t):
                seen.append(t)
        text = " ".join(seen).strip()
        if not text or text == last_text:
            continue
        last_text = text
        cues.append((start, text))
    return cues


def fetch_subtitles(url: str, workdir: Path) -> tuple[list[tuple[float, str]], str]:
    """下载并解析视频字幕。返回 (字幕行列表, 实际语言代码)。

    workdir 需为空目录；产物为 <id>.<lang>.vtt/srt，由调用方负责清理。
    """
    from app.services import media as core

    opts = core.base_opts()
    opts.update(
        {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            # 排除项必须在 ".*" 之后：yt-dlp 的 "-lang" 只移除此前已加入的语言，
            # 而 B站把弹幕(danmaku)暴露成字幕轨，放前面会被通配重新加回
            "subtitleslangs": list(LANG_PRIORITY) + [".*", "-danmaku", "-live_chat"],
            "subtitlesformat": "vtt/srt/best",
            "outtmpl": str(workdir / "%(id)s.%(ext)s"),
        }
    )
    core.apply_proxy(opts, url)
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])

    files = sorted(workdir.glob("*.vtt")) + sorted(workdir.glob("*.srt"))
    if not files:
        raise NoSubtitleError("该视频没有可用字幕（含平台自动字幕），暂不支持 AI 总结")

    def lang_of(path: Path) -> str:
        parts = path.stem.split(".")
        return parts[-1] if len(parts) > 1 else ""

    # 文件名形如 <id>.<lang>.vtt；多语言时按 LANG_PRIORITY 选轨
    # （不能按字母序：B站 AI 翻译轨如 ai-ar 会排在 ai-zh 前面被误选）
    target = None
    for wanted in LANG_PRIORITY:
        target = next((f for f in files if lang_of(f) == wanted), None)
        if target:
            break
    if target is None:
        target = files[0]
    lang = lang_of(target) or "unknown"

    cues = parse_subtitle_file(target)
    if not cues:
        raise NoSubtitleError("字幕内容为空或格式无法解析，暂不支持 AI 总结")
    return cues, lang


def get_subtitles_cached(
    url: str,
    workdir_parent: Path | None = None,
    cache_key: str | None = None,
) -> tuple[list[tuple[float, str]], str]:
    """统一字幕缓存（1h TTL + 按 key 单飞锁 + 有界淘汰），避免并发重复拉取同一视频。"""
    key = cache_key or security.canonical_cache_key(url)
    now = time.time()
    with state.SUBTITLE_LOCK:
        hit = state.SUBTITLE_CACHE.get(key)
        if hit and now - hit[0] <= state.SUBTITLE_CACHE_TTL:
            state.CACHE_STATS["subtitle_hits"] += 1
            return hit[1], hit[2]
        key_lock = state.SUBTITLE_KEY_LOCKS.setdefault(key, threading.Lock())

    with key_lock:
        now = time.time()
        with state.SUBTITLE_LOCK:
            hit = state.SUBTITLE_CACHE.get(key)
            if hit and now - hit[0] <= state.SUBTITLE_CACHE_TTL:
                state.CACHE_STATS["subtitle_hits"] += 1
                return hit[1], hit[2]

        parent = workdir_parent or state.TEMP_DIR
        workdir = parent / f"subcache_{uuid.uuid4().hex[:10]}"
        try:
            workdir.mkdir(parents=True, exist_ok=True)
            cues, lang = fetch_subtitles(url, workdir)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

        with state.SUBTITLE_LOCK:
            state.CACHE_STATS["subtitle_misses"] += 1
            state.cache_set(state.SUBTITLE_CACHE, key, (time.time(), cues, lang))
        return cues, lang


def format_timestamp(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def build_transcript(cues: list[tuple[float, str]], target_paragraphs: int = 12) -> str:
    """把字幕行拼成带时间戳段落的纯文本，供 LLM 使用。

    分段长度自适应（总字数/目标段数，夹在 60~800 字）：短视频也有多个时间戳标记，
    章节时间线才拿得到互不相同的 start；长视频标记数不至于爆炸。
    """
    total = sum(len(t) for _, t in cues)
    step = min(800, max(60, total // max(1, target_paragraphs)))
    chunks: list[str] = []
    buf: list[str] = []
    buf_chars = 0
    chunk_start = cues[0][0] if cues else 0.0
    for start, text in cues:
        if buf_chars >= step:
            chunks.append(f"[{format_timestamp(chunk_start)}] " + "".join(buf))
            buf, buf_chars, chunk_start = [], 0, start
        buf.append(text)
        buf_chars += len(text)
    if buf:
        chunks.append(f"[{format_timestamp(chunk_start)}] " + "".join(buf))
    return "\n".join(chunks)


# ---------------------------------------------------------------------------
# LLM 链路（OpenAI 兼容抽象：默认 DeepSeek，可通过 llm_base_url / llm_model 切换）
# ---------------------------------------------------------------------------

MAX_OUTPUT_TOKENS = 4096
CONFIG_FILE = settings.CONFIG_FILE
# 上下文留足余量取 40000 字
MAX_TRANSCRIPT_CHARS = 40000
MAX_CHUNKS = 8

_SUMMARY_SHAPE = """{
  "summary": ["总括段落1", "总括段落2（可选）"],
  "highlights": ["核心要点，最多6条"],
  "tags": ["话题标签", "3到6个"],
  "chapters": [{"start": "mm:ss", "title": "章节标题", "summary": "百字内章节摘要"}],
  "terms": [{"term": "术语", "definition": "一句话解释"}]
}"""

SUMMARIZE_SYSTEM = (
    "你是视频内容分析助手。根据视频标题和带 [mm:ss] 时间戳的字幕稿做总结，"
    "输出严格的 JSON（不要 Markdown 代码块、不要多余文字），结构如下：\n"
    f"{_SUMMARY_SHAPE}\n"
    "要求：全部用简体中文；chapters 为 3~10 个，按时间顺序覆盖全片，"
    "start 必须取自字幕稿中出现过的时间戳，且相邻章节的 start 不得相同；"
    "terms 收录视频中的重要概念、专有名词或事件名（3~8 个，附一句话解释），"
    "确实没有任何概念时才给空数组；忠实原意，不编造。"
)

CHUNK_SYSTEM = (
    "你是视频内容分析助手。用户给你长视频字幕稿的一个片段（带 [mm:ss] 绝对时间戳），"
    '请提取 JSON（不要代码块）：{"chapters": [{"start": "mm:ss", "title": "...", "summary": "百字内"}], '
    '"key_points": ["要点，最多8条"], "terms": [{"term": "...", "definition": "..."}]}。'
    "chapters 的 start 必须取自片段内出现过的时间戳，相邻章节的 start 不得相同；忠实原意，全部简体中文。"
)

MERGE_SYSTEM = (
    "你是视频内容分析助手。用户给你同一视频按时间顺序切分的若干片段的分析结果（JSON 数组），"
    "请合并成整个视频的最终总结，输出严格 JSON（不要代码块），结构如下：\n"
    f"{_SUMMARY_SHAPE}\n"
    "chapters 直接沿用各片段 chapters（合并相邻过碎的章节，总数 4~12），start 保持原时间戳；"
    "terms 去重后最多 8 个；全部简体中文，忠实原意。"
)


class LLMNotConfiguredError(RuntimeError):
    """未配置 LLM API Key。"""


def llm_api_key() -> str | None:
    return settings.llm_api_key()


def llm_model() -> str:
    return settings.llm_model()


def _build_llm_payload(messages: list[dict], *, stream: bool = False, json_mode: bool = False) -> bytes:
    body: dict = {
        "model": llm_model(),
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": MAX_OUTPUT_TOKENS,
    }
    if settings.llm_disable_thinking():
        body["thinking"] = {"type": "disabled"}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if stream:
        body["stream"] = True
    return json.dumps(body).encode("utf-8")


def _request_llm_json(messages: list[dict], *, timeout: int = 180, json_mode: bool = False) -> str:
    api_key = llm_api_key()
    if not api_key:
        raise LLMNotConfiguredError(
            "未配置 LLM API Key：请设置环境变量 LLM_API_KEY / DEEPSEEK_API_KEY，"
            '或在 backend/config.json 写入 {"deepseek_api_key": "sk-..."}'
        )
    payload = _build_llm_payload(messages, stream=False, json_mode=json_mode)
    url = settings.llm_chat_completions_url()
    last_exc: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(1.0 * (2 ** attempt))
                last_exc = exc
                continue
            raise RuntimeError(f"LLM 接口报错 HTTP {exc.code}：{body}") from exc
        except urllib.error.URLError as exc:
            if attempt < 2:
                time.sleep(1.0 * (2 ** attempt))
                last_exc = exc
                continue
            raise RuntimeError(f"LLM 网络请求失败：{exc.reason}") from exc
    raise RuntimeError(f"LLM 接口调用失败：{last_exc}")


def _loads_lenient(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def _chat_json(messages: list[dict], timeout: int = 180) -> dict:
    content = _request_llm_json(messages, timeout=timeout, json_mode=True)
    return _loads_lenient(content)


def _split_chunks(transcript: str, limit: int) -> list[str]:
    """按 [mm:ss] 段落边界把超长字幕稿切成 ≤limit 字的块；单段超限时硬切兜底。"""
    chunks: list[str] = []
    buf = ""
    for para in transcript.split("\n"):
        while len(para) > limit:  # 单段超长（无换行）时硬切
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.append(para[:limit])
            para = para[limit:]
        if buf and len(buf) + len(para) + 1 > limit:
            chunks.append(buf)
            buf = para
        else:
            buf = f"{buf}\n{para}" if buf else para
    if buf:
        chunks.append(buf)
    return chunks


def _summarize_long(title: str, transcript: str) -> dict:
    chunks = _split_chunks(transcript, MAX_TRANSCRIPT_CHARS)
    # 块数超上限时按比例合并相邻块，控制 map 阶段调用次数
    while len(chunks) > MAX_CHUNKS:
        merged = []
        for i in range(0, len(chunks), 2):
            merged.append("\n".join(chunks[i:i + 2]))
        chunks = merged
    chunk_results = []
    for i, chunk in enumerate(chunks, 1):
        chunk_results.append(
            _chat_json(
                [
                    {"role": "system", "content": CHUNK_SYSTEM},
                    {
                        "role": "user",
                        "content": f"视频标题：{title}\n片段 {i}/{len(chunks)}：\n{chunk}",
                    },
                ]
            )
        )
    return _chat_json(
        [
            {"role": "system", "content": MERGE_SYSTEM},
            {
                "role": "user",
                "content": f"视频标题：{title}\n各片段分析结果：\n"
                + json.dumps(chunk_results, ensure_ascii=False),
            },
        ]
    )


def _normalize_summary(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("LLM 返回结构异常")

    def str_list(value, limit: int) -> list[str]:
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        out = [str(x).strip() for x in value if str(x).strip()]
        return out[:limit]

    chapters = []
    raw_chapters = data.get("chapters")
    if isinstance(raw_chapters, list):
        for ch in raw_chapters[:12]:
            if isinstance(ch, dict):
                chapters.append(
                    {
                        "start": str(ch.get("start") or "").strip(),
                        "title": str(ch.get("title") or "").strip(),
                        "summary": str(ch.get("summary") or "").strip(),
                    }
                )
    terms = []
    raw_terms = data.get("terms")
    if isinstance(raw_terms, list):
        for t in raw_terms[:8]:
            if isinstance(t, dict):
                terms.append(
                    {
                        "term": str(t.get("term") or "").strip(),
                        "definition": str(t.get("definition") or "").strip(),
                    }
                )
    return {
        "summary": str_list(data.get("summary"), 3),
        "highlights": str_list(data.get("highlights"), 8),
        "tags": str_list(data.get("tags"), 6),
        "chapters": chapters,
        "terms": terms,
    }


def summarize_video(title: str, transcript: str) -> dict:
    """对字幕稿做结构化总结：短文本单次调用，超长分块 map-reduce。"""
    if len(transcript) <= MAX_TRANSCRIPT_CHARS:
        data = _chat_json(
            [
                {"role": "system", "content": SUMMARIZE_SYSTEM},
                {"role": "user", "content": f"视频标题：{title}\n字幕稿：\n{transcript}"},
            ]
        )
    else:
        data = _summarize_long(title, transcript)
    return _normalize_summary(data)


# ---------------------------------------------------------------------------
# 字幕导出（第一批 A）：把去重后的字幕行生成标准 SRT，供前端在线阅读 + Blob 下载
# ---------------------------------------------------------------------------

def _seconds_to_srt_ts(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(cues: list[tuple[float, str]]) -> str:
    """由 (起始秒, 文本) 字幕行生成标准 SRT 文本；结束时间取下一句起点（末句 +2s）。"""
    out: list[str] = []
    n = len(cues)
    for i, (start, text) in enumerate(cues):
        end = cues[i + 1][0] if i + 1 < n else start + 2.0
        if end <= start:
            end = start + 1.0
        out.append(str(i + 1))
        out.append(f"{_seconds_to_srt_ts(start)} --> {_seconds_to_srt_ts(end)}")
        out.append(text)
        out.append("")
    return "\n".join(out).strip() + "\n"


def _seconds_to_vtt_ts(seconds: float) -> str:
    return _seconds_to_srt_ts(seconds).replace(",", ".")


def build_vtt(cues: list[tuple[float, str]]) -> str:
    """由 (起始秒, 文本) 字幕行生成标准 WebVTT 文本。"""
    out: list[str] = ["WEBVTT", ""]
    n = len(cues)
    for i, (start, text) in enumerate(cues):
        end = cues[i + 1][0] if i + 1 < n else start + 2.0
        if end <= start:
            end = start + 1.0
        out.append(f"{_seconds_to_vtt_ts(start)} --> {_seconds_to_vtt_ts(end)}")
        out.append(text)
        out.append("")
    return "\n".join(out).strip() + "\n"


def build_txt(cues: list[tuple[float, str]]) -> str:
    """由 (起始秒, 文本) 字幕行生成带时间戳的纯文本讲稿。"""
    lines = [f"[{format_timestamp(start)}] {text}" for start, text in cues if text.strip()]
    return ("\n".join(lines) + "\n") if lines else ""


def summary_json_to_markdown(title: str, data: dict) -> str:
    """把结构化总结 JSON 转为与前端一致的 Markdown 文本。"""
    parts: list[str] = [f"# {title or '视频总结'}"]
    summary_paras = data.get("summary") or []
    if summary_paras:
        parts.append("## 摘要\n" + "\n\n".join(str(p) for p in summary_paras))
    highlights = data.get("highlights") or []
    if highlights:
        parts.append("## 亮点\n" + "\n".join(f"- {h}" for h in highlights))
    tags = data.get("tags") or []
    if tags:
        parts.append(" ".join(f"#{t}" for t in tags))
    chapters = data.get("chapters") or []
    if chapters:
        lines = [
            f"- [{c.get('start', '')}] {c.get('title', '')}：{c.get('summary', '')}"
            for c in chapters
        ]
        parts.append("## 章节时间线\n" + "\n".join(lines))
    terms = data.get("terms") or []
    if terms:
        lines = [f"- {t.get('term', '')}：{t.get('definition', '')}" for t in terms]
        parts.append("## 术语解释\n" + "\n".join(lines))
    return "\n\n".join(parts)


SUMMARIZE_MD_SYSTEM = (
    "你是视频内容分析助手。根据视频标题和带 [mm:ss] 时间戳的字幕稿直接输出结构化 Markdown 总结"
    "（不要使用 ```markdown 代码块围栏包裹整篇输出，不要多余寒暄）。\n"
    "请严格使用以下章节结构（全部简体中文，忠实原意，不编造）：\n"
    "# 视频标题\n\n"
    "## 摘要\n1~2 段高度概括视频核心主题与结论。\n\n"
    "## 亮点\n- 核心要点（3~6 条）\n\n"
    "#标签1 #标签2 #标签3\n\n"
    "## 章节时间线\n- [mm:ss] 章节标题：百字内章节摘要（3~10 个，时间戳取自字幕稿且相邻不重复）\n\n"
    "## 术语解释\n- 术语：一句话解释（3~8 个重要概念/专有名词，确实没有则略去此节）"
)

MERGE_MD_SYSTEM = (
    "你是视频内容分析助手。用户给你同一长视频按时间顺序切分的若干片段分析结果（JSON 数组），"
    "请直接汇总输出完整的结构化 Markdown 总结（不要使用 ```markdown 代码块围栏包裹，不要多余解释）。\n"
    "严格使用以下结构（全部简体中文，忠实原意）：\n"
    "# 视频标题\n\n"
    "## 摘要\n1~2 段全局总括。\n\n"
    "## 亮点\n- 核心要点（3~6 条）\n\n"
    "#标签1 #标签2 #标签3\n\n"
    "## 章节时间线\n- [mm:ss] 章节标题：百字内章节摘要（沿用并适度合并片段 chapters，总数 4~12，保持原时间戳）\n\n"
    "## 术语解释\n- 术语：一句话解释（去重后最多 8 个）"
)


def _stream_chat_text(messages: list[dict], timeout: int = 180) -> Iterator[str]:
    """流式调用 OpenAI 兼容 Chat Completions，逐块产出增量文本。"""
    api_key = llm_api_key()
    if not api_key:
        raise LLMNotConfiguredError(
            "未配置 LLM API Key：请设置环境变量 LLM_API_KEY / DEEPSEEK_API_KEY，"
            '或在 backend/config.json 写入 {"deepseek_api_key": "sk-..."}'
        )
    payload = _build_llm_payload(messages, stream=True, json_mode=False)
    req = urllib.request.Request(
        settings.llm_chat_completions_url(),
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Accept": "text/event-stream",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if body == "[DONE]":
                    break
                try:
                    chunk = json.loads(body)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if content:
                    yield content
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"LLM 接口报错 HTTP {exc.code}：{body}") from exc


def stream_summarize_video(title: str, transcript: str) -> Iterator[tuple[str, str]]:
    """流式总结字幕稿，产出 ('status', msg) 与 ('delta', chunk) 事件。"""
    if len(transcript) <= MAX_TRANSCRIPT_CHARS:
        yield ("status", "AI 正在阅读字幕并实时生成总结…")
        for delta in _stream_chat_text(
            [
                {"role": "system", "content": SUMMARIZE_MD_SYSTEM},
                {"role": "user", "content": f"视频标题：{title}\n字幕稿：\n{transcript}"},
            ]
        ):
            yield ("delta", delta)
        return

    chunks = _split_chunks(transcript, MAX_TRANSCRIPT_CHARS)
    while len(chunks) > MAX_CHUNKS:
        merged = []
        for i in range(0, len(chunks), 2):
            merged.append("\n".join(chunks[i:i + 2]))
        chunks = merged
    chunk_results = []
    for i, chunk in enumerate(chunks, 1):
        yield ("status", f"正在分段分析长视频（{i}/{len(chunks)}）…")
        chunk_results.append(
            _chat_json(
                [
                    {"role": "system", "content": CHUNK_SYSTEM},
                    {
                        "role": "user",
                        "content": f"视频标题：{title}\n片段 {i}/{len(chunks)}：\n{chunk}",
                    },
                ]
            )
        )
    yield ("status", "正在汇总生成最终总结…")
    for delta in _stream_chat_text(
        [
            {"role": "system", "content": MERGE_MD_SYSTEM},
            {
                "role": "user",
                "content": f"视频标题：{title}\n各片段分析结果：\n"
                + json.dumps(chunk_results, ensure_ascii=False),
            },
        ]
    ):
        yield ("delta", delta)


# ---------------------------------------------------------------------------
# 思维导图（第一批 C）：独立 LLM 调用输出 Markdown 层级大纲，前端用 markmap 渲染
# 与已验收的 summarize_video 完全解耦，不共用提示词、不影响总结链路
# ---------------------------------------------------------------------------

MINDMAP_SYSTEM = (
    "你是视频内容分析助手。根据视频标题和带 [mm:ss] 时间戳的字幕稿，"
    "提炼一份层级清晰的思维导图，直接用 Markdown 输出（不要 JSON、不要 ``` 代码块围栏、不要多余解释）。\n"
    "格式要求：\n"
    "1. 第一行为 '# 中心主题'（用视频标题或最核心的主题，作为脑图根节点）；\n"
    "2. 下面用 2~5 个 '## 一级分支' 概括视频主要板块；\n"
    "3. 每个一级分支下用 '-'、缩进两空格的 '  -'、再缩进的 '    -' 逐层展开 2~4 级要点；\n"
    "4. 叶子节点尽量精炼（≤15 字），忠实原意、全部简体中文、不编造；\n"
    "5. 整体节点数控制在 60 个以内，让人一眼看清视频的知识结构。"
)


def _chat_text(messages: list[dict], timeout: int = 180) -> str:
    """与 _chat_json 同源的对话调用，但返回原始文本（思维导图/对话用）。"""
    return _request_llm_json(messages, timeout=timeout, json_mode=False).strip()


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _condense_transcript(transcript: str, limit: int) -> str:
    """超长字幕稿按段落均匀抽样压缩到 limit 字以内，保留全片首中尾覆盖（思维导图只需概览）。"""
    if len(transcript) <= limit:
        return transcript
    paras = [p for p in transcript.split("\n") if p.strip()]
    total = sum(len(p) for p in paras) or 1
    k = max(1, round(total / limit))
    kept = [p for i, p in enumerate(paras) if i % k == 0]
    result = "\n".join(kept)
    while len(result) > limit and k < len(paras):
        k += 1
        kept = [p for i, p in enumerate(paras) if i % k == 0]
        result = "\n".join(kept)
    return result[:limit]


def build_mindmap_markdown(title: str, transcript: str) -> str:
    """生成思维导图的 Markdown 大纲（根 #、一级 ##、叶子嵌套 -）。"""
    condensed = _condense_transcript(transcript, MAX_TRANSCRIPT_CHARS)
    text = _chat_text(
        [
            {"role": "system", "content": MINDMAP_SYSTEM},
            {"role": "user", "content": f"视频标题：{title}\n字幕稿：\n{condensed}"},
        ]
    )
    return _strip_fence(text)


# ---------------------------------------------------------------------------
# AI 对话追问（第二批 D）：以字幕稿 + 已有总结为上下文的多轮问答（Pro 权益）
# ---------------------------------------------------------------------------

# 对话上下文字幕稿上限：64K token 内还要留 history 与回复余量，取 2 万字
CHAT_CONTEXT_CHARS = 20000

CHAT_SYSTEM = (
    "你是视频内容问答助手。下面给出视频标题、字幕稿（带 [mm:ss] 时间戳，长视频可能经过均匀抽样压缩）"
    "以及（若已有）该视频的结构化总结。请严格基于这些材料回答用户追问，忠实原意、不编造材料中没有的内容；"
    "材料不足以回答时明确说明。全部用简体中文，回答简洁有条理，可用 Markdown 列表。"
)


def build_chat_messages(
    title: str,
    transcript: str,
    summary: dict | None,
    history: list[dict],
) -> list[dict]:
    """组装对话消息：system 携带材料（标题+压缩字幕稿+可选总结），后接截断的多轮 history。"""
    condensed = _condense_transcript(transcript, CHAT_CONTEXT_CHARS)
    material = f"视频标题：{title}\n字幕稿：\n{condensed}"
    if summary:
        material += "\n结构化总结（JSON）：\n" + json.dumps(summary, ensure_ascii=False)
    messages: list[dict] = [{"role": "system", "content": CHAT_SYSTEM + "\n\n" + material}]
    for m in history[-12:]:
        role = m.get("role")
        content = str(m.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    return messages


def chat_with_context(
    title: str,
    transcript: str,
    summary: dict | None,
    history: list[dict],
) -> str:
    """多轮追问：基于字幕稿+总结上下文，返回助手回复文本。"""
    return _chat_text(build_chat_messages(title, transcript, summary, history))


def stream_chat_with_context(
    title: str,
    transcript: str,
    summary: dict | None,
    history: list[dict],
) -> Iterator[str]:
    """流式多轮追问：基于字幕稿+总结上下文，逐块产出回复文本。"""
    return _stream_chat_text(build_chat_messages(title, transcript, summary, history))
