"""SMART BATCH PROXY SCRAPER — خدمة خلفية للبوت.
يفحص البروكسيات ضد بواباتك الفعلية قبل الحفظ.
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
from typing import Dict, List

import requests
from bs4 import BeautifulSoup
import urllib3

import db as DB

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

log = logging.getLogger("scraper")

# ═══════════════════════════════════════════════════════════════
# المصادر
# ═══════════════════════════════════════════════════════════════
SOURCES = [
    "https://www.sslproxies.org/",
    "https://free-proxy-list.net/",
    "https://www.us-proxy.org/",
    "https://free-proxy-list.net/anonymous-proxy.html",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt",
    "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/proxy.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/clarketm/proxy-list/master/proxy-list-raw.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/all/data.txt",
    "https://api.proxyscrape.com/v2/?request=getproxies&protocol=http&timeout=10000&country=all&ssl=all&anonymity=all",
    "https://api.proxyscrape.com/v2/?request=getproxies&protocol=socks5&timeout=10000&country=all",
]

# ✅ بواباتك الفعلية — البروكسي يجب أن يدعم إحداها
GATE_TARGETS = [
    "https://isbha.com/donations/support-isbha/",
    "https://alternateuniverseelvis.my-online.store/",
    "https://vitabase.com/product/digestive-enzyme",
    "https://afscv.org/",
]

# فحص أساسي (تأكيد أن البروكسي يعمل)
TEST_ENDPOINTS = [
    {"url": "http://checkip.amazonaws.com/", "type": "text", "name": "aws"},
    {"url": "https://api.ipify.org/", "type": "text", "name": "ipify"},
    {"url": "https://ident.me/", "type": "text", "name": "ident"},
]

# ═══════════════════════════════════════════════════════════════
# الإعدادات
# ═══════════════════════════════════════════════════════════════
SCRAPE_INTERVAL = int(os.getenv("SCRAPE_INTERVAL", "1800"))
BATCH_SIZE = int(os.getenv("SCRAPE_BATCH_SIZE", "50"))
MAX_WORKERS = int(os.getenv("SCRAPE_WORKERS", "25"))
CONFIRM_TIMEOUT = int(os.getenv("SCRAPE_CONFIRM_TIMEOUT", "10"))
MIN_VALID = int(os.getenv("SCRAPE_MIN_VALID", "1"))
TARGET_USER = os.getenv("SCRAPE_TARGET_USER", "0")
MAX_STORE = int(os.getenv("SCRAPE_MAX_STORE", "200"))
QUALITY_CHECK = os.getenv("SCRAPE_QUALITY_CHECK", "1") == "1"
PER_SOURCE_LIMIT = int(os.getenv("SCRAPE_PER_SOURCE", "300"))

UA_LIST = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]

_IP_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")
_LOCK = threading.Lock()
_RUNNING = False
_LAST_RUN = 0.0
_LAST_STATS: Dict = {}


def _ua() -> str:
    return random.choice(UA_LIST)


def _valid_ip(ip: str) -> bool:
    if not ip or not _IP_RE.match(ip):
        return False
    return all(0 <= int(p) <= 255 for p in ip.split("."))


def _extract_ip(resp, ep: Dict) -> str:
    try:
        if ep["type"] == "text":
            return resp.text.strip()
        data = resp.json()
        key = ep.get("key", "ip")
        return str(data.get(key, ""))
    except Exception:
        return ""


# ═══════════════════════════════════════════════════════════════
# الجمع
# ═══════════════════════════════════════════════════════════════
def _extract_from_html(html: str) -> List[Dict]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for table in soup.find_all("table"):
        for row in table.find_all("tr")[1:200]:
            cols = row.find_all("td")
            if len(cols) >= 2:
                ip, port = cols[0].text.strip(), cols[1].text.strip()
                if _valid_ip(ip) and port.isdigit():
                    out.append({"ip": ip, "port": port, "type": "http"})
    return out


def _extract_from_text(text: str) -> List[Dict]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "://" in line:
            line = line.split("://", 1)[1]
        if "@" in line:
            line = line.split("@", 1)[1]
        if ":" in line and "." in line:
            parts = line.split(":")
            if len(parts) >= 2:
                ip, port = parts[0].strip(), parts[1].strip()
                if _valid_ip(ip) and port.isdigit():
                    out.append({"ip": ip, "port": port, "type": "http"})
    return out


def _fetch_source(src: str) -> List[Dict]:
    try:
        r = requests.get(src, headers={"User-Agent": _ua()},
                         timeout=15, verify=False)
        if r.status_code != 200:
            return []
        if "raw.githubusercontent.com" in src or src.endswith(".txt") or "proxyscrape" in src:
            proxies = _extract_from_text(r.text)
        else:
            proxies = _extract_from_html(r.text)
        random.shuffle(proxies)
        return proxies[:PER_SOURCE_LIMIT]
    except Exception as e:
        log.debug("scraper: %s → %s", src[:50], type(e).__name__)
        return []


def scrape_all() -> List[Dict]:
    all_p = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        futures = [ex.submit(_fetch_source, src) for src in SOURCES]
        for f in concurrent.futures.as_completed(futures):
            try:
                all_p.extend(f.result())
            except Exception:
                pass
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
def _test_basic(proxy: Dict) -> bool:
    """فحص أساسي — هل البروكسي يعمل؟"""
    cfg = {"http": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}",
           "https": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}"}
    headers = {"User-Agent": _ua(), "Connection": "close"}
    for ep in TEST_ENDPOINTS:
        try:
            r = requests.get(ep["url"], proxies=cfg, timeout=8,
                             headers=headers, verify=False)
            if r.status_code == 200:
                ip = _extract_ip(r, ep)
                if ip and _valid_ip(ip):
                    return True
        except Exception:
            continue
    return False


def _test_gate(proxy: Dict) -> bool:
    """✅ الفحص الحقيقي — هل البروكسي يدعم بوابة فعلية؟"""
    if not QUALITY_CHECK:
        return True
    cfg = {"http": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}",
           "https": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}"}
    headers = {"User-Agent": _ua(), "Connection": "close",
               "Accept": "text/html,*/*"}
    for target in GATE_TARGETS:
        try:
            r = requests.get(target, proxies=cfg, timeout=CONFIRM_TIMEOUT,
                             headers=headers, verify=False, allow_redirects=True)
            if r.status_code < 500:
                log.debug("gate ok: %s via %s:%s", target[:30],
                          proxy["ip"], proxy["port"])
                return True
        except Exception:
            continue
    return False


def _check_one(proxy: Dict) -> Dict:
    """فحص كامل: basic + gate."""
    if not _test_basic(proxy):
        return None
    if not _test_gate(proxy):
        return None
    return {"proxy": proxy}


# ═══════════════════════════════════════════════════════════════
# الحفظ
# ═══════════════════════════════════════════════════════════════
def _store(proxy: Dict, latency: int = 0) -> int:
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

        for b in range(total_batches):
            batch = raw[b * BATCH_SIZE:(b + 1) * BATCH_SIZE]
            log.info("scraper: دفعة %d/%d (%d بروكسي)", b + 1, total_batches, len(batch))

            with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
                futures = [ex.submit(_check_one, p) for p in batch]
                for f in concurrent.futures.as_completed(futures):
                    res = f.result()
                    if not res:
                        continue
                    valid_count += 1
                    stored_total += _store(res["proxy"], 0)

            if b < total_batches - 1:
                time.sleep(1 + random.random())

        _LAST_RUN = time.time()
        _LAST_STATS = {
            "ok": True,
            "raw": len(raw),
            "valid": valid_count,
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
