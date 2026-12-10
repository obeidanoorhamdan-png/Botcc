"""تحليل وفحص وإدارة البروكسيات."""
import asyncio
import os
import re

import httpx

CHECK_URL = os.getenv("PROXY_CHECK_URL", "https://api.ipify.org?format=json")
MAX_LATENCY = int(os.getenv("PROXY_MAX_LATENCY", "3000"))
CONC = int(os.getenv("PROXY_VALIDATE_CONC", "25"))

_RE = re.compile(r"^(?:(?P<scheme>[a-z0-9]+)://)?(?:(?P<u>[^:@\s]+):(?P<p>[^@\s]+)@)?"
                 r"(?P<host>[a-z0-9.\-]+):(?P<port>\d{1,5})$", re.I)


def parse(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.count(":") == 3 and "@" not in raw:
        parts = raw.split(":")
        raw = f"{parts[2]}:{parts[3]}@{parts[0]}:{parts[1]}"
    m = _RE.match(raw)
    if not m:
        return None
    port = int(m.group("port"))
    if not 0 < port < 65536:
        return None
    scheme = (m.group("scheme") or "http").lower()
    if scheme not in ("http", "https", "socks5", "socks4"):
        scheme = "http"
    user, pwd = m.group("u"), m.group("p")
    auth = f"{user}:{pwd}@" if user else ""
    return {"raw": raw, "host": m.group("host"), "port": port,
            "url": f"{scheme}://{auth}{m.group('host')}:{port}"}


async def validate(p, timeout=8.0):
    t0 = asyncio.get_event_loop().time()
    try:
        async with httpx.AsyncClient(proxy=p["url"], timeout=timeout, follow_redirects=True) as c:
            r = await c.get(CHECK_URL, headers={"user-agent": "Mozilla/5.0"})
            ms = int((asyncio.get_event_loop().time() - t0) * 1000)
            if r.status_code != 200:
                return {"ok": False, "error": f"HTTP {r.status_code}"}
            try:
                ip = r.json().get("ip", "")
            except Exception:
                ip = r.text.strip()[:40]
            if not re.match(r"^[0-9a-f.:]+$", ip or ""):
                return {"ok": False, "error": "رد غير صالح"}
            if ms > MAX_LATENCY:
                return {"ok": False, "error": f"بطيء {ms}ms"}
            return {"ok": True, "latency": ms, "ip": ip}
    except httpx.TimeoutException:
        return {"ok": False, "error": "مهلة"}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}


async def validate_many(items):
    sem = asyncio.Semaphore(CONC)

    async def one(p):
        async with sem:
            r = await validate(p)
            return p, r

    return await asyncio.gather(*(one(p) for p in items))


class Pool:
    """دوران دائري لكل مستخدم."""

    def __init__(self):
        self._idx = {}

    def next(self, tg_id, rows):
        if not rows:
            return None
        i = self._idx.get(tg_id, 0) % len(rows)
        self._idx[tg_id] = i + 1
        return rows[i]


POOL = Pool()
