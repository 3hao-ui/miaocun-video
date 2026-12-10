import json
import socket
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import auth, db, main, payments, security, settings, summarizer


def _mock_public_dns(monkeypatch, ip: str = "93.184.216.34"):
    def fake_getaddrinfo(host, port, type=0, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 443))]

    monkeypatch.setattr(security.socket, "getaddrinfo", fake_getaddrinfo)


def _register_and_login(client: TestClient, email: str = "user@example.com") -> tuple[str, dict]:
    res = client.post("/api/register", json={"email": email, "password": "password123"})
    assert res.status_code == 200
    data = res.json()
    return data["token"], data["user"]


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


# ---------------------------------------------------------------------------
# 1. /api/cookies/* 守卫
# ---------------------------------------------------------------------------

def test_cookies_guard_blocks_forwarded_and_allows_local_or_token(monkeypatch):
    client = TestClient(main.app)

    # TestClient 默认 client.host 为 "testclient"（非本机）→ 403
    assert client.get("/api/cookies/status").status_code == 403

    # 伪造代理头均应被拒（即使 socket 本身在 LOCAL_HOSTS）
    monkeypatch.setattr(
        main,
        "_require_local",
        main._require_local,
    )
    for headers in (
        {"X-Forwarded-For": "1.2.3.4"},
        {"X-Forwarded-For": "127.0.0.1, 1.2.3.4"},
        {"X-Real-IP": "8.8.8.8"},
        {"Forwarded": "for=1.2.3.4"},
    ):
        res = client.get("/api/cookies/status", headers=headers)
        assert res.status_code == 403

    # 直连本机（TestClient client=('127.0.0.1', 50000)）→ 200
    local_client = TestClient(main.app, client=("127.0.0.1", 50000))
    assert local_client.get("/api/cookies/status").status_code == 200
    assert local_client.get("/api/cookies/status", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403
    assert local_client.get("/api/cookies/status", headers={"X-Forwarded-For": "127.0.0.1, 1.2.3.4"}).status_code == 403
    assert local_client.get("/api/cookies/status", headers={"X-Real-IP": "1.2.3.4"}).status_code == 403
    assert local_client.get("/api/cookies/status", headers={"Forwarded": "for=127.0.0.1"}).status_code == 403

    # 配置 admin_token 后，正确 X-Admin-Token 放行，错误 403
    cfg = json.loads(settings.CONFIG_FILE.read_text(encoding="utf-8"))
    cfg["admin_token"] = "secret-ops-token"
    settings.CONFIG_FILE.write_text(json.dumps(cfg), encoding="utf-8")

    assert client.get("/api/cookies/status", headers={"X-Admin-Token": "wrong"}).status_code == 403
    assert client.get("/api/cookies/status", headers={"X-Admin-Token": "secret-ops-token"}).status_code == 200


# ---------------------------------------------------------------------------
# 2. /api/mindmap 鉴权、配额、退还与 VIP 无限
# ---------------------------------------------------------------------------

def test_mindmap_auth_quota_refund_and_vip(monkeypatch):
    _mock_public_dns(monkeypatch)
    monkeypatch.setattr(
        summarizer,
        "fetch_subtitles",
        lambda url, workdir: ([(0.0, "第一句"), (5.0, "第二句")], "zh"),
    )
    monkeypatch.setattr(
        summarizer,
        "build_mindmap_markdown",
        lambda title, transcript: "# 标题\n## 分支\n- 要点",
    )

    client = TestClient(main.app)

    # 未登录 401
    res = client.post("/api/mindmap", json={"url": "https://example.com/v1"})
    assert res.status_code == 401

    token, user = _register_and_login(client, "mindmap@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    # 免费用户每日 5 次
    free_task_ids = []
    for i in range(settings.FREE_MINDMAP_PER_DAY):
        r = client.post(
            "/api/mindmap",
            json={"url": f"https://example.com/v{i}", "title": "T"},
            headers=headers,
        )
        assert r.status_code == 200
        assert r.json()["remaining"] == settings.FREE_MINDMAP_PER_DAY - 1 - i
        free_task_ids.append(r.json()["task_id"])
    for tid in free_task_ids:
        assert _wait_task(client, tid)["status"] == "done"

    # 第 6 次触发 429
    r6 = client.post(
        "/api/mindmap",
        json={"url": "https://example.com/v99", "title": "T"},
        headers=headers,
    )
    assert r6.status_code == 429

    # 模拟失败退还额度：把第 5 次额度人工退还逻辑验证（直接调 run_mindmap 异常路径）
    monkeypatch.setattr(
        summarizer,
        "fetch_subtitles",
        lambda url, workdir: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    db.decr_usage(user["id"], "mindmap")  # 剩余 1 次
    main.MINDMAP_CACHE.clear()
    r_fail = client.post(
        "/api/mindmap",
        json={"url": "https://example.com/fail-case", "title": "Fail"},
        headers=headers,
    )
    assert r_fail.status_code == 200
    # 等待后台线程跑完并退还额度
    for _ in range(30):
        st = client.get(f"/api/tasks/{r_fail.json()['task_id']}").json()
        if st["status"] == "error":
            break
        time.sleep(0.05)
    assert st["status"] == "error"
    me_after = client.get("/api/me", headers=headers).json()
    assert me_after["mindmap_remaining"] == 1

    # 升级 VIP 后无限次
    db.extend_vip(user["id"], 30)
    monkeypatch.setattr(
        summarizer,
        "fetch_subtitles",
        lambda url, workdir: ([(0.0, "ok")], "zh"),
    )
    vip_task_ids = []
    for i in range(7):
        rv = client.post(
            "/api/mindmap",
            json={"url": f"https://example.com/vip{i}", "title": "VIP"},
            headers=headers,
        )
        assert rv.status_code == 200
        assert rv.json()["remaining"] is None
        vip_task_ids.append(rv.json()["task_id"])
    for tid in vip_task_ids:
        assert _wait_task(client, tid)["status"] == "done"


# ---------------------------------------------------------------------------
# 3. 原子配额并发安全
# ---------------------------------------------------------------------------

def test_reserve_usage_atomic_under_concurrency():
    user = db.create_user("race@example.com", "hash")
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(
            pool.map(
                lambda _: db.reserve_usage(user["id"], "summary", 3)[0],
                range(10),
            )
        )
    assert sum(1 for ok in results if ok) == 3
    assert db.get_usage(user["id"], "summary") == 3


# ---------------------------------------------------------------------------
# 4. 订单状态机并发幂等
# ---------------------------------------------------------------------------

def test_mark_order_paid_idempotent_under_concurrency():
    user = db.create_user("pay@example.com", "hash")
    db.create_order(user["id"], 990, "cny", "cs_test_concurrent")
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(
            pool.map(
                lambda _: db.mark_order_paid("cs_test_concurrent", "pi_123")["transitioned"],
                range(10),
            )
        )
    assert sum(1 for t in results if t) == 1
    order = db.get_order_by_session("cs_test_concurrent")
    assert order["status"] == "paid"


# ---------------------------------------------------------------------------
# 5. SSRF 防护与缓存 key 规范化
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.com/video.mp4",
        "http://127.0.0.1:8888/",
        "http://localhost:8000/api/me",
        "http://sub.localhost/test",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
        "http://10.0.0.1/admin",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://[::1]:8000/",
    ],
)
def test_ssrf_blocks_internal_and_non_http_urls(bad_url):
    with pytest.raises(ValueError):
        security.validate_public_url(bad_url)


def test_ssrf_blocks_dns_resolving_to_private_ip_and_allows_public(monkeypatch):
    _mock_public_dns(monkeypatch, ip="127.0.0.1")
    with pytest.raises(ValueError):
        security.validate_public_url("https://rebind.example.com/video")

    _mock_public_dns(monkeypatch, ip="93.184.216.34")
    assert security.validate_public_url("https://example.com/video") == "https://example.com/video"


def test_canonical_cache_key_strips_tracking_params():
    u1 = "https://www.bilibili.com/video/BV1xx?spm_id_from=333.999&p=2#reply"
    u2 = "https://www.bilibili.com/video/BV1xx?p=2&utm_source=share&vd_source=abc"
    assert security.canonical_cache_key(u1) == security.canonical_cache_key(u2)


# ---------------------------------------------------------------------------
# 6. Stripe _safe_base_url 防开放重定向
# ---------------------------------------------------------------------------

def test_stripe_safe_base_url_blocks_open_redirect():
    assert payments._safe_base_url("https://evil.com", None) == settings.default_base_url()
    assert payments._safe_base_url(None, "https://evil.com/phish") == settings.default_base_url()
    assert payments._safe_base_url("https://3hao-ui.cn/watch", None) == "https://3hao-ui.cn"
    assert payments._safe_base_url("http://localhost:5173", None) == "http://localhost:5173"


# ---------------------------------------------------------------------------
# 7. 认证防枚举与限流
# ---------------------------------------------------------------------------

def test_auth_duplicate_register_timing_guard_and_rate_limit(monkeypatch):
    client = TestClient(main.app)
    _register_and_login(client, "dup@example.com")

    dup = client.post("/api/register", json={"email": "dup@example.com", "password": "password123"})
    assert dup.status_code == 409

    # 用户不存在时同样调用 verify_password（防止时序枚举）
    called = []
    orig_verify = auth.verify_password

    def spy_verify(password: str, password_hash: str) -> bool:
        called.append(password_hash)
        return orig_verify(password, password_hash)

    monkeypatch.setattr(auth, "verify_password", spy_verify)
    missing = client.post("/api/login", json={"email": "nobody@example.com", "password": "password123"})
    assert missing.status_code == 401
    assert len(called) == 1

    # 注册限流：前面已注册 1 次成功 + 1 次 409（均计入限流），再发 8 次达 10 次上限，第 11 次返回 429
    for i in range(8):
        r = client.post("/api/register", json={"email": f"u{i}@example.com", "password": "password123"})
        assert r.status_code == 200
    r_limited = client.post("/api/register", json={"email": "u99@example.com", "password": "password123"})
    assert r_limited.status_code == 429
