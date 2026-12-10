"""تحليل وفحص وإدارة البروكسيات — نسخة نظيفة متوافقة مع main.py."""
import asyncio
import os
import re
import time
from typing import Optional

import httpx

# ─────────────────────────── الإعدادات ───────────────────────────
CHECK_URL = os.getenv("PROXY_CHECK_URL", "https://api.ipify.org?format=json")
MAX_LATENCY = int(os.getenv("PROXY_MAX_LATENCY", "5000"))
CONC = int(os.getenv("PROXY_VALIDATE_CONC", "25"))
TIMEOUT = float(os.getenv("PROXY_TIMEOUT", "10.0"))
USER_AGENT = os.getenv(
    "PROXY_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
)

SUPPORTED_SCHEMES = ("http", "https", "socks5", "socks4")
_IP_RE = re.compile(r"^[0-9a-fA-F.:]+$")
_RE = re.compile(
    r"^(?:(?P<scheme>[a-z0-9]+)://)?"
    r"(?:(?P<u>[^:@\s]+):(?P<p>[^@\s]+)@)?"
    r"(?P<host>[a-z0-9.\-]+):(?P<port>\d{1,5})$",
    re.I,
)

# ─────────────────────── كاش IP الحقيقي ───────────────────────
_real_ip_cache: Optional[str] = None
_real_ip_lock = asyncio.Lock()


async def get_real_ip(force: bool = False) -> str:
    """يجلب IP السيرفر الحقيقي (بدون بروكسي) مرة واحدة ويخزنه."""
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
                    try:
                        _real_ip_cache = (r.json().get("ip") or "").strip()
                    except Exception:
                        _real_ip_cache = r.text.strip()[:45]
        except Exception:
            _real_ip_cache = ""
        return _real_ip_cache or ""


# ─────────────────────────── التحليل ───────────────────────────
def parse(raw):
    """يحلل نص البروكسي ويرجع dict أو None (متوافق مع main.py)."""
    raw = (raw or "").strip()
    if not raw or raw.startswith("#"):
        return None

    # دعم صيغة host:port:user:pass  →  user:pass@host:port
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
    if not host or len(host) > 253:
        return None

    auth = f"{m.group('u')}:{m.group('p')}@" if m.group("u") else ""
    return {
        "raw": raw,
        "host": host,
        "port": port,
        "scheme": scheme,
        "url": f"{scheme}://{auth}{host}:{port}",
    }


# ─────────────────────────── الفحص ───────────────────────────
async def validate(p, timeout: Optional[float] = None):
    """فحص كامل يرجع dict: {ok, latency, ip, error} (متوافق مع main.py)."""
    timeout = TIMEOUT if timeout is None else timeout
    url = p["url"] if isinstance(p, dict) else str(p)
    real_ip = await get_real_ip()
    t0 = time.perf_counter()

    try:
        async with httpx.AsyncClient(
            proxy=url,
            timeout=timeout,
            follow_redirects=True,
            verify=False,
        ) as c:
            r = await c.get(CHECK_URL, headers={"user-agent": USER_AGENT})
    except httpx.TimeoutException:
        return {"ok": False, "error": "مهلة"}
    except httpx.ProxyError:
        return {"ok": False, "error": "خطأ بروكسي"}
    except httpx.ConnectError:
        return {"ok": False, "error": "فشل الاتصال"}
    except httpx.UnsupportedProtocol:
        return {"ok": False, "error": "بروتوكول غير مدعوم (ثبّت httpx[socks])"}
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
        return {"ok": False, "latency": latency, "ip": ip,
                "error": "بروكسي شفاف (نفس IP)"}

    if latency > MAX_LATENCY:
        return {"ok": False, "latency": latency, "ip": ip,
                "error": f"بطيء {latency}ms"}

    return {"ok": True, "latency": latency, "ip": ip}


async def validate_many(items, conc: Optional[int] = None):
    """فحص قائمة بروكسيات بالتوازي. يرجع [(proxy, result), ...]."""
    conc = CONC if conc is None else conc
    sem = asyncio.Semaphore(max(1, conc))

    async def one(p):
        async with sem:
            return p, await validate(p)

    return await asyncio.gather(*(one(p) for p in items))


# ─────────────────────────── التدوير ───────────────────────────
class Pool:
    """دوران دائري لكل مستخدم على حدة."""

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
