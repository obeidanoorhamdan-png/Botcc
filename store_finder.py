"""store_finder.py — خدمة بحث عن متاجر Shopify، تعمل في الخلفية داخل البوت.
ترسل المتاجر الصالحة للأدمن تلقائياً عبر البوت نفسه.
"""
import asyncio
import csv
import json
import logging
import random
import re
import string
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

import httpx

log = logging.getLogger("store_finder")

OUTPUT_TXT = Path("active_stores.txt")
OUTPUT_JSON = Path("active_stores_details.json")
OUTPUT_CSV = Path("active_stores.csv")
SEEN_FILE = Path("seen_slugs.txt")

# إعدادات
CONCURRENCY = 30
DASHBOARD_INTERVAL = 60      # كل دقيقة (بدل 10 ثوانٍ لتقليل اللوج)
MAX_GOOD_STOP = 0            # 0 = لا يتوقف. ضع 100 للإيقاف بعد 100 متجر

# ═══════════════════════════════════════════════════════════════
# مصادر الكلمات
# ═══════════════════════════════════════════════════════════════

COMMON_WORDS = [
    "shop", "store", "mart", "hub", "lab", "studio", "boutique", "outlet",
    "market", "supply", "goods", "depot", "corner", "point", "world",
    "planet", "space", "place", "spot", "yard", "zone", "box", "club",
    "collection", "gallery", "atelier", "emporium", "bazaar", "trading",
    "fashion", "style", "wear", "apparel", "clothing", "outfit", "wardrobe",
    "trend", "chic", "vogue", "couture", "luxe", "luxury", "premium",
    "beauty", "glow", "skin", "care", "cosmetic", "makeup", "fragrance",
    "tech", "gadget", "digital", "smart", "electronic", "device",
    "home", "decor", "furniture", "living", "interior", "design",
    "fit", "fitness", "sport", "active", "gym", "training", "athletic",
    "food", "gourmet", "kitchen", "cook", "recipe", "fresh", "organic",
    "pet", "animal", "dog", "cat", "paw", "critter",
    "toy", "game", "play", "kid", "child", "baby", "junior",
    "art", "craft", "creative", "print", "design", "custom",
    "green", "eco", "natural", "pure", "clean", "sustainable",
    "urban", "city", "metro", "street", "downtown", "local",
    "coastal", "beach", "ocean", "sea", "wave", "surf",
    "mountain", "peak", "trail", "outdoor", "wild", "nature",
    "sun", "moon", "star", "sky", "cloud", "light", "shadow",
    "fire", "ice", "storm", "wind", "rain", "snow", "thunder",
    "gold", "silver", "copper", "bronze", "diamond", "pearl", "gem",
    "royal", "king", "queen", "crown", "noble", "elite", "prime",
    "zen", "aura", "vibe", "spirit", "soul", "mind", "body",
    "nova", "flux", "pulse", "spark", "flash", "bolt", "surge",
    "summit", "apex", "top", "high", "best", "swift", "rapid",
    "quick", "fast", "speed", "turbo", "rocket", "bold", "brave",
    "strong", "power", "force", "mighty", "epic", "calm", "peace",
    "quiet", "serene", "soft", "gentle", "smooth", "new", "modern",
    "current", "now", "today", "classic", "vintage", "retro",
    "heritage", "legacy", "timeless", "north", "south", "east",
    "west", "central", "mid", "cross", "alpha", "beta", "gamma",
    "delta", "omega", "sigma", "theta",
]

SEED_STORES = [
    "fashionnova.myshopify.com",
    "gymshark.myshopify.com",
    "kyliecosmetics.myshopify.com",
    "allbirds.myshopify.com",
    "bombas.myshopify.com",
    "colourpop.myshopify.com",
    "mvmt.myshopify.com",
    "chubbiesshorts.myshopify.com",
    "brooklinen.myshopify.com",
    "harrys.myshopify.com",
]

# ═══════════════════════════════════════════════════════════════
# مولّدات
# ═══════════════════════════════════════════════════════════════

LETTERS = string.ascii_lowercase
DIGITS = string.digits
ALPHABET = LETTERS + DIGITS
CONSONANTS = "bcdfghjklmnpqrstvwxyz"
VOWELS = "aeiou"


def random_slug_random(rng):
    length = rng.randint(5, 8)
    s = "".join(rng.choice(ALPHABET) for _ in range(length))
    if rng.random() < 0.3:
        s += str(rng.randint(1, 999))
    return s


def random_slug_syllable(rng):
    parts = []
    for _ in range(rng.randint(2, 3)):
        parts.append(rng.choice(CONSONANTS))
        parts.append(rng.choice(VOWELS))
        if rng.random() < 0.5:
            parts.append(rng.choice(CONSONANTS))
    if rng.random() < 0.4:
        parts.append(str(rng.randint(1, 99)))
    return "".join(parts)


def generate_from_dictionary(rng):
    out = []
    for _ in range(20):
        style = rng.choice([
            "word", "word_word", "word_num", "word_word_num",
            "the_word", "my_word", "word_co", "word_hub",
        ])
        w1 = rng.choice(COMMON_WORDS)
        w2 = rng.choice(COMMON_WORDS)
        num = rng.choice(["1", "2", "3", "7", "10", "11", "21", "24",
                          "77", "88", "99", "100", "365", "2024", "2025"])
        if style == "word":
            out.append(w1)
        elif style == "word_word":
            out.append(w1 + w2)
        elif style == "word_num":
            out.append(w1 + num)
        elif style == "word_word_num":
            out.append(w1 + w2 + num)
        elif style == "the_word":
            out.append("the" + w1)
        elif style == "my_word":
            out.append("my" + w1)
        elif style == "word_co":
            out.append(w1 + "co")
        else:
            out.append(w1 + "hub")
    return out


# ═══════════════════════════════════════════════════════════════
# فاحص
# ═══════════════════════════════════════════════════════════════

HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "accept-language": "en-US,en;q=0.9",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}


class StoreResult:
    __slots__ = (
        "slug", "url", "ok", "reason", "score",
        "product_count", "available_count", "has_direct_payment",
        "price_min", "price_max", "currency", "sample_product",
        "has_shipping", "response_ms", "ssl_ok", "captcha_free",
        "timestamp", "source",
    )

    def __init__(self, slug, source):
        self.slug = slug
        self.url = f"https://{slug}.myshopify.com"
        self.ok = False
        self.reason = ""
        self.score = 0
        self.product_count = 0
        self.available_count = 0
        self.has_direct_payment = False
        self.price_min = 0.0
        self.price_max = 0.0
        self.currency = "USD"
        self.sample_product = ""
        self.has_shipping = False
        self.response_ms = 0
        self.ssl_ok = False
        self.captcha_free = False
        self.timestamp = time.time()
        self.source = source

    def as_dict(self):
        return {k: getattr(self, k) for k in self.__slots__}


async def check_store(client, slug, source):
    r = StoreResult(slug, source)
    url = r.url
    t0 = time.perf_counter()

    try:
        resp = await client.get(url + "/products.json?limit=50", headers=HEADERS)
    except (httpx.TimeoutException, httpx.RequestError):
        r.reason = "خطأ اتصال"
        return r

    r.response_ms = int((time.perf_counter() - t0) * 1000)

    if resp.status_code != 200:
        r.reason = f"HTTP {resp.status_code}"
        return r

    headers_lower = {k.lower(): v.lower() for k, v in resp.headers.items()}
    if "cf-mitigated" in headers_lower or "cloudflare" in headers_lower.get("server", ""):
        r.reason = "محمي Cloudflare"
        return r
    r.captcha_free = True
    r.ssl_ok = True

    ct = resp.headers.get("content-type", "").lower()
    body = resp.text[:300].lower().strip()
    if "json" not in ct or body.startswith("<!doctype") or body.startswith("<html"):
        r.reason = "ليس Shopify"
        return r

    try:
        data = resp.json()
    except Exception:
        r.reason = "JSON غير صالح"
        return r

    if "password" in body:
        r.reason = "محمي بكلمة مرور"
        return r

    products = data.get("products") or []
    r.product_count = len(products)
    if r.product_count < 3:
        r.reason = f"منتجات قليلة"
        return r

    demo_markers = ["shopify t-shirt", "example product", "sample product", "demo product"]
    for p in products[:5]:
        if any(m in (p.get("title") or "").lower() for m in demo_markers):
            r.reason = "متجر demo"
            return r

    available = []
    prices = []
    for p in products:
        for v in p.get("variants", []):
            if v.get("available"):
                available.append((p, v))
                try:
                    prices.append(float(v.get("price", 0)))
                except (TypeError, ValueError):
                    pass
                break

    r.available_count = len(available)
    if not available:
        r.reason = "كل المنتجات نفدت"
        return r

    r.sample_product = available[0][0].get("title", "")[:40]

    if prices:
        r.price_min = min(prices)
        r.price_max = max(prices)
        if r.price_max > 5000 or r.price_min < 1:
            r.reason = "سعر غير معقول"
            return r

    try:
        shop = await client.get(url + "/meta.json", headers=HEADERS)
        if shop.status_code == 200:
            r.currency = shop.json().get("shop", {}).get("currency", "USD")
    except Exception:
        pass

    if r.currency not in ("USD", "EUR", "GBP", "CAD", "AUD"):
        r.reason = f"عملة غير مدعومة"
        return r

    try:
        cart = await client.get(url + "/cart.js", headers=HEADERS)
        if cart.status_code != 200:
            r.reason = "فشل السلة"
            return r

        variant_id = available[0][1]["id"]
        add = await client.post(
            url + "/cart/add.js",
            headers={**HEADERS,
                     "content-type": "application/x-www-form-urlencoded",
                     "origin": url,
                     "referer": url + "/cart"},
            data={"id": str(variant_id), "quantity": "1", "form_type": "product"})
        if add.status_code != 200:
            r.reason = "فشل الإضافة للسلة"
            return r

        try:
            ship = await client.get(
                url + "/cart/shipping_rates.json?shipping_address[country]=US"
                       "&shipping_address[province]=ME&shipping_address[zip]=04101",
                headers=HEADERS)
            if ship.status_code == 200 and ship.json().get("shipping_rates"):
                r.has_shipping = True
        except Exception:
            pass

        if not r.has_shipping:
            r.reason = "لا شحن"
            return r

        checkout = await client.get(
            url + "/checkout",
            headers={**HEADERS, "referer": url + "/cart"},
            follow_redirects=True)

        if "password" in str(checkout.url).lower():
            r.reason = "checkout محمي"
            return r

        m = re.search(
            r'paymentMethodIdentifier&quot;:&quot;([^&]+)&quot;',
            checkout.text)
        if m and m.group(1).strip():
            r.has_direct_payment = True
        else:
            r.reason = "لا دفع مباشر"
            return r
    except Exception:
        r.reason = "فشل فحص الدفع"
        return r

    if r.response_ms > 5000:
        r.reason = "بطيء"
        return r

    r.ok = True
    r.reason = "صالح"

    score = 0
    score += min(r.product_count, 20) * 2
    score += min(r.available_count, 10) * 2
    score += 20 if r.has_direct_payment else 0
    score += 10 if r.has_shipping else 0
    score += 10 if r.response_ms < 2000 else 5
    r.score = min(score, 100)
    return r


async def crawl_for_links(client, url):
    try:
        r = await client.get(url, headers=HEADERS, timeout=10.0)
        if r.status_code != 200:
            return []
        pattern = r"https?://([a-z0-9][a-z0-9\-]{2,62})\.myshopify\.com"
        matches = re.findall(pattern, r.text, re.IGNORECASE)
        own = urlparse(url).netloc.split(".")[0].lower()
        return list({m.lower() for m in matches if m.lower() != own})[:30]
    except Exception:
        return []


# ═══════════════════════════════════════════════════════════════
# المحرك
# ═══════════════════════════════════════════════════════════════

class StoreFinder:
    def __init__(self, send_callback=None, concurrency=CONCURRENCY):
        """send_callback: async function(text) → ترسل للأدمن."""
        self.concurrency = concurrency
        self.send_callback = send_callback
        self.rng = random.Random()

        self.seen = set()
        self.good = []
        self.good_urls = set()
        self.top_stores = []

        self.total_checked = 0
        self.total_good = 0
        self.by_source = Counter()
        self.fail_reasons = Counter()
        self.tg_sent = 0
        self.start_time = time.perf_counter()
        self.stop_requested = False
        self._lock = asyncio.Lock()

        self.crawl_queue = list(SEED_STORES)
        self._client = None
        self._loop = None

        self._load_existing()

    def _load_existing(self):
        if OUTPUT_TXT.exists():
            for line in OUTPUT_TXT.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.good_urls.add(line.strip())
            self.total_good = len(self.good_urls)

        if OUTPUT_JSON.exists():
            try:
                self.good = json.loads(OUTPUT_JSON.read_text(encoding="utf-8"))
                for s in self.good:
                    self.seen.add(s.get("slug", ""))
                self.top_stores = sorted(
                    self.good, key=lambda x: x.get("score", 0), reverse=True)[:3]
            except Exception:
                pass

        if SEEN_FILE.exists():
            for line in SEEN_FILE.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.seen.add(line.strip())

        log.info("store_finder: حمّل %d متجر محفوظ + %d slug مفحوص",
                 len(self.good_urls), len(self.seen))

    def _append_seen(self, slug):
        try:
            with SEEN_FILE.open("a", encoding="utf-8") as f:
                f.write(slug + "\n")
        except Exception:
            pass

    def _append_good(self, result):
        if result.url in self.good_urls:
            return False
        self.good_urls.add(result.url)
        d = result.as_dict()
        self.good.append(d)
        self.total_good += 1

        self.top_stores.append(d)
        self.top_stores = sorted(
            self.top_stores, key=lambda x: x.get("score", 0), reverse=True)[:3]

        try:
            with OUTPUT_TXT.open("a", encoding="utf-8") as f:
                f.write(result.url + "\n")
            with OUTPUT_CSV.open("a", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(d.keys()))
                if f.tell() == 0:
                    w.writeheader()
                w.writerow(d)
        except Exception:
            pass
        return True

    def _save_details(self):
        try:
            OUTPUT_JSON.write_text(
                json.dumps(self.good, indent=2, ensure_ascii=False),
                encoding="utf-8")
        except Exception:
            pass

    def _pick_source(self):
        r = self.rng.random()
        if r < 0.4:
            return "dict"
        if r < 0.8:
            return "crawl"
        return "random"

    def _next_slug(self):
        for _ in range(100):
            source = self._pick_source()
            if source == "dict":
                slug = self.rng.choice(generate_from_dictionary(self.rng))
            elif source == "crawl":
                if not self.crawl_queue:
                    if self.good:
                        for s in self.rng.sample(self.good, min(10, len(self.good))):
                            self.crawl_queue.append(urlparse(s["url"]).netloc)
                    if not self.crawl_queue:
                        source = "random"
                        slug = random_slug_syllable(self.rng)
                    else:
                        continue
                else:
                    try:
                        seed = self.crawl_queue.pop(0)
                        future = asyncio.run_coroutine_threadsafe(
                            crawl_for_links(self._client, f"https://{seed}"),
                            self._loop)
                        links = future.result(timeout=10)
                        self.crawl_queue.extend([f"{l}.myshopify.com" for l in links])
                    except Exception:
                        pass
                    if not self.crawl_queue:
                        continue
                    slug = self.crawl_queue.pop(0).split(".")[0]
            else:
                slug = self.rng.choice([random_slug_random, random_slug_syllable])(self.rng)

            slug = re.sub(r"[^a-z0-9\-]", "", slug.lower())
            if len(slug) >= 3 and slug not in self.seen:
                self.seen.add(slug)
                self._append_seen(slug)
                return slug, source

        slug = random_slug_random(self.rng)
        self.seen.add(slug)
        return slug, "random"

    async def _notify_admin(self, result):
        """يرسل المتجر الصالح للأدمن عبر callback."""
        if not self.send_callback:
            return
        msg = (
            f"✅ <b>متجر صالح جديد</b>\n\n"
            f"🔗 <code>{result.url}</code>\n"
            f"⭐ النقاط: <b>{result.score}/100</b>\n"
            f"📦 المنتجات: {result.available_count}/{result.product_count}\n"
            f"💰 السعر: ${result.price_min:.0f}-${result.price_max:.0f} {result.currency}\n"
            f"📡 المصدر: {result.source}\n"
            f"🕐 {time.strftime('%Y-%m-%d %H:%M:%S')}"
        )
        try:
            await self.send_callback(msg)
            self.tg_sent += 1
        except Exception as e:
            log.warning("store_finder: فشل إرسال تيليجرام: %s", e)

    async def worker(self, client, idx):
        while not self.stop_requested:
            try:
                slug, source = self._next_slug()
            except Exception:
                await asyncio.sleep(0.1)
                continue

            try:
                result = await check_store(client, slug, source)
            except Exception:
                continue

            self.total_checked += 1
            self.by_source[source] += 1

            if result.ok:
                async with self._lock:
                    added = self._append_good(result)
                if added:
                    log.info("store_finder: ✔ %s [%d/100]", result.url, result.score)
                    await self._notify_admin(result)

                    if MAX_GOOD_STOP and self.total_good >= MAX_GOOD_STOP:
                        log.info("store_finder: وصلت للحد الأقصى (%d)", MAX_GOOD_STOP)
                        self.stop_requested = True
                        break
            else:
                self.fail_reasons[result.reason[:40]] += 1

    async def stats_loop(self):
        """يطبع إحصائيات في اللوج كل دقيقة."""
        while not self.stop_requested:
            await asyncio.sleep(DASHBOARD_INTERVAL)
            if self.stop_requested:
                break
            elapsed = time.perf_counter() - self.start_time
            rate = self.total_checked / elapsed if elapsed > 0 else 0
            log.info(
                "store_finder: فحص=%d | صالح=%d | مرسل=%d | معدل=%.1f/s | "
                "dict=%d crawl=%d random=%d",
                self.total_checked, self.total_good, self.tg_sent, rate,
                self.by_source["dict"], self.by_source["crawl"],
                self.by_source["random"])

    async def run(self):
        limits = httpx.Limits(max_connections=self.concurrency,
                              max_keepalive_connections=self.concurrency)
        timeout = httpx.Timeout(10.0, connect=5.0)
        async with httpx.AsyncClient(limits=limits, timeout=timeout,
                                     follow_redirects=True, verify=False) as client:
            self._client = client
            self._loop = asyncio.get_running_loop()

            workers = [asyncio.create_task(self.worker(client, i))
                       for i in range(self.concurrency)]
            stats = asyncio.create_task(self.stats_loop())
            try:
                await asyncio.gather(*workers)
            except asyncio.CancelledError:
                pass
            stats.cancel()
            try:
                await stats
            except asyncio.CancelledError:
                pass

    def stop(self):
        self.stop_requested = True
        self._save_details()
        log.info("store_finder: تم الإيقاف. إجمالي %d متجر صالح", self.total_good)
