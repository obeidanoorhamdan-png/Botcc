"""تحليل وفحص وإدارة البروكسيات."""
import asyncio
import os
import re
import time
from typing import Optional

import httpx

CHECK_URL = os.getenv("PROXY_CHECK_URL", "https://api.ipify.org?format=json")
MAX_LATENCY = int(os.getenv("PROXY_MAX_LATENCY", "5000"))
CONC = int(os.getenv("PROXY_VALIDATE_CONC", "25"))
TIMEOUT = float(os.getenv("PROXY_TIMEOUT", "10.0"))
USER_AGENT = os.getenv("PROXY_USER_AGENT",
                       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")

GATE_TARGETS = {
    "vitabase": "https://vitabase.com/product/digestive-enzyme",
    "isbha": "https://isbha.com/donations/support-isbha/",
    "alternate": "https://alternateuniverseelvis.my-online.store/",
    "afscv": "https://afscv.org/",
}

SUPPORTED_SCHEMES = ("http", "https", "socks5", "socks4")
_IP_RE = re.compile(r"^[0-9a-fA-F.:]+$")
_RE = re.compile(
    r"^(?:(?P<scheme>[a-z0-9]+)://)?"
    r"(?:(?P<u>[^:@\s]+):(?P<p>[^@\s]+)@)?"
    r"(?P<host>[a-z0-9.\-]+):(?P<port>\d{1,5})$",
    re.I,
)

_real_ip_cache: Optional[str] = None
_real_ip_lock = asyncio.Lock()


async def get_real_ip(force: bool = False) -> str:
    global _real_ip_cache
    if _real_ip_cache and not force:
        return _real_ip_cache
    async with _real_ip_lock:
        if _real_ip_cache and not force:
            return _real_ip_cache
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, verify=False) as c:
                r = await c.get(CHECK_URL, headers={"user-agent": USER_AGENT})
                if r.status_code == 200:
                    _real_ip_cache = (r.json().get("ip") or "").strip()
        except Exception:
            _real_ip_cache = ""
        return _real_ip_cache or ""


def parse(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.count(":") == 3 and "@" not in raw:
        a = raw.split(":")
        raw = f"{a[2]}:{a[3]}@{a[0]}:{a[1]}"
    m = _RE.match(raw)
    if not m:
        return None
    try:
        port = int(m.group("port"))
    except (TypeError, ValueError):
        return None
    if not 0 < port < 65536:
        return None
    scheme = (m.group("scheme") or "http").lower()
    if scheme not in SUPPORTED_SCHEMES:
        scheme = "http"
    host = m.group("host")
    if not host:
        return None
    auth = f"{m.group('u')}:{m.group('p')}@" if m.group("u") else ""
    return {
        "raw": raw,
        "host": host,
        "port": port,
        "scheme": scheme,
        "url": f"{scheme}://{auth}{host}:{port}",
    }


async def validate(p, timeout: Optional[float] = None):
    timeout = TIMEOUT if timeout is None else timeout
    url = p["url"] if isinstance(p, dict) else str(p)
    real_ip = await get_real_ip()
    t0 = time.perf_counter()

    try:
        async with httpx.AsyncClient(proxy=url, timeout=timeout,
                                     follow_redirects=True, verify=False) as c:
            r = await c.get(CHECK_URL, headers={"user-agent": USER_AGENT})
    except httpx.TimeoutException:
        return {"ok": False, "error": "مهلة"}
    except httpx.ProxyError:
        return {"ok": False, "error": "خطأ بروكسي"}
    except httpx.ConnectError:
        return {"ok": False, "error": "فشل الاتصال"}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}

    latency = int((time.perf_counter() - t0) * 1000)

    if r.status_code != 200:
        return {"ok": False, "latency": latency, "error": f"HTTP {r.status_code}"}

    try:
        ip = (r.json().get("ip") or "").strip()
    except Exception:
        ip = r.text.strip()[:45]

    if not ip or not _IP_RE.match(ip):
        return {"ok": False, "latency": latency, "error": "رد غير صالح"}

    if real_ip and ip == real_ip:
        return {"ok": False, "latency": latency, "ip": ip, "error": "بروكسي شفاف"}

    if latency > MAX_LATENCY:
        return {"ok": False, "latency": latency, "ip": ip, "error": f"بطيء {latency}ms"}

    return {"ok": True, "latency": latency, "ip": ip}


async def validate_many(items, conc: Optional[int] = None, gate: Optional[str] = None):
    """فحص البروكسيات، مع فحص اختياري ضد بوابة."""
    conc = CONC if conc is None else conc
    sem = asyncio.Semaphore(max(1, conc))

    async def one(p):
        async with sem:
            base = await validate(p)
            if not base.get("ok"):
                return p, base
            if gate:
                target = GATE_TARGETS.get(gate)
                if target:
                    try:
                        url = p["url"] if isinstance(p, dict) else str(p)
                        async with httpx.AsyncClient(proxy=url, timeout=TIMEOUT,
                                                     follow_redirects=True,
                                                     verify=False) as c:
                            gr = await c.get(target, headers={"user-agent": USER_AGENT})
                            if gr.status_code >= 500:
                                base["ok"] = False
                                base["error"] = f"بوابة {gate}: HTTP {gr.status_code}"
                    except Exception as e:
                        base["ok"] = False
                        base["error"] = f"{gate}: {type(e).__name__}"
            return p, base

    return await asyncio.gather(*(one(p) for p in items))


class Pool:
    def __init__(self):
        self._idx = {}

    def next(self, tg_id, rows):
        if not rows:
            return None
        i = self._idx.get(tg_id, 0) % len(rows)
        self._idx[tg_id] = i + 1
        return rows[i]

    def reset(self, tg_id):
        self._idx.pop(tg_id, None)


POOL = Pool()
