"""SMART BATCH PROXY SCRAPER — خدمة خلفية احترافية للبوت.
المطور: Eng Obeida Hamdan © 2024
- مصادر متعددة (20+)
- فحص أولي متعدد النقاط
- فحص تأكيدي
- فحص جودة ضد بوابات الفحص
- حفظ ذكي (بدون تكرار)
- تعطيل تلقائي للميت
"""
import asyncio
import concurrent.futures
import logging
import math
import os
import random
import re
import threading
import time
from collections import defaultdict
from typing import Dict, List, Optional

import requests
from bs4 import BeautifulSoup
import urllib3

import db as DB

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

log = logging.getLogger("scraper")

# ═══════════════════════════════════════════════════════════════
# المصادر (20+)
# ═══════════════════════════════════════════════════════════════
SOURCES = [
    # HTML
    "https://www.sslproxies.org/",
    "https://free-proxy-list.net/",
    "https://www.us-proxy.org/",
    "https://www.socks-proxy.net/",
    "https://free-proxy-list.net/anonymous-proxy.html",
    "https://www.proxy-list.download/HTTP",
    # Raw GitHub
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt",
    "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/proxy.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/clarketm/proxy-list/master/proxy-list-raw.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/all/data.txt",
    "https://raw.githubusercontent.com/zloi-user/hideip.me/main/http.txt",
    "https://raw.githubusercontent.com/zloi-user/hideip.me/main/socks5.txt",
    # API
    "https://api.proxyscrape.com/v2/?request=getproxies&protocol=http&timeout=10000&country=all&ssl=all&anonymity=all",
    "https://api.proxyscrape.com/v2/?request=getproxies&protocol=socks5&timeout=10000&country=all",
    "https://proxyspace.pro/http.txt",
    "https://proxyspace.pro/https.txt",
    "https://proxyspace.pro/socks5.txt",
]

# ═══════════════════════════════════════════════════════════════
# نقاط الفحص
# ═══════════════════════════════════════════════════════════════
TEST_ENDPOINTS = [
    {"url": "http://checkip.amazonaws.com/", "type": "text", "name": "aws"},
    {"url": "https://api.ipify.org/", "type": "text", "name": "ipify"},
    {"url": "https://ident.me/", "type": "text", "name": "ident"},
    {"url": "http://icanhazip.com/", "type": "text", "name": "ican"},
    {"url": "https://jsonip.com/", "type": "json", "name": "jsonip", "key": "ip"},
    {"url": "http://httpbin.org/ip", "type": "json", "name": "httpbin", "key": "origin"},
    {"url": "https://ipinfo.io/ip", "type": "text", "name": "ipinfo"},
    {"url": "https://ifconfig.me/ip", "type": "text", "name": "ifconfig"},
    {"url": "https://ipecho.net/plain", "type": "text", "name": "ipecho"},
]

CONFIRM_ENDPOINTS = [
    {"url": "http://httpbin.org/ip", "type": "json", "name": "httpbin", "key": "origin"},
    {"url": "https://api.ipify.org?format=json", "type": "json", "name": "ipify", "key": "ip"},
    {"url": "https://jsonip.com/", "type": "json", "name": "jsonip", "key": "ip"},
]

# فحص جودة — يدعم HTTPS للبوابات
QUALITY_TARGETS = [
    "https://vitabase.com/product/digestive-enzyme",
    "https://switchupcb.com/shop/i-buy/",
    "https://cucciobeauty.co.uk/my-account/",
]

# ═══════════════════════════════════════════════════════════════
# الإعدادات
# ═══════════════════════════════════════════════════════════════
SCRAPE_INTERVAL = int(os.getenv("SCRAPE_INTERVAL", "1800"))
BATCH_SIZE = int(os.getenv("SCRAPE_BATCH_SIZE", "50"))
MAX_WORKERS = int(os.getenv("SCRAPE_WORKERS", "25"))
CONFIRM_TIMEOUT = int(os.getenv("SCRAPE_CONFIRM_TIMEOUT", "6"))
MIN_VALID = int(os.getenv("SCRAPE_MIN_VALID", "3"))
TARGET_USER = os.getenv("SCRAPE_TARGET_USER", "0")
MAX_STORE = int(os.getenv("SCRAPE_MAX_STORE", "200"))
QUALITY_CHECK = os.getenv("SCRAPE_QUALITY_CHECK", "1") == "1"
QUALITY_TIMEOUT = int(os.getenv("SCRAPE_QUALITY_TIMEOUT", "8"))
PER_SOURCE_LIMIT = int(os.getenv("SCRAPE_PER_SOURCE", "300"))

UA_LIST = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/118.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1",
]

_IP_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")
_LOCK = threading.Lock()
_RUNNING = False
_LAST_RUN = 0.0
_LAST_STATS: Dict = {}

# إحصائيات المصادر
_SOURCE_STATS: Dict[str, Dict] = defaultdict(lambda: {"tried": 0, "got": 0, "good": 0})


# ═══════════════════════════════════════════════════════════════
# أدوات
# ═══════════════════════════════════════════════════════════════
def _ua() -> str:
    return random.choice(UA_LIST)


def _valid_ip(ip: str) -> bool:
    if not ip or not _IP_RE.match(ip):
        return False
    return all(0 <= int(p) <= 255 for p in ip.split("."))


def _extract_ip(resp, ep: Dict) -> Optional[str]:
    try:
        if ep["type"] == "text":
            return resp.text.strip()
        data = resp.json()
        key = ep.get("key", "ip")
        if "." in key:
            cur = data
            for part in key.split("."):
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    return None
            return str(cur) if cur else None
        return str(data.get(key, ""))
    except Exception:
        return None


# ═══════════════════════════════════════════════════════════════
# الجمع
# ═══════════════════════════════════════════════════════════════
def _extract_from_html(html: str, source: str) -> List[Dict]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for table in soup.find_all("table"):
        for row in table.find_all("tr")[1:200]:
            cols = row.find_all("td")
            if len(cols) >= 2:
                ip, port = cols[0].text.strip(), cols[1].text.strip()
                if _valid_ip(ip) and port.isdigit():
                    ptype = "https" if "ssl" in source else "http"
                    out.append({
                        "ip": ip, "port": port, "type": ptype,
                        "source": source.split("/")[2] if "//" in source else source,
                        "country": cols[2].text.strip() if len(cols) > 2 else "Unknown",
                        "anonymity": cols[4].text.strip() if len(cols) > 4 else "Unknown",
                    })
    return out


def _extract_from_text(text: str, source: str = "raw") -> List[Dict]:
    out = []
    src_name = source.split("/")[2] if "//" in source else source
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # صيغ متعددة
        if "://" in line:
            line = line.split("://", 1)[1]
        if "@" in line:
            line = line.split("@", 1)[1]
        if ":" in line and "." in line:
            parts = line.split(":")
            if len(parts) >= 2:
                ip, port = parts[0].strip(), parts[1].strip()
                if _valid_ip(ip) and port.isdigit():
                    ptype = "socks5" if "socks5" in source.lower() else "http"
                    out.append({"ip": ip, "port": port, "type": ptype,
                                "source": src_name, "country": "Unknown",
                                "anonymity": "Unknown"})
    return out


def _fetch_source(src: str) -> List[Dict]:
    """يجلب من مصدر واحد مع معالجة أخطاء."""
    try:
        r = requests.get(src, headers={"User-Agent": _ua()},
                         timeout=15, verify=False)
        if r.status_code != 200:
            _SOURCE_STATS[src]["tried"] += 1
            return []

        if "raw.githubusercontent.com" in src or src.endswith(".txt"):
            proxies = _extract_from_text(r.text, src)
        else:
            proxies = _extract_from_html(r.text, src)

        _SOURCE_STATS[src]["tried"] += 1
        _SOURCE_STATS[src]["got"] += len(proxies)
        random.shuffle(proxies)
        return proxies[:PER_SOURCE_LIMIT]
    except Exception as e:
        log.debug("scraper: %s → %s", src[:50], type(e).__name__)
        _SOURCE_STATS[src]["tried"] += 1
        return []


def scrape_all() -> List[Dict]:
    """يجلب من كل المصادر بالتوازي."""
    all_p = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        futures = {ex.submit(_fetch_source, src): src for src in SOURCES}
        for f in concurrent.futures.as_completed(futures):
            try:
                batch = f.result()
                all_p.extend(batch)
            except Exception:
                pass

    # إزالة التكرار
    seen, uniq = set(), []
    for p in all_p:
        k = f"{p['ip']}:{p['port']}"
        if k not in seen:
            seen.add(k)
            uniq.append(p)

    log.info("scraper: خام=%d فريد=%d", len(all_p), len(uniq))
    return uniq


# ═══════════════════════════════════════════════════════════════
# الفحص
# ═══════════════════════════════════════════════════════════════
def _test_one(proxy: Dict, endpoints: List[Dict]) -> Optional[Dict]:
    cfg = {"http": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}",
           "https": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}"}
    headers = {"User-Agent": _ua(), "Connection": "close"}
    working, times = [], []
    for ep in endpoints:
        try:
            t0 = time.time()
            r = requests.get(ep["url"], proxies=cfg, timeout=8,
                             headers=headers, verify=False)
            ms = (time.time() - t0) * 1000
            if r.status_code == 200:
                ip = _extract_ip(r, ep)
                if ip and _valid_ip(ip):
                    working.append(ep["name"])
                    times.append(ms)
        except Exception:
            continue
    if len(working) < max(1, len(endpoints) // 2):
        return None
    return {"proxy": proxy, "working": working,
            "avg_ms": round(sum(times) / len(times)) if times else 9999}


def _confirm_one(proxy: Dict) -> Dict:
    cfg = {"http": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}",
           "https": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}"}
    headers = {"User-Agent": _ua(), "Connection": "close"}
    for ep in CONFIRM_ENDPOINTS:
        try:
            t0 = time.time()
            r = requests.get(ep["url"], proxies=cfg, timeout=CONFIRM_TIMEOUT,
                             headers=headers, verify=False)
            ms = round((time.time() - t0) * 1000)
            if r.status_code != 200:
                continue
            ip = _extract_ip(r, ep)
            if ip and _valid_ip(ip):
                return {"ok": True, "latency": ms, "ip": ip, "endpoint": ep["name"]}
        except Exception:
            continue
    return {"ok": False}


def _quality_check(proxy: Dict) -> bool:
    """فحص جودة: هل البروكسي يدعم HTTPS لبوابات الفحص؟"""
    if not QUALITY_CHECK:
        return True
    cfg = {"http": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}",
           "https": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}"}
    headers = {"User-Agent": _ua(), "Connection": "close",
               "Accept": "text/html,*/*"}
    for target in QUALITY_TARGETS:
        try:
            r = requests.get(target, proxies=cfg, timeout=QUALITY_TIMEOUT,
                             headers=headers, verify=False, allow_redirects=True)
            if r.status_code < 500:
                return True
        except Exception:
            continue
    return False


# ═══════════════════════════════════════════════════════════════
# الحفظ
# ═══════════════════════════════════════════════════════════════
def _store(proxy: Dict, latency: int) -> int:
    url = f"{proxy['type']}://{proxy['ip']}:{proxy['port']}"
    raw = f"{proxy['ip']}:{proxy['port']}"

    if TARGET_USER and TARGET_USER.isdigit() and int(TARGET_USER) > 0:
        targets = [int(TARGET_USER)]
    else:
        targets = [r["tg_id"] for r in DB.all_users()]

    stored = 0
    for tg in targets:
        room = MAX_STORE - DB.count_proxies(tg)
        if room <= 0:
            continue
        try:
            DB.add_proxy(tg, raw, url, proxy["ip"], int(proxy["port"]), latency)
            stored += 1
        except Exception as e:
            log.warning("store error: %s", type(e).__name__)
    return stored


# ═══════════════════════════════════════════════════════════════
# دورة كاملة
# ═══════════════════════════════════════════════════════════════
def run_cycle() -> Dict:
    global _RUNNING, _LAST_RUN, _LAST_STATS
    with _LOCK:
        if _RUNNING:
            return {"ok": False, "reason": "already running"}
        _RUNNING = True

    t_start = time.time()
    try:
        raw = scrape_all()
        if not raw:
            return {"ok": False, "reason": "لا بروكسي خام"}

        random.shuffle(raw)
        total_batches = math.ceil(len(raw) / BATCH_SIZE)
        valid_count = 0
        stored_total = 0
        quality_passed = 0

        for b in range(total_batches):
            batch = raw[b * BATCH_SIZE:(b + 1) * BATCH_SIZE]
            endpoints = random.sample(TEST_ENDPOINTS, k=min(3, len(TEST_ENDPOINTS)))
            log.info("scraper: دفعة %d/%d (%d بروكسي)", b + 1, total_batches, len(batch))

            with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
                futures = [ex.submit(_test_one, p, endpoints) for p in batch]
                for f in concurrent.futures.as_completed(futures):
                    res = f.result()
                    if not res:
                        continue
                    conf = _confirm_one(res["proxy"])
                    if not conf or not conf.get("ok"):
                        continue
                    valid_count += 1

                    # فحص جودة
                    if QUALITY_CHECK and not _quality_check(res["proxy"]):
                        continue
                    quality_passed += 1

                    stored_total += _store(res["proxy"], conf["latency"])

            if b < total_batches - 1:
                time.sleep(2 + random.random())

        _LAST_RUN = time.time()
        _LAST_STATS = {
            "ok": True,
            "raw": len(raw),
            "valid": valid_count,
            "quality": quality_passed,
            "stored": stored_total,
            "elapsed": round(time.time() - t_start, 1),
        }
        log.info("scraper: خلاصة %s", _LAST_STATS)
        return _LAST_STATS
    except Exception as e:
        log.exception("scraper cycle error: %s", e)
        return {"ok": False, "reason": type(e).__name__}
    finally:
        _RUNNING = False


# ═══════════════════════════════════════════════════════════════
# loop
# ═══════════════════════════════════════════════════════════════
async def loop():
    await asyncio.sleep(60)
    while True:
        try:
            result = await asyncio.to_thread(run_cycle)
            log.info("scraper result: %s", result)
        except Exception as e:
            log.exception("scraper loop: %s", e)
        await asyncio.sleep(SCRAPE_INTERVAL)


def last_stats() -> Dict:
    return dict(_LAST_STATS)


def last_run() -> float:
    return _LAST_RUN


def source_stats() -> Dict:
    """إحصائيات المصادر (للأدمن)."""
    return dict(_SOURCE_STATS)
