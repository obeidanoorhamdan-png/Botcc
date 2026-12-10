"""
فحص بروكسيات كامل ومستقل — تشخيص مفصّل لكل خطوة.
الاستخدام:
    python proxy_check.py 1.2.3.4:8080
    python proxy_check.py 1.2.3.4:8080 user:pass@5.6.7.8:1080
    python proxy_check.py --file proxies.txt
    python proxy_check.py --file proxies.txt --conc 50 --max-latency 5000
"""
import argparse
import asyncio
import os
import re
import sys
import time
from typing import Optional

import httpx

# ─────────────────────────── الإعدادات ───────────────────────────
CHECK_URL = os.getenv("PROXY_CHECK_URL", "https://api.ipify.org?format=json")
MAX_LATENCY = int(os.getenv("PROXY_MAX_LATENCY", "5000"))
CONC = int(os.getenv("PROXY_VALIDATE_CONC", "25"))
TIMEOUT = float(os.getenv("PROXY_TIMEOUT", "10.0"))
USER_AGENT = os.getenv("PROXY_USER_AGENT",
                       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")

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
    """IP السيرفر الحقيقي بدون بروكسي (مرة واحدة)."""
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
        except Exception as e:
            print(f"⚠️  تعذّر جلب IP الحقيقي: {type(e).__name__}", file=sys.stderr)
            _real_ip_cache = ""
        return _real_ip_cache or ""


# ─────────────────────────── التحليل ───────────────────────────
def parse(raw: str) -> Optional[dict]:
    """يحلل نص البروكسي ويرجع dict أو None."""
    raw = (raw or "").strip()
    if not raw or raw.startswith("#"):
        return None

    # دعم host:port:user:pass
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


# ─────────────────────────── الفحص ───────────────────────────
async def validate(p: dict, timeout: float = TIMEOUT) -> dict:
    """فحص كامل مع تشخيص سبب الرفض."""
    real_ip = await get_real_ip()
    t0 = time.perf_counter()

    # ── الخطوة 1: الاتصال عبر البروكسي ──
    try:
        async with httpx.AsyncClient(
            proxy=p["url"],
            timeout=timeout,
            follow_redirects=True,
            verify=False,
        ) as c:
            r = await c.get(CHECK_URL, headers={"user-agent": USER_AGENT})
    except httpx.TimeoutException:
        return {"ok": False, "error": "مهلة (timeout)"}
    except httpx.ProxyError as e:
        return {"ok": False, "error": f"خطأ بروكسي: {e}"}
    except httpx.ConnectError as e:
        return {"ok": False, "error": f"فشل الاتصال: {e}"}
    except httpx.UnsupportedProtocol:
        return {"ok": False, "error": "بروتوكول غير مدعوم (ثبّت httpx[socks])"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    latency = int((time.perf_counter() - t0) * 1000)

    # ── الخطوة 2: حالة HTTP ──
    if r.status_code != 200:
        return {"ok": False, "latency": latency,
                "error": f"HTTP {r.status_code}"}

    # ── الخطوة 3: استخراج IP ──
    try:
        ip = (r.json().get("ip") or "").strip()
    except Exception:
        ip = r.text.strip()[:45]

    if not ip or not _IP_RE.match(ip):
        return {"ok": False, "latency": latency,
                "error": f"رد غير صالح: {ip[:40]!r}"}

    # ── الخطوة 4: بروكسي شفاف؟ ──
    if real_ip and ip == real_ip:
        return {"ok": False, "latency": latency, "ip": ip,
                "error": "بروكسي شفاف (نفس IP الحقيقي)"}

    # ── الخطوة 5: السرعة ──
    if latency > MAX_LATENCY:
        return {"ok": False, "latency": latency, "ip": ip,
                "error": f"بطيء {latency}ms > {MAX_LATENCY}ms"}

    return {"ok": True, "latency": latency, "ip": ip}


async def validate_many(items: list, conc: int = CONC):
    sem = asyncio.Semaphore(max(1, conc))

    async def one(p):
        async with sem:
            return p, await validate(p)

    return await asyncio.gather(*(one(p) for p in items))


# ─────────────────────────── الإخراج ───────────────────────────
def _short(s: str, n: int = 60) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


def print_results(results):
    good, bad = [], []
    total_latency = 0
    for p, res in results:
        label = f"{p['scheme']}://{p['host']}:{p['port']}"
        if res["ok"]:
            good.append((p, res))
            total_latency += res["latency"]
            print(f"✅ {label:<40} {res['latency']:>5}ms  ip={res['ip']}")
        else:
            bad.append((p, res))
            err = _short(res.get("error", "?"), 60)
            lat = f"{res['latency']}ms" if "latency" in res else "—"
            print(f"❌ {label:<40} {lat:>7}  {err}")

    print("\n" + "═" * 70)
    print(f"المجموع: {len(results)}  |  صالح: {len(good)}  |  مرفوض: {len(bad)}")
    if good:
        avg = total_latency // len(good)
        print(f"متوسط سرعة الصالح: {avg}ms")
    print("═" * 70)

    # ملخص أسباب الرفض
    if bad:
        from collections import Counter
        reasons = Counter()
        for _, r in bad:
            e = r.get("error", "?")
            key = e.split(":")[0].split("(")[0].strip()
            reasons[key] += 1
        print("\n📊 أسباب الرفض:")
        for reason, count in reasons.most_common():
            print(f"   • {reason}: {count}")


# ─────────────────────────── CLI ───────────────────────────
def read_file(path: str):
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return [line.strip() for line in f if line.strip() and not line.startswith("#")]


async def main_async(args):
    raws = []
    if args.file:
        raws.extend(read_file(args.file))
    raws.extend(args.proxies)

    if not raws:
        print("❌ لا توجد بروكسيات. مرر بروكسي أو --file.", file=sys.stderr)
        sys.exit(1)

    parsed, invalid = [], []
    for raw in raws:
        p = parse(raw)
        if p:
            parsed.append(p)
        else:
            invalid.append(raw)

    if invalid:
        print(f"⚠️  {len(invalid)} سطر غير صالح للتحليل:")
        for x in invalid[:10]:
            print(f"   • {x[:80]}")
        print()

    if not parsed:
        print("❌ لا يوجد بروكسي صالح للفحص.", file=sys.stderr)
        sys.exit(1)

    print(f"🔍 فحص {len(parsed)} بروكسي (تزامن={args.conc}, "
          f"مهلة={args.timeout}s, حد السرعة={args.max_latency}ms)")
    real = await get_real_ip()
    print(f"🌐 IP الحقيقي (بدون بروكسي): {real or 'غير متاح'}\n")

    t0 = time.perf_counter()
    results = await validate_many(parsed, conc=args.conc)
    elapsed = time.perf_counter() - t0

    print_results(results)
    print(f"\n⏱  الوقت الكلي: {elapsed:.2f}s")


def main():
    ap = argparse.ArgumentParser(description="فحص بروكسيات كامل")
    ap.add_argument("proxies", nargs="*", help="بروكسي واحد أو أكثر")
    ap.add_argument("--file", "-f", help="ملف بروكسيات (سطر لكل بروكسي)")
    ap.add_argument("--conc", type=int, default=CONC, help="التزامن")
    ap.add_argument("--timeout", type=float, default=TIMEOUT, help="مهلة بالثواني")
    ap.add_argument("--max-latency", type=int, default=MAX_LATENCY, help="حد السرعة ms")
    args = ap.parse_args()

    global MAX_LATENCY
    MAX_LATENCY = args.max_latency

    try:
        asyncio.run(main_async(args))
    except KeyboardInterrupt:
        print("\n⏹  تم الإيقاف.")
        sys.exit(130)


if __name__ == "__main__":
    main()
