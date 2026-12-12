"""store_finder.py — أداة صيد متاجر Shopify، تعمل كخدمة داخل البوت.
توليد عشوائي بحت + فحص تفصيلي + حفظ تلقائي + إرسال للأدمن.
"""
import asyncio
import json
import logging
import random
import re
import string
import time
from pathlib import Path

import httpx

log = logging.getLogger("store_finder")

OUTPUT_FILE = Path("active_stores.txt")
DETAIL_FILE = Path("active_stores_details.json")
STATE_FILE = Path("scan_state.json")
SEEN_FILE = Path("seen_slugs.txt")

CONCURRENCY = 30

# ═══════════════════════════════════════════════════════════════
# مولّد الأسماء العشوائية — حروف وأرقام فقط
# ═══════════════════════════════════════════════════════════════

LETTERS = string.ascii_lowercase
DIGITS = string.digits
ALPHABET = LETTERS + DIGITS
CONSONANTS = "bcdfghjklmnpqrstvwxyz"
VOWELS = "aeiou"


def random_brand(rng: random.Random) -> str:
    style = rng.choice([
        "pure_random", "pure_random", "pure_random",
        "consonant_vowel", "consonant_vowel",
        "random_digits", "random_digits",
        "mixed_pattern",
    ])

    if style == "pure_random":
        length = rng.randint(5, 8)
        return "".join(rng.choice(ALPHABET) for _ in range(length))

    if style == "consonant_vowel":
        length = rng.randint(4, 6)
        chars = []
        use_consonant = rng.choice([True, False])
        for _ in range(length):
            chars.append(rng.choice(CONSONANTS if use_consonant else VOWELS))
            use_consonant = not use_consonant
        if rng.random() < 0.3:
            chars.append(rng.choice(DIGITS))
        return "".join(chars)

    if style == "random_digits":
        length = rng.randint(4, 7)
        return "".join(rng.choice(ALPHABET) for _ in range(length)) + str(rng.randint(1, 999))

    parts = []
    for _ in range(rng.randint(2, 3)):
        parts.append(rng.choice(CONSONANTS))
        parts.append(rng.choice(VOWELS))
        if rng.random() < 0.5:
            parts.append(rng.choice(CONSONANTS))
    if rng.random() < 0.4:
        parts.append(str(rng.randint(1, 99)))
    return "".join(parts)


def generate_slug(rng: random.Random) -> str:
    brand = random_brand(rng)
    if rng.random() < 0.4:
        brand += str(rng.randint(1, 9999))
    brand = re.sub(r"[^a-z0-9]", "", brand.lower())
    if len(brand) < 4:
        brand = brand + str(rng.randint(10, 999))
    return brand


# ═══════════════════════════════════════════════════════════════
# فاحص المتاجر
# ═══════════════════════════════════════════════════════════════

STORE_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "accept-language": "en-US,en;q=0.9",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}


class StoreResult:
    __slots__ = ("slug", "url", "ok", "reason", "product_count",
                 "available_count", "has_direct_payment", "price_range",
                 "sample_product", "timestamp")

    def __init__(self, slug: str):
        self.slug = slug
        self.url = f"https://{slug}.myshopify.com"
        self.ok = False
        self.reason = ""
        self.product_count = 0
        self.available_count = 0
        self.has_direct_payment = False
        self.price_range = (0, 0)
        self.sample_product = ""
        self.timestamp = time.time()

    def as_dict(self) -> dict:
        return {
            "slug": self.slug,
            "url": self.url,
            "ok": self.ok,
            "reason": self.reason,
            "product_count": self.product_count,
            "available_count": self.available_count,
            "has_direct_payment": self.has_direct_payment,
            "price_range": self.price_range,
            "sample_product": self.sample_product,
            "timestamp": self.timestamp,
        }


async def check_store(client: httpx.AsyncClient, slug: str) -> StoreResult:
    r = StoreResult(slug)
    url = r.url

    # 1) /products.json
    try:
        resp = await client.get(url + "/products.json?limit=20",
                                headers=STORE_HEADERS)
    except httpx.TimeoutException:
        r.reason = "انتهت المهلة"
        return r
    except httpx.RequestError:
        r.reason = "خطأ اتصال"
        return r

    if resp.status_code != 200:
        r.reason = f"HTTP {resp.status_code}"
        return r

    ct = resp.headers.get("content-type", "").lower()
    body = resp.text[:300].lower().strip()
    if "json" not in ct or body.startswith("<!doctype") or body.startswith("<html"):
        r.reason = "ليس Shopify (HTML بدل JSON)"
        return r

    try:
        data = resp.json()
    except Exception:
        r.reason = "JSON غير صالح"
        return r

    products = data.get("products") or []
    r.product_count = len(products)
    if not products:
        r.reason = "لا منتجات"
        return r

    # 2) منتجات متوفرة
    available = []
    prices = []
    for p in products:
        for v in p.get("variants", []):
            if v.get("available"):
                available.append(p)
                try:
                    prices.append(float(v.get("price", 0)))
                except (TypeError, ValueError):
                    pass
                break

    r.available_count = len(available)
    if not available:
        r.reason = "كل المنتجات نفدت"
        return r

    r.sample_product = available[0].get("title", "")[:40]
    if prices:
        r.price_range = (min(prices), max(prices))

    # 3) الدفع المباشر
    try:
        cart = await client.get(url + "/cart.js", headers=STORE_HEADERS)
        if cart.status_code != 200:
            r.reason = f"فشل جلب السلة: HTTP {cart.status_code}"
            return r

        variant_id = available[0]["variants"][0]["id"]
        add = await client.post(
            url + "/cart/add.js",
            headers={**STORE_HEADERS,
                     "content-type": "application/x-www-form-urlencoded",
                     "origin": url,
                     "referer": url + "/cart"},
            data={"id": str(variant_id), "quantity": "1",
                  "form_type": "product"})
        if add.status_code != 200:
            r.reason = f"فشل الإضافة للسلة: HTTP {add.status_code}"
            return r

        checkout = await client.get(
            url + "/checkout",
            headers={**STORE_HEADERS, "referer": url + "/cart"},
            follow_redirects=True)

        m = re.search(
            r'paymentMethodIdentifier&quot;:&quot;([^&]+)&quot;',
            checkout.text)
        if m and m.group(1).strip():
            r.has_direct_payment = True
        else:
            r.reason = "لا يدعم الدفع المباشر"
            return r
    except Exception as e:
        r.reason = f"فشل فحص الدفع: {type(e).__name__}"
        return r

    r.ok = True
    r.reason = "متجر صالح للفحص"
    return r


# ═══════════════════════════════════════════════════════════════
# المحرك — خدمة داخل البوت
# ═══════════════════════════════════════════════════════════════

class StoreFinder:
    def __init__(self, send_callback=None, concurrency: int = CONCURRENCY):
        """send_callback: async function(text) → يرسل للأدمن."""
        self.concurrency = concurrency
        self.send_callback = send_callback

        self.rng = random.Random()
        self.seen: set[str] = set()
        self.good_stores: list[dict] = []
        self.good_urls: set[str] = set()

        self.total_generated = 0
        self.total_checked = 0
        self.total_good = 0
        self.tg_sent = 0

        self.start_time = time.perf_counter()
        self.stop_requested = False
        self._lock = asyncio.Lock()

        self._load_existing()

    def _load_existing(self):
        if OUTPUT_FILE.exists():
            for line in OUTPUT_FILE.read_text(encoding="utf-8").splitlines():
                url = line.strip()
                if url:
                    self.good_urls.add(url)
            self.total_good = len(self.good_urls)

        if DETAIL_FILE.exists():
            try:
                self.good_stores = json.loads(
                    DETAIL_FILE.read_text(encoding="utf-8"))
                for s in self.good_stores:
                    self.seen.add(s.get("slug", ""))
            except Exception:
                self.good_stores = []

        if SEEN_FILE.exists():
            for line in SEEN_FILE.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.seen.add(line.strip())

        if STATE_FILE.exists():
            try:
                st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                self.total_generated = st.get("total_generated", 0)
                self.total_checked = st.get("total_checked", 0)
            except Exception:
                pass

        log.info("store_finder: حمّل %d متجر + %d slug مفحوص",
                 len(self.good_urls), len(self.seen))

    def _save_state(self):
        st = {
            "total_generated": self.total_generated,
            "total_checked": self.total_checked,
            "total_good": self.total_good,
            "elapsed": round(time.perf_counter() - self.start_time, 1),
        }
        try:
            STATE_FILE.write_text(
                json.dumps(st, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _append_seen(self, slug: str):
        try:
            with SEEN_FILE.open("a", encoding="utf-8") as f:
                f.write(slug + "\n")
        except Exception:
            pass

    def _append_good(self, result: StoreResult) -> bool:
        if result.url in self.good_urls:
            return False
        self.good_urls.add(result.url)
        self.good_stores.append(result.as_dict())
        self.total_good += 1
        try:
            with OUTPUT_FILE.open("a", encoding="utf-8") as f:
                f.write(result.url + "\n")
        except Exception:
            pass
        return True

    def _save_details(self):
        try:
            DETAIL_FILE.write_text(
                json.dumps(self.good_stores, indent=2, ensure_ascii=False),
                encoding="utf-8")
        except Exception:
            pass

    def _generate_unique(self) -> str:
        for _ in range(50):
            s = generate_slug(self.rng)
            if s not in self.seen:
                self.seen.add(s)
                self._append_seen(s)
                self.total_generated += 1
                return s
        s = generate_slug(self.rng) + str(self.rng.randint(10000, 99999))
        self.seen.add(s)
        self._append_seen(s)
        self.total_generated += 1
        return s

    async def _notify_admin(self, result: StoreResult):
        """يرسل المتجر الصالح للأدمن."""
        if not self.send_callback:
            return
        msg = (
            f"✅ <b>متجر صالح جديد</b>\n\n"
            f"🔗 <code>{result.url}</code>\n"
            f"📦 المنتجات: {result.available_count}/{result.product_count}\n"
            f"💰 السعر: ${result.price_range[0]:.0f}-${result.price_range[1]:.0f}\n"
            f"📝 {result.sample_product}\n"
            f"🕐 {time.strftime('%Y-%m-%d %H:%M:%S')}"
        )
        try:
            await self.send_callback(msg)
            self.tg_sent += 1
        except Exception as e:
            log.warning("store_finder: فشل إرسال: %s", e)

    async def worker(self, client: httpx.AsyncClient):
        while not self.stop_requested:
            slug = self._generate_unique()

            try:
                result = await check_store(client, slug)
            except Exception:
                continue

            self.total_checked += 1

            if result.ok:
                async with self._lock:
                    added = self._append_good(result)
                if added:
                    log.info("store_finder: ✔ %s | %d/%d منتج",
                             result.url, result.available_count, result.product_count)
                    await self._notify_admin(result)
            else:
                if self.total_checked % 100 == 0:
                    log.info("store_finder: فحص=%d | صالح=%d | مرسل=%d",
                             self.total_checked, self.total_good, self.tg_sent)

            if self.total_checked % 100 == 0:
                self._save_state()

    async def run(self):
        """حلقة لا نهائية: 30 مهمة متوازية."""
        limits = httpx.Limits(max_connections=self.concurrency,
                              max_keepalive_connections=self.concurrency)
        timeout = httpx.Timeout(8.0, connect=4.0)

        log.info("store_finder: بدء %d مهمة متوازية", self.concurrency)

        async with httpx.AsyncClient(limits=limits, timeout=timeout,
                                     follow_redirects=True, verify=False) as client:
            workers = [asyncio.create_task(self.worker(client))
                       for _ in range(self.concurrency)]
            try:
                await asyncio.gather(*workers)
            except asyncio.CancelledError:
                self.stop_requested = True
                for w in workers:
                    w.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
                raise
            finally:
                self._save_details()
                self._save_state()

    def stop(self):
        self.stop_requested = True
        self._save_details()
        self._save_state()
        log.info("store_finder: تم الإيقاف. إجمالي %d متجر", self.total_good)

    def stats(self) -> str:
        elapsed = time.perf_counter() - self.start_time
        rate = self.total_checked / elapsed if elapsed > 0 else 0
        return (f"فحص: {self.total_checked} | صالح: {self.total_good} | "
                f"مرسل: {self.tg_sent} | معدل: {rate:.1f}/s")
