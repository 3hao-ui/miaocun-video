import json
import socket
import time

from fastapi.testclient import TestClient

from app import db, main, security, settings, state, summarizer
from app.services import media


def _wait_task(client: TestClient, task_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = client.get(f"/api/tasks/{task_id}")
        assert res.status_code == 200
        data = res.json()
        if data["status"] in ("done", "error"):
            return data
        time.sleep(0.02)
    raise AssertionError(f"Task {task_id} did not finish within {timeout}s")


def _mock_public_dns(monkeypatch, ip: str = "93.184.216.34"):
    def fake_getaddrinfo(host, port, type=0, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 443))]

    monkeypatch.setattr(security.socket, "getaddrinfo", fake_getaddrinfo)


def _register_and_login(client: TestClient, email: str) -> tuple[str, dict]:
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
# 1. 统一 SUBTITLE_CACHE：字幕提取 / 总结 / 导图共享同一份字幕，避免重复 yt-dlp 请求
# ---------------------------------------------------------------------------

def test_unified_subtitle_cache_shared_across_features(monkeypatch):
    _mock_public_dns(monkeypatch)
    fetch_calls = []

    def fake_fetch(url, workdir):
        fetch_calls.append(url)
        return ([(0.0, "第一句"), (5.0, "第二句")], "zh")

    monkeypatch.setattr(summarizer, "fetch_subtitles", fake_fetch)
    monkeypatch.setattr(
        summarizer,
        "_stream_chat_text",
        lambda messages, timeout=180: iter(["# 标题\n\n## 摘要\n测试"]),
    )
    monkeypatch.setattr(
        summarizer,
        "build_mindmap_markdown",
        lambda title, transcript: "# 标题\n## 分支\n- 要点",
    )

    client = TestClient(main.app)
    token, _ = _register_and_login(client, "cache@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    # 1) 提取字幕并等待完成
    r_sub = client.post("/api/subtitle", json={"url": "https://example.com/shared?utm_source=x"})
    assert r_sub.status_code == 200
    assert _wait_task(client, r_sub.json()["task_id"])["status"] == "done"

    # 2) 流式总结（换一个追踪参数）
    with client.stream(
        "POST",
        "/api/summarize/stream",
        json={"url": "https://example.com/shared?spm_id_from=333", "title": "共享缓存"},
        headers=headers,
    ) as resp:
        assert resp.status_code == 200
        "".join(resp.iter_text())

    # 3) 生成思维导图并等待完成
    r_map = client.post(
        "/api/mindmap",
        json={"url": "https://example.com/shared", "title": "共享缓存"},
        headers=headers,
    )
    assert r_map.status_code == 200
    assert _wait_task(client, r_map.json()["task_id"])["status"] == "done"

    # 只触发了一次真实 fetch_subtitles
    assert len(fetch_calls) == 1

    health = client.get("/api/health").json()
    assert health["ok"] is True
    assert health["subtitle_cache_size"] == 1
    assert health["cache_stats"]["subtitle_hits"] >= 2
    assert health["cache_stats"]["subtitle_misses"] == 1


# ---------------------------------------------------------------------------
# 2. 分享口令提取与有界缓存淘汰
# ---------------------------------------------------------------------------

def test_extract_first_url_from_share_text_and_bounded_cache():
    raw_bili = "【超清教程】学会 FastAPI！https://b23.tv/abc123，点击查看"
    assert media.extract_first_url(raw_bili) == "https://b23.tv/abc123"

    raw_dy = "7.92 复制打开抖音，看看【作品】https://v.douyin.com/iRNBxyz/ 晚安。"
    assert media.extract_first_url(raw_dy) == "https://v.douyin.com/iRNBxyz/"

    cache: dict = {}
    for i in range(5):
        state.cache_set(cache, f"k{i}", i, max_entries=3)
    assert list(cache.keys()) == ["k2", "k3", "k4"]


# ---------------------------------------------------------------------------
# 3. 多 LLM Provider 配置与思考参数控制
# ---------------------------------------------------------------------------

def test_multi_llm_provider_settings(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-openai-test")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o")

    assert settings.llm_chat_completions_url() == "https://api.openai.com/v1/chat/completions"
    assert settings.llm_api_key() == "sk-openai-test"
    assert settings.llm_model() == "gpt-4o"
    assert settings.llm_disable_thinking() is False

    monkeypatch.setenv("LLM_MODEL", "deepseek-v4-pro")
    assert settings.llm_disable_thinking() is True


# ---------------------------------------------------------------------------
# 4. 流式 AI 对话 (/api/chat/stream) 与历史记录持久化 (/api/history)
# ---------------------------------------------------------------------------

def test_chat_stream_and_history_persistence(monkeypatch):
    _mock_public_dns(monkeypatch)
    monkeypatch.setattr(
        summarizer,
        "fetch_subtitles",
        lambda url, workdir: ([(0.0, "机器学习需要防止过拟合")], "zh"),
    )
    monkeypatch.setattr(
        summarizer,
        "_stream_chat_text",
        lambda messages, timeout=180: iter(["可以通过", "**正则化**", "和早停解决。"]),
    )

    client = TestClient(main.app)
    token1, user1 = _register_and_login(client, "vip_hist@example.com")
    token2, _ = _register_and_login(client, "other@example.com")
    h1 = {"Authorization": f"Bearer {token1}"}
    h2 = {"Authorization": f"Bearer {token2}"}

    # 未登录 401
    assert client.post(
        "/api/chat/stream",
        json={"url": "https://example.com/ml", "messages": [{"role": "user", "content": "怎么防过拟合？"}]},
    ).status_code == 401

    # 非 VIP 403
    assert client.post(
        "/api/chat/stream",
        json={"url": "https://example.com/ml", "messages": [{"role": "user", "content": "怎么防过拟合？"}]},
        headers=h1,
    ).status_code == 403

    # 先通过流式总结产生一条历史记录
    with client.stream(
        "POST",
        "/api/summarize/stream",
        json={
            "url": "https://example.com/ml?utm_source=test",
            "title": "机器学习基础",
            "platform": "BiliBili",
            "duration": "12:34",
        },
        headers=h1,
    ) as sum_resp:
        assert sum_resp.status_code == 200
        assert sum_resp.headers.get("x-request-id")
        "".join(sum_resp.iter_text())

    # 同一视频再次总结应 upsert 而非重复生成两行
    with client.stream(
        "POST",
        "/api/summarize/stream",
        json={"url": "https://example.com/ml", "title": "机器学习基础（更新）"},
        headers=h1,
    ) as sum_resp2:
        assert sum_resp2.status_code == 200
        "".join(sum_resp2.iter_text())

    hist = client.get("/api/history", headers=h1).json()["items"]
    assert len(hist) == 1
    assert hist[0]["title"] == "机器学习基础（更新）"
    assert hist[0]["platform"] == "BiliBili"
    assert hist[0]["summary_md"]

    # 其他用户无权删除 user1 的历史记录
    assert client.delete(f"/api/history/{hist[0]['id']}", headers=h2).status_code == 404
    assert client.delete(f"/api/history/{hist[0]['id']}", headers=h1).status_code == 200
    assert client.get("/api/history", headers=h1).json()["items"] == []

    # 升级 user1 为 VIP 后流式对话可用
    db.extend_vip(user1["id"], 30)
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={
            "url": "https://example.com/ml",
            "title": "机器学习基础",
            "messages": [{"role": "user", "content": "怎么防过拟合？"}],
        },
        headers=h1,
    ) as chat_resp:
        assert chat_resp.status_code == 200
        assert chat_resp.headers["content-type"].startswith("text/event-stream")
        assert chat_resp.headers.get("x-accel-buffering") == "no"
        events = _parse_sse("".join(chat_resp.iter_text()))

    assert [e[0] for e in events] == ["delta", "delta", "delta", "done"]
    assert events[-1][1]["reply"] == "可以通过**正则化**和早停解决。"
