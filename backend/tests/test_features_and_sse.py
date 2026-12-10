import json
import socket
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app import db, main, security, settings, state, summarizer
from scripts import healthcheck


def _mock_public_dns(monkeypatch, ip: str = "93.184.216.34"):
    def fake_getaddrinfo(host, port, type=0, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 443))]

    monkeypatch.setattr(security.socket, "getaddrinfo", fake_getaddrinfo)


def _register_and_login(client: TestClient, email: str = "sse@example.com") -> tuple[str, dict]:
    res = client.post("/api/register", json={"email": email, "password": "password123"})
    assert res.status_code == 200
    data = res.json()
    return data["token"], data["user"]


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for frame in text.strip().split("\n\n"):
        if not frame.strip():
            continue
        ev = "message"
        data_lines = []
        for line in frame.splitlines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((ev, json.loads("\n".join(data_lines))))
    return events


# ---------------------------------------------------------------------------
# 1. 字幕三格式与 JSON->Markdown 转换单元测试
# ---------------------------------------------------------------------------

def test_subtitle_three_formats_and_markdown_conversion():
    cues = [(0.0, "第一行字幕"), (5.5, "第二行字幕")]
    srt = summarizer.build_srt(cues)
    vtt = summarizer.build_vtt(cues)
    txt = summarizer.build_txt(cues)

    assert "1\n00:00:00,000 --> 00:00:05,500\n第一行字幕" in srt
    assert vtt.startswith("WEBVTT\n\n")
    assert "00:00:00.000 --> 00:00:05.500\n第一行字幕" in vtt
    assert txt == "[00:00] 第一行字幕\n[00:05] 第二行字幕\n"

    md = summarizer.summary_json_to_markdown(
        "测试视频",
        {
            "summary": ["总括内容"],
            "highlights": ["要点1"],
            "tags": ["Python", "FastAPI"],
            "chapters": [{"start": "00:00", "title": "开场", "summary": "简介"}],
            "terms": [{"term": "SSE", "definition": "服务器推送事件"}],
        },
    )
    assert "# 测试视频" in md
    assert "## 摘要\n总括内容" in md
    assert "#Python #FastAPI" in md
    assert "## 章节时间线\n- [00:00] 开场：简介" in md
    assert "## 术语解释\n- SSE：服务器推送事件" in md


# ---------------------------------------------------------------------------
# 2. POST /api/subtitle 返回 SRT / VTT / TXT 三格式
# ---------------------------------------------------------------------------

def test_subtitle_endpoint_returns_srt_vtt_txt(monkeypatch):
    _mock_public_dns(monkeypatch)
    monkeypatch.setattr(
        summarizer,
        "fetch_subtitles",
        lambda url, workdir: ([(0.0, "你好"), (3.0, "世界")], "zh"),
    )

    client = TestClient(main.app)
    res = client.post("/api/subtitle", json={"url": "https://example.com/sub"})
    assert res.status_code == 200
    tid = res.json()["task_id"]

    data = None
    for _ in range(30):
        st = client.get(f"/api/tasks/{tid}").json()
        if st["status"] == "done":
            data = st["subtitle"]
            break
        time.sleep(0.05)

    assert data is not None
    assert data["lang"] == "zh"
    assert data["lines"] == 2
    assert "00:00:00,000 --> 00:00:03,000" in data["content"]
    assert data["vtt"].startswith("WEBVTT\n")
    assert data["txt"] == "[00:00] 你好\n[00:03] 世界\n"


# ---------------------------------------------------------------------------
# 3. POST /api/summarize/stream 全分支测试
# ---------------------------------------------------------------------------

def test_summarize_stream_auth_ssrf_douyin_and_full_flow(monkeypatch):
    _mock_public_dns(monkeypatch)
    client = TestClient(main.app)

    # 未登录 401
    r_unauth = client.post("/api/summarize/stream", json={"url": "https://example.com/v1"})
    assert r_unauth.status_code == 401

    token, user = _register_and_login(client, "stream@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    # SSRF 400
    r_ssrf = client.post(
        "/api/summarize/stream",
        json={"url": "http://127.0.0.1:8888/admin"},
        headers=headers,
    )
    assert r_ssrf.status_code == 400

    # 抖音 422
    r_dy = client.post(
        "/api/summarize/stream",
        json={"url": "https://www.douyin.com/video/123456"},
        headers=headers,
    )
    assert r_dy.status_code == 422

    # 正常流式推送
    monkeypatch.setattr(
        summarizer,
        "fetch_subtitles",
        lambda url, workdir: ([(0.0, "第一段"), (10.0, "第二段")], "zh"),
    )
    monkeypatch.setattr(
        summarizer,
        "_stream_chat_text",
        lambda messages, timeout=180: iter(["# 视频总结\n\n", "## 摘要\n", "核心内容"]),
    )

    with client.stream(
        "POST",
        "/api/summarize/stream",
        json={"url": "https://example.com/v1?utm_source=abc", "title": "测试标题"},
        headers=headers,
    ) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert resp.headers.get("x-accel-buffering") == "no"
        raw_body = "".join(resp.iter_text())

    events = _parse_sse(raw_body)
    names = [name for name, _ in events]
    assert "status" in names
    assert "meta" in names
    assert names.count("delta") >= 3
    assert names[-1] == "done"

    done_payload = events[-1][1]
    assert done_payload["cached"] is False
    assert done_payload["lang"] == "zh"
    assert done_payload["markdown"] == "# 视频总结\n\n## 摘要\n核心内容"
    assert done_payload["remaining"] == settings.FREE_SUMMARY_PER_DAY - 1

    # 同视频换不同追踪参数再请求 → 命中规范化缓存（remaining 再扣 1，cached=True）
    with client.stream(
        "POST",
        "/api/summarize/stream",
        json={"url": "https://example.com/v1?spm_id_from=999", "title": "测试标题"},
        headers=headers,
    ) as resp2:
        assert resp2.status_code == 200
        events2 = _parse_sse("".join(resp2.iter_text()))
    assert events2[-1][0] == "done"
    assert events2[-1][1]["cached"] is True
    assert events2[-1][1]["remaining"] == settings.FREE_SUMMARY_PER_DAY - 2

    # 异常退还额度：此时剩余 1 次，触发异常后仍应剩余 1 次
    state.SUMMARY_MD_CACHE.clear()
    monkeypatch.setattr(
        summarizer,
        "_stream_chat_text",
        lambda messages, timeout=180: (_ for _ in ()).throw(RuntimeError("upstream error")),
    )
    with client.stream(
        "POST",
        "/api/summarize/stream",
        json={"url": "https://example.com/v_fail", "title": "失败测试"},
        headers=headers,
    ) as resp_err:
        assert resp_err.status_code == 200
        err_events = _parse_sse("".join(resp_err.iter_text()))
    assert err_events[-1][0] == "error"
    assert "upstream error" in err_events[-1][1]["message"]

    me_after = client.get("/api/me", headers=headers).json()
    assert me_after["summary_remaining"] == 1

    # 用完最后 1 次后返回 429
    monkeypatch.setattr(
        summarizer,
        "_stream_chat_text",
        lambda messages, timeout=180: iter(["# OK"]),
    )
    with client.stream(
        "POST",
        "/api/summarize/stream",
        json={"url": "https://example.com/v3", "title": "第3次"},
        headers=headers,
    ) as resp3:
        assert resp3.status_code == 200
        events3 = _parse_sse("".join(resp3.iter_text()))
        assert events3[-1][0] == "done"

    r_429 = client.post(
        "/api/summarize/stream",
        json={"url": "https://example.com/v4", "title": "第4次"},
        headers=headers,
    )
    assert r_429.status_code == 429


# ---------------------------------------------------------------------------
# 4. 运维自检脚本逻辑测试
# ---------------------------------------------------------------------------

def test_healthcheck_analyze_cookies_and_db(tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    now = 1_800_000_000
    cookie_file.write_text(
        "\n".join(
            [
                "# Netscape HTTP Cookie File",
                f".bilibili.com\tTRUE\t/\tTRUE\t{now - 100}\tSESSDATA\tsecret1",
                f".bilibili.com\tTRUE\t/\tFALSE\t{now + 3600}\tbili_jct\tsecret2",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    info = healthcheck.analyze_cookies(cookie_file, now=now)
    assert info["exists"] is True
    assert info["total"] == 2
    assert info["expired"] == 1
    assert info["expired_important"] == ["SESSDATA"]
    assert info["missing_important"] == ["DedeUserID"]

    # 数据库脱敏统计
    u = db.create_user("alice@example.com", "hash")
    db.extend_vip(u["id"], -5)  # 已过期 VIP
    db_report = healthcheck.check_database(db.DB_FILE, now=time.time())
    assert db_report["exists"] is True
    assert db_report["users"] == 1
    assert len(db_report["expired_vips"]) == 1
    assert db_report["expired_vips"][0]["email"] == "al***@example.com"
