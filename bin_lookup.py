"""كشف معلومات البطاقة (BIN) — شبكة محلية + مصادر متعددة + كاش."""
import asyncio
import json
import os
import re
import time

import httpx

TIMEOUT = float(os.getenv("BIN_TIMEOUT", "7"))
CACHE_TTL = int(os.getenv("BIN_CACHE_TTL", "604800"))
CACHE_FILE = os.getenv("BIN_CACHE_FILE", "bin_cache.json")
MAX_CACHE = 5000

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

UNKNOWN = {"bank": "—", "brand": "—", "type": "—", "country": "—",
           "country_flag": "", "currency": "", "prepaid": False, "source": "none"}

# IIN -> الشبكة (محلي، بلا شبكة)
NETWORKS = [
    (r"^4", "Visa"),
    (r"^(5[1-5]|2[2-7])", "Mastercard"),
    (r"^3[47]", "Amex"),
    (r"^(6011|65|64[4-9])", "Discover"),
    (r"^35(2[89]|[3-8])", "JCB"),
    (r"^3(0[0-5]|[689])", "Diners"),
    (r"^62", "UnionPay"),
    (r"^(50|5[6-9]|6[0-9])", "Maestro"),
    (r"^(4011|4312|4389|5041|5066|5090|6277|6362|6363)", "Elo"),
    (r"^(6062|3841|6370|6375)", "Hipercard"),
]

TYPE_HINTS = {
    "visa electron": "debit",
    "maestro": "debit",
    "prepaid": "prepaid",
    "charge": "charge",
    "debit": "debit",
    "credit": "credit",
}

_cache = {}
_dirty = False


# ---------------- محلي ----------------
def digits(s):
    return re.sub(r"\D", "", str(s or ""))


def luhn_ok(number):
    n = digits(number)
    if not 6 <= len(n) <= 19:
        return False
    total, alt = 0, False
    for ch in reversed(n):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def brand_of(number):
    n = digits(number)
    for pat, name in NETWORKS:
        if re.match(pat, n):
            return name
    return "—"


def flag_of(alpha2):
    a = (alpha2 or "").strip().upper()
    if len(a) != 2 or not a.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in a)


def normalize_type(raw, scheme=""):
    s = f"{raw or ''} {scheme or ''}".strip().lower()
    for k, v in TYPE_HINTS.items():
        if k in s:
            return v
    return (raw or "—").strip() or "—"


# ---------------- كاش ----------------
def _load_cache():
    global _cache
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        now = time.time()
        _cache = {k: v for k, v in data.items()
                  if isinstance(v, list) and len(v) == 2 and now - v[0] < CACHE_TTL}
    except Exception:
        _cache = {}


def _save_cache():
    global _dirty
    if not _dirty:
        return
    _dirty = False
    try:
        items = sorted(_cache.items(), key=lambda kv: kv[1][0], reverse=True)[:MAX_CACHE]
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(dict(items), f)
    except Exception:
        pass


def _cache_get(key):
    v = _cache.get(key)
    if not v:
        return None
    if time.time() - v[0] > CACHE_TTL:
        _cache.pop(key, None)
        return None
    return v[1]


def _cache_put(key, data):
    global _dirty
    _cache[key] = [time.time(), data]
    _dirty = True
    if len(_cache) > MAX_CACHE:
        for k in list(_cache)[:500]:
            _cache.pop(k, None)
    _save_cache()


_load_cache()


# ---------------- المصادر ----------------
def _pick(d):
    out = dict(UNKNOWN)
    out["source"] = d.get("_src", "?")

    scheme = str(d.get("scheme") or d.get("brand") or "")
    bank = d.get("bank") or {}
    if isinstance(bank, dict):
        bank = bank.get("name") or bank.get("Bank") or ""

    country = d.get("country") or {}
    if isinstance(country, dict):
        a2 = country.get("alpha2") or country.get("A2") or ""
        name = country.get("name") or country.get("Name") or ""
        emoji = country.get("emoji") or country.get("Emoji") or flag_of(a2)
    else:
        a2, name, emoji = "", str(country or ""), ""

    out["bank"] = (bank or "—").strip() or "—"
    out["brand"] = (scheme or "—").strip() or "—"
    out["type"] = normalize_type(d.get("type") or d.get("card_type"), scheme)
    out["country"] = (name or "—").strip() or "—"
    out["country_flag"] = emoji or ""
    out["currency"] = (d.get("currency") or "").strip()
    out["prepaid"] = bool(d.get("prepaid"))
    return out


async def _binlist(client, b):
    r = await client.get(f"https://lookup.binlist.net/{b}",
                         headers={"Accept-Version": "3"})
    if r.status_code != 200:
        return None
    d = r.json() or {}
    if not (d.get("scheme") or d.get("bank") or d.get("country")):
        return None
    d["_src"] = "binlist.net"
    return _pick(d)


async def _handyapi(client, b):
    r = await client.get(f"https://data.handyapi.com/bin/{b}")
    if r.status_code != 200:
        return None
    d = r.json() or {}
    if str(d.get("Status") or "").upper() not in ("SUCCESS", "OK"):
        return None
    d["_src"] = "handyapi"
    return _pick(d)


async def _paystack(client, b):
    r = await client.get(f"https://api.paystack.co/decision/bin/{b}")
    if r.status_code != 200:
        return None
    d = (r.json() or {}).get("data") or {}
    if not d:
        return None
    d["_src"] = "paystack"
    return _pick(d)


async def _binlistio(client, b):
    r = await client.get(f"https://binlist.io/lookup/{b}/",
                         headers={"Accept": "application/json"})
    if r.status_code != 200:
        return None
    try:
        d = r.json() or {}
    except Exception:
        return None
    if not isinstance(d, dict) or not d:
        return None
    d["_src"] = "binlist.io"
    return _pick(d)


SOURCES = (_binlist, _handyapi, _paystack, _binlistio)


# ---------------- الواجهة ----------------
async def lookup(raw):
    """يرجع dict بمعلومات البطاقة، مع تعبئة محلية عند فشل المصادر."""
    b = digits(raw)[:8]
    if len(b) < 6:
        return dict(UNKNOWN)

    local = dict(UNKNOWN)
    local["brand"] = brand_of(b)
    local["source"] = "local"

    cached = _cache_get(b)
    if cached:
        out = dict(local)
        out.update({k: v for k, v in cached.items() if v and v != "—"})
        return out

    headers = {"user-agent": UA, "accept": "application/json"}
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=TIMEOUT,
                                     verify=False, headers=headers) as client:
            for src in SOURCES:
                for attempt in range(2):
                    try:
                        d = await src(client, b)
                    except (httpx.TimeoutException, httpx.HTTPError):
                        d = None
                    except Exception:
                        d = None
                    if d:
                        _cache_put(b, d)
                        out = dict(local)
                        out.update({k: v for k, v in d.items() if v and v != "—"})
                        return out
                    await asyncio.sleep(0.2)
    except Exception:
        pass

    return local


async def lookup_many(prefixes):
    return await asyncio.gather(*(lookup(p) for p in prefixes),
                                return_exceptions=False)


def lookup_sync(raw):
    """نسخة متزامنة للاستخدام خارج الحلقة."""
    try:
        return asyncio.run(lookup(raw))
    except Exception:
        return dict(UNKNOWN)
