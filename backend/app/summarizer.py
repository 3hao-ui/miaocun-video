"""AI 视频总结：字幕获取与解析（一期精简版，链路第①②步）。

设计约束（见 docs/方案设计.md）：
- yt-dlp 只做库调用，字幕优先中文人工字幕 → B站 AI 字幕(ai-zh) → 自动字幕 → 任意语言；
- 无字幕视频抛 NoSubtitleError，由 API 层转成中文提示（一期不做 ASR 兜底）。
"""

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

import yt_dlp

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
    from app import main as core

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
    # 文件名形如 <id>.<lang>.vtt；多语言时取第一个（yt-dlp 已按优先级写入）
    target = files[0]
    parts = target.stem.split(".")
    lang = parts[-1] if len(parts) > 1 else "unknown"

    cues = parse_subtitle_file(target)
    if not cues:
        raise NoSubtitleError("字幕内容为空或格式无法解析，暂不支持 AI 总结")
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
# LLM 链路（DeepSeek）：密钥只存本机 env / backend/config.json，不入库
# ---------------------------------------------------------------------------

DEEPSEEK_API_URL = "https://api.deepseek.com/chat/completions"
# 2026-09 实测：deepseek-chat 已改名为 deepseek-flash；v4-pro 关闭 thinking 输出最稳
DEFAULT_MODEL = "deepseek-v4-pro"
MAX_OUTPUT_TOKENS = 4096
CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"
# DeepSeek 上下文 64K token，中文字符约 1~1.5 token/字，留足余量取 40000 字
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
    """未配置 DeepSeek API Key。"""


def _read_config() -> dict:
    if CONFIG_FILE.is_file():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def llm_api_key() -> str | None:
    key = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    if key:
        return key
    key = str(_read_config().get("deepseek_api_key") or "").strip()
    return key or None


def llm_model() -> str:
    return (
        (os.environ.get("DEEPSEEK_MODEL") or "").strip()
        or str(_read_config().get("deepseek_model") or "").strip()
        or DEFAULT_MODEL
    )


def _loads_lenient(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def _chat_json(messages: list[dict], timeout: int = 180) -> dict:
    api_key = llm_api_key()
    if not api_key:
        raise LLMNotConfiguredError(
            "未配置 DeepSeek API Key：请设置环境变量 DEEPSEEK_API_KEY，"
            '或在 backend/config.json 写入 {"deepseek_api_key": "sk-..."}'
        )
    payload = json.dumps(
        {
            "model": llm_model(),
            "messages": messages,
            "temperature": 0.3,
            "max_tokens": MAX_OUTPUT_TOKENS,
            # v4-pro 默认开启思维链，总结场景关闭以省时省 token、避免 JSON 被推理截断
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        DEEPSEEK_API_URL,
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"DeepSeek 接口报错 HTTP {exc.code}：{body}") from exc
    return _loads_lenient(data["choices"][0]["message"]["content"])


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
