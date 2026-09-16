"""字幕链路自测脚本：python probe_subtitles.py <视频URL>"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.summarizer import (  # noqa: E402
    NoSubtitleError,
    build_transcript,
    fetch_subtitles,
    format_timestamp,
)


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    url = sys.argv[1]
    with tempfile.TemporaryDirectory(prefix="subprobe_") as tmp:
        try:
            cues, lang = fetch_subtitles(url, Path(tmp))
        except NoSubtitleError as exc:
            print(f"[无字幕] {exc}")
            return
        except Exception as exc:
            print(f"[失败] {type(exc).__name__}: {exc}")
            sys.exit(2)

    print(f"语言: {lang}")
    print(f"字幕行数: {len(cues)}")
    print(f"时间跨度: {format_timestamp(cues[0][0])} ~ {format_timestamp(cues[-1][0])}")
    total_chars = sum(len(t) for _, t in cues)
    print(f"总字数: {total_chars}")
    print("--- 前 5 行 ---")
    for start, text in cues[:5]:
        print(f"[{format_timestamp(start)}] {text}")
    print("--- 末 3 行 ---")
    for start, text in cues[-3:]:
        print(f"[{format_timestamp(start)}] {text}")
    transcript = build_transcript(cues)
    print(f"--- transcript 预览（共 {len(transcript)} 字）---")
    print(transcript[:600])


if __name__ == "__main__":
    main()
