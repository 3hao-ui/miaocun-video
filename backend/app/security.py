"""安全防护工具：SSRF 公网校验、缓存键规范化、内存滑动窗口限流。"""

import ipaddress
import socket
import threading
import time
from collections import deque
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Request

_LOCAL_HOSTNAMES = ("localhost",)
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal")

_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = {
    "spm_id_from",
    "vd_source",
    "from_spmid",
    "share_source",
    "share_medium",
    "share_plat",
    "fbclid",
    "gclid",
    "si",
    "feature",
    "pp",
}


def validate_public_url(url: str) -> str:
    """校验 URL 为合法公网 http(s) 地址，拦截内网、回环与云元数据地址。"""
    parts = urlsplit((url or "").strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("请输入合法的 http(s) 视频链接")

    host = parts.hostname.lower().rstrip(".")
    if host in _LOCAL_HOSTNAMES or any(host.endswith(s) for s in _LOCAL_SUFFIXES):
        raise ValueError("禁止访问内网或本机地址")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if not ip.is_global:
            raise ValueError("禁止访问内网或保留地址")
        return url

    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError("无法解析该链接的域名，请检查链接是否正确") from exc

    if not infos:
        raise ValueError("无法解析该链接的域名，请检查链接是否正确")

    for info in infos:
        addr = info[4][0]
        # 剥离 IPv6 scope id（如 fe80::1%eth0）
        addr = addr.split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr)
        except ValueError as exc:
            raise ValueError("目标域名解析结果异常，已拒绝访问") from exc
        if not resolved_ip.is_global:
            raise ValueError("目标域名解析到内网地址，已拒绝访问")

    return url


def canonical_cache_key(url: str) -> str:
    """移除 fragment 与常见追踪参数并排序 query，生成规范化缓存键。"""
    parts = urlsplit((url or "").strip())
    kept = []
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        kl = k.lower()
        if kl in _TRACKING_PARAMS or any(kl.startswith(p) for p in _TRACKING_PARAM_PREFIXES):
            continue
        kept.append((k, v))
    kept.sort(key=lambda item: (item[0], item[1]))
    query = urlencode(kept, doseq=True)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, query, ""))


def client_ip(request: Request) -> str:
    """提取客户端 IP（优先反向代理透传的 X-Real-IP / X-Forwarded-For）。"""
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """线程安全的内存滑动窗口限流器。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            q = self._buckets.get(key)
            if q is None:
                q = deque()
                self._buckets[key] = q
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
