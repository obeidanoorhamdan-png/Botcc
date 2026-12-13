"""SMART BATCH PROXY SCRAPER — خدمة خلفية للبوت.
المطور: Eng Obeida Hamdan © 2024
يحفظ تلقائياً في db.py بدون تدخل المستخدم.
+ فحص جودة ضد بوابات الفحص (vitabase.com, switchupcb.com)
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

# ─────────────────────────── الإعدادات ───────────────────────────
SOURCES = [
    "https://www.sslproxies.org/",
    "https://free-proxy-list.net/",
    "https://www.us-proxy.org/",
    "https://www.socks-proxy.net/",
    "https://free-proxy-list.net/anonymous-proxy.html",
    "https://www.proxy-list.download/HTTP",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/proxy.txt",
    "https://api.proxyscrape.com/v2/?request=getproxies&protocol=http&timeout=10000&country=all&ssl=all&anonymity=all",
]

TEST_ENDPOINTS = [
    {"url": "http://checkip.amazonaws.com/", "type": "text", "name": "aws"},
    {"url": "https://api.ipify.org/", "type": "text", "name": "ipify"},
    {"url": "https://ident.me/", "type": "text", "name": "ident"},
    {"url": "http://icanhazip.com/", "type": "text", "name": "ican"},
    {"url": "https://jsonip.com/", "type": "json", "name": "jsonip", "key": "ip"},
    {"url": "http://httpbin.org/ip", "type": "json", "name": "httpbin", "key": "origin"},
    {"url": "https://ipinfo.io/ip", "type": "text", "name": "ipinfo"},
    {"url": "https://ifconfig.me/ip", "type": "text", "name": "ifconfig"},
]

CONFIRM_ENDPOINTS = [
    {"url": "http://httpbin.org/ip", "type": "json", "name": "httpbin", "key": "origin"},
    {"url": "https://api.ipify.org?format=json", "type": "json", "name": "ipify", "key": "ip"},
    {"url": "https://jsonip.com/", "type": "json", "name": "jsonip", "key": "ip"},
]

# ✅ فحص جودة ضد بوابات الفحص
QUALITY_TARGETS = [
    "https://vitabase.com/product/digestive-enzyme",
    "https://switchupcb.com/shop/i-buy/",
    "https://cucciobeauty.co.uk/my-account/",
]

# توقيت الخدمة
SCRAPE_INTERVAL = int(os.getenv("SCRAPE_INTERVAL", "1800"))
BATCH_SIZE = int(os.getenv("SCRAPE_BATCH_SIZE", "50"))
MAX_WORKERS = int(os.getenv("SCRAPE_WORKERS", "20"))
CONFIRM_TIMEOUT = int(os.getenv("SCRAPE_CONFIRM_TIMEOUT", "6"))
MIN_VALID = int(os.getenv("SCRAPE_MIN_VALID", "3"))
TARGET_USER = os.getenv("SCRAPE_TARGET_USER", "0")
MAX_STORE = int(os.getenv("SCRAPE_MAX_STORE", "200"))
QUALITY_CHECK = os.getenv("SCRAPE_QUALITY_CHECK", "1") == "1"

UA_LIST = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/118.0",
]

_IP_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")
_LOCK = threading.Lock()
_RUNNING = False
_LAST_RUN = 0.0
_LAST_STATS: Dict = {}


# ─────────────────────────── أدوات ───────────────────────────
def _ua() -> str:
    return random.choice(UA_LIST)


def _valid_ip(ip: str) -> bool:
    if not ip or not _IP_RE.match(ip):
        return False
    return all(0 <= int(p) <= 255 for p in ip.split("."))


def _extract_ip(resp, ep: Dict) -> str | None:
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


# ─────────────────────────── الجمع ───────────────────────────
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
                        "source": source,
                        "country": cols[2].text.strip() if len(cols) > 2 else "Unknown",
                        "anonymity": cols[4].text.strip() if len(cols) > 4 else "Unknown",
                    })
    return out


def _extract_from_text(text: str) -> List[Dict]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if ":" in line and "." in line:
            parts = line.split(":")
            if len(parts) == 2:
                ip, port = parts[0].strip(), parts[1].strip()
                if _valid_ip(ip) and port.isdigit():
                    out.append({"ip": ip, "port": port, "type": "http",
                                "source": "raw", "country": "Unknown",
                                "anonymity": "Unknown"})
    return out


def scrape_all() -> List[Dict]:
    all_p = []
    for src in SOURCES:
        try:
            r = requests.get(src, headers={"User-Agent": _ua()},
                             timeout=15, verify=False)
            if "raw.githubusercontent.com" in src:
                proxies = _extract_from_text(r.text)
            else:
                proxies = _extract_from_html(r.text, src)
            all_p.extend(proxies)
            log.info("scraper: %s → %d", src.split("/")[-1][:40], len(proxies))
            time.sleep(random.uniform(0.5, 1.2))
        except Exception as e:
            log.warning("scraper: %s → %s", src[:50], type(e).__name__)
    seen, uniq = set(), []
    for p in all_p:
        k = f"{p['ip']}:{p['port']}"
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    log.info("scraper: إجمالي فريد %d", len(uniq))
    return uniq


# ─────────────────────────── الفحص ───────────────────────────
def _test_one(proxy: Dict, endpoints: List[Dict]) -> Dict | None:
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


def _confirm_one(proxy: Dict) -> Dict | None:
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
    """✅ فحص جودة: هل البروكسي يدعم HTTPS لبوابات الفحص؟"""
    if not QUALITY_CHECK:
        return True
    cfg = {"http": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}",
           "https": f"{proxy['type']}://{proxy['ip']}:{proxy['port']}"}
    headers = {"User-Agent": _ua(), "Connection": "close",
               "Accept": "text/html,*/*"}
    for target in QUALITY_TARGETS:
        try:
            r = requests.get(target, proxies=cfg, timeout=10,
                             headers=headers, verify=False, allow_redirects=True)
            if r.status_code < 500:
                return True
        except Exception:
            continue
    return False


# ─────────────────────────── حفظ ───────────────────────────
def _store(proxy: Dict, latency: int):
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


# ─────────────────────────── دورة كاملة ───────────────────────────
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

                    # ✅ فحص جودة إضافي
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
        return _LAST_STATS
    except Exception as e:
        log.exception("scraper cycle error: %s", e)
        return {"ok": False, "reason": type(e).__name__}
    finally:
        _RUNNING = False


# ─────────────────────────── loop للبوت ───────────────────────────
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
