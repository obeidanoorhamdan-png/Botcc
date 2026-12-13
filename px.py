"""تحليل وفحص وإدارة البروكسيات — نسخة مُصححة."""
import asyncio
import os
import re
import time
from typing import Optional

import httpx

# ✅ الفحص ضد بوابة حقيقية (isbha) بدل ipify
CHECK_URL = os.getenv("PROXY_CHECK_URL", "https://isbha.com/donations/support-isbha/")
MAX_LATENCY = int(os.getenv("PROXY_MAX_LATENCY", "5000"))
CONC = int(os.getenv("PROXY_VALIDATE_CONC", "25"))
TIMEOUT = float(os.getenv("PROXY_TIMEOUT", "15.0"))
USER_AGENT = os.getenv("PROXY_USER_AGENT",
                       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")

# نقاط فحص بديلة (نستخدم واحدة منها إذا فشلت الأولى)
CHECK_URLS = [
    "https://isbha.com/donations/support-isbha/",
    "https://alternateuniverseelvis.my-online.store/",
    "https://vitabase.com/product/digestive-enzyme",
    "https://afscv.org/",
]

SUPPORTED_SCHEMES = ("http", "https", "socks5", "socks4")
_IP_RE = re.compile(r"^[0-9a-fA-F.:]+$")
_RE = re.compile(
    r"^(?:(?P<scheme>[a-z0-9]+)://)?"
    r"(?:(?P<u>[^:@\s]+):(?P<p>[^@\s]+)@)?"
    r"(?P<host>[a-z0-9.\-]+):(?P<port>\d{1,5})$",
    re.I,
)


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


async def _check_url(proxy_url: str, target: str, timeout: float) -> Optional[dict]:
    """يفحص بروكسي ضد target واحد."""
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(proxy=proxy_url, timeout=timeout,
                                     follow_redirects=True, verify=False) as c:
            r = await c.get(target, headers={"user-agent": USER_AGENT})
            latency = int((time.perf_counter() - t0) * 1000)
            if r.status_code < 500:
                return {"ok": True, "latency": latency, "status": r.status_code}
            return {"ok": False, "latency": latency,
                    "error": f"HTTP {r.status_code}"}
    except httpx.TimeoutException:
        return {"ok": False, "error": "مهلة"}
    except httpx.ProxyError:
        return {"ok": False, "error": "خطأ بروكسي"}
    except httpx.ConnectError:
        return {"ok": False, "error": "فشل الاتصال"}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}


async def validate(p, timeout: Optional[float] = None):
    """يتحقق أن البروكسي يدعم إحدى بواباتك على الأقل."""
    timeout = TIMEOUT if timeout is None else timeout
    url = p["url"] if isinstance(p, dict) else str(p)

    # جرب CHECK_URL أولاً
    r = await _check_url(url, CHECK_URL, timeout)
    if r and r.get("ok"):
        if r["latency"] > MAX_LATENCY:
            return {"ok": False, "latency": r["latency"],
                    "error": f"بطيء {r['latency']}ms"}
        return {"ok": True, "latency": r["latency"], "ip": "gate-ok"}

    # جرب باقي البوابات
    for target in CHECK_URLS:
        if target == CHECK_URL:
            continue
        r = await _check_url(url, target, timeout)
        if r and r.get("ok"):
            if r["latency"] > MAX_LATENCY:
                return {"ok": False, "latency": r["latency"],
                        "error": f"بطيء {r['latency']}ms"}
            return {"ok": True, "latency": r["latency"], "ip": "gate-ok"}

    return {"ok": False, "error": r.get("error") if r else "فشل"}


async def validate_many(items, conc: Optional[int] = None):
    conc = CONC if conc is None else conc
    sem = asyncio.Semaphore(max(1, conc))

    async def one(p):
        async with sem:
            return p, await validate(p)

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
