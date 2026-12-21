"""
╔══════════════════════════════════════════════════════════════════════╗
║  SHOP CHECKER v2.0 — فحص متاجر Shopify متعددة                        ║
║  • فحص متجر واحد أو متاجر متعددة                                     ║
║  • تحديد المتاجر الشغالة (100/100)                                    ║
║  • تصدير JSON + TXT + CSV                                             ║
║  • CLI احترافي                                                        ║
║  • يستخدمه scraper.py / shops_admin.py / admin_panel.py              ║
╚══════════════════════════════════════════════════════════════════════╝
"""

from __future__ import annotations

import asyncio
import csv
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

# ═══════════════════════════════════════════════════════════════════════
#  الإعدادات
# ═══════════════════════════════════════════════════════════════════════
TIMEOUT      = float(os.getenv("SHOP_CHECK_TIMEOUT", "20"))
MIN_PRODUCTS = int(os.getenv("SHOP_MIN_PRODUCTS", "1"))
MIN_PRICE    = float(os.getenv("SHOP_MIN_PRICE", "0.5"))
VERIFY_SSL   = os.getenv("SHOPIFY_VERIFY_SSL", "false").lower() == "true"
MAX_CONCURRENT = int(os.getenv("SHOP_MAX_CONCURRENT", "10"))

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

PAY_MARKERS = (
    "paymentmethodidentifier", "serialized-sessiontoken",
    "shopify-payment-button", "payment_method_identifier",
    "shopify-installments", "shop-pay-button",
    "directpaymentgateway", "shopify_payments",
)


# ═══════════════════════════════════════════════════════════════════════
#  Helpers
# ═══════════════════════════════════════════════════════════════════════
def _norm(url: str) -> str:
    u = str(url).strip().rstrip("/")
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    return u


def _json_or_text(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:
        return resp.text


def _base(reason: str, steps: List[str], ok: bool = False, **extra) -> Dict[str, Any]:
    d = {
        "ok": ok,
        "reason": reason,
        "product_count": 0,
        "has_direct_payment": False,
        "has_direct_payment_gateway": False,
        "has_pmi": False,
        "has_session_token": False,
        "has_stable_id": False,
        "price_min": 0,
        "price_max": 0,
        "currency": "USD",
        "sample_product": "",
        "steps": list(steps),
        "gateway_gid": "",
        "gateway_name": "",
    }
    d.update(extra)
    return d


# ═══════════════════════════════════════════════════════════════════════
#  Token Extraction
# ═══════════════════════════════════════════════════════════════════════
def _extract_tokens(html_body: str) -> Dict[str, Optional[str]]:
    body = html_body

    session_token = None
    for pat in (
        r'name="serialized-sessionToken"\s+content="&quot;([^"]+)&quot;"',
        r'"serialized-sessionToken"\s*:\s*"([^"]+)"',
        r'name="serialized-sessionToken"\s+content="([^"]+)"',
    ):
        m = re.search(pat, body)
        if m:
            session_token = m.group(1)
            break

    def pick(key: str) -> Optional[str]:
        for pat in (
            rf'{key}&quot;:&quot;([^&]+)&quot;',
            rf'"{key}"\s*:\s*"([^"]+)"',
            rf'{key}":\s*"([^"]+)"',
        ):
            mm = re.search(pat, body)
            if mm:
                return mm.group(1)
        return None

    pmi = pick("paymentMethodIdentifier")
    stable_id = pick("stableId")
    queue_token = pick("queueToken")

    gateway_gid, gateway_name = extract_direct_payment_gateway(body)
    if not pmi and gateway_gid:
        pmi = gateway_gid

    return {
        "session_token": session_token,
        "stable_id": stable_id,
        "queue_token": queue_token,
        "pmi": pmi,
        "gateway_gid": gateway_gid,
        "gateway_name": gateway_name,
    }


def extract_direct_payment_gateway(html: str) -> Tuple[Optional[str], Optional[str]]:
    m = re.search(
        r'gid://shopify/DirectPaymentGateway/(\d+)[^}]{0,200}?name&quot;:&quot;([^&]+)&quot;',
        html,
    )
    if m:
        return f"gid://shopify/DirectPaymentGateway/{m.group(1)}", m.group(2)
    m = re.search(
        r'gid://shopify/DirectPaymentGateway/(\d+)[^}]{0,200}?"name"\s*:\s*"([^"]+)"',
        html,
    )
    if m:
        return f"gid://shopify/DirectPaymentGateway/{m.group(1)}", m.group(2)
    m = re.search(r'gid://shopify/DirectPaymentGateway/(\d+)', html)
    if m:
        return f"gid://shopify/DirectPaymentGateway/{m.group(1)}", "shopify_payments"
    return None, None


# ═══════════════════════════════════════════════════════════════════════
#  فحص متجر واحد
# ═══════════════════════════════════════════════════════════════════════
async def check_shop(url: str) -> Dict[str, Any]:
    """فحص متجر واحد — يعيد dict"""
    url = _norm(url)
    steps: List[str] = []
    h = {"user-agent": UA, "accept-language": "en-US,en;q=0.9"}

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=TIMEOUT,
            verify=VERIFY_SSL,
            headers=h,
        ) as s:
            # 1) products.json
            try:
                r = await s.get(f"{url}/products.json?limit=250")
            except httpx.TimeoutException:
                return _base("مهلة في products.json", steps)
            except Exception as e:
                return _base(f"فشل الاتصال ({type(e).__name__})", steps)

            if r.status_code != 200:
                steps.append(f"products.json → {r.status_code}")
                return _base(f"products.json غير متاح ({r.status_code})", steps)

            data = _json_or_text(r)
            if not isinstance(data, dict):
                steps.append("products.json → JSON غير صالح")
                return _base("products.json لا يرجع JSON صالحاً", steps)

            products = data.get("products") or []
            steps.append(f"products.json → 200 · {len(products)} منتج")
            if len(products) < MIN_PRODUCTS:
                return _base(f"منتجات غير كافية ({len(products)}/{MIN_PRODUCTS})", steps)

            variant, prices = None, []
            for p in products:
                for v in p.get("variants") or []:
                    try:
                        val = float(v.get("price") or 0)
                    except Exception:
                        continue
                    prices.append(val)
                    if (variant is None and val >= MIN_PRICE
                            and v.get("available", True)):
                        variant = v

            if not prices:
                return _base("لا أسعار صالحة", steps)
            if max(prices) < MIN_PRICE:
                return _base(f"كل الأسعار تحت {MIN_PRICE}", steps)
            if not variant:
                return _base("لا يوجد متغير متاح للشراء", steps)

            sample = (products[0].get("title") or "")[:80]

            # 2) currency
            currency = "USD"
            try:
                cj = await s.get(f"{url}/cart.js")
                cdata = _json_or_text(cj)
                if isinstance(cdata, dict):
                    currency = cdata.get("currency") or "USD"
            except Exception:
                pass

            # 3) cart/add.js
            try:
                ar = await s.post(
                    f"{url}/cart/add.js",
                    headers={
                        **h,
                        "content-type": "application/x-www-form-urlencoded",
                        "x-requested-with": "XMLHttpRequest",
                    },
                    data={"id": str(variant["id"]), "quantity": "1"},
                )
            except Exception as e:
                return _base(
                    f"فشل إضافة السلة ({type(e).__name__})", steps,
                    price_min=min(prices), price_max=max(prices),
                    currency=currency, sample_product=sample,
                )

            if ar.status_code != 200:
                steps.append(f"cart/add.js → {ar.status_code}")
                return _base(
                    f"إضافة السلة مرفوضة ({ar.status_code})", steps,
                    price_min=min(prices), price_max=max(prices),
                    currency=currency, sample_product=sample,
                )

            steps.append("cart/add.js → 200")

            # 4) checkout
            try:
                cr = await s.get(f"{url}/checkout")
            except Exception as e:
                return _base(
                    f"فشل checkout ({type(e).__name__})", steps,
                    price_min=min(prices), price_max=max(prices),
                    currency=currency, sample_product=sample,
                )

            steps.append(f"checkout → {cr.status_code} · {cr.url}")
            if cr.status_code >= 400:
                return _base(
                    f"checkout يرجع {cr.status_code}", steps,
                    price_min=min(prices), price_max=max(prices),
                    currency=currency, sample_product=sample,
                )

            if "/password" in str(cr.url).lower():
                return _base(
                    "المتجر محمي بكلمة سر", steps,
                    price_min=min(prices), price_max=max(prices),
                    currency=currency, sample_product=sample,
                )

            low = cr.text.lower()
            direct = any(mk in low for mk in PAY_MARKERS)
            steps.append(f"دفع مباشر: {'✅' if direct else '❌'}")

            if not direct:
                return _base(
                    "checkout بلا دفع مباشر (Shopify Payments)", steps,
                    price_min=min(prices), price_max=max(prices),
                    currency=currency, sample_product=sample,
                )

            tokens = _extract_tokens(cr.text)
            has_pmi = bool(tokens["pmi"])
            has_session = bool(tokens["session_token"])
            has_stable = bool(tokens["stable_id"])
            has_gateway = bool(tokens["gateway_gid"])

            steps.append(f"pmi: {'✅' if has_pmi else '❌'}")
            steps.append(f"session_token: {'✅' if has_session else '❌'}")
            steps.append(f"stable_id: {'✅' if has_stable else '❌'}")
            if has_gateway:
                steps.append(f"gateway: {tokens['gateway_gid'][:40]}")

            if not has_pmi:
                return _base(
                    "No paymentMethodIdentifier & no DirectPaymentGateway",
                    steps,
                    price_min=min(prices), price_max=max(prices),
                    currency=currency, sample_product=sample,
                    has_direct_payment=True,
                    has_direct_payment_gateway=has_gateway,
                    has_pmi=False,
                    has_session_token=has_session,
                    has_stable_id=has_stable,
                )

            if not has_session:
                return _base(
                    "No session_token (JS-only checkout)",
                    steps,
                    price_min=min(prices), price_max=max(prices),
                    currency=currency, sample_product=sample,
                    has_direct_payment=True,
                    has_direct_payment_gateway=has_gateway,
                    has_pmi=True,
                    has_session_token=False,
                    has_stable_id=has_stable,
                )

            if not has_stable:
                return _base(
                    "No stable_id (GraphQL will fail)",
                    steps,
                    price_min=min(prices), price_max=max(prices),
                    currency=currency, sample_product=sample,
                    has_direct_payment=True,
                    has_direct_payment_gateway=has_gateway,
                    has_pmi=True,
                    has_session_token=True,
                    has_stable_id=False,
                )

            return _base(
                "ok", steps, ok=True,
                product_count=len(products),
                has_direct_payment=True,
                has_direct_payment_gateway=has_gateway,
                has_pmi=True,
                has_session_token=True,
                has_stable_id=True,
                price_min=min(prices), price_max=max(prices),
                currency=currency, sample_product=sample,
                gateway_gid=tokens["gateway_gid"] or "",
                gateway_name=tokens["gateway_name"] or "",
            )

    except httpx.TimeoutException:
        return _base("مهلة عامة", steps)
    except Exception as e:
        return _base(type(e).__name__, steps)


# alias للتوافق
async def check_store(url: str) -> Dict[str, Any]:
    return await check_shop(url)


# ═══════════════════════════════════════════════════════════════════════
#  ✨ جديد: فحص متاجر متعددة
# ═══════════════════════════════════════════════════════════════════════
def _load_sites(path: str) -> List[str]:
    """تحميل قائمة متاجر من ملف"""
    if not os.path.exists(path):
        return []
    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        lines = [line.strip() for line in f if line.strip()]
    return [l for l in lines if not l.startswith('#')]


def _save_results(results: List[Dict], output_dir: str = None):
    """حفظ النتائج (JSON + TXT + CSV)"""
    if output_dir is None:
        output_dir = os.getcwd()

    os.makedirs(output_dir, exist_ok=True)

    working = [r for r in results if r.get("ok")]
    failed = [r for r in results if not r.get("ok")]

    # 1) working_sites.txt
    working_path = os.path.join(output_dir, "working_sites.txt")
    with open(working_path, 'w', encoding='utf-8') as f:
        for r in working:
            f.write(f"{r['site']}\n")

    # 2) failed_sites.txt
    failed_path = os.path.join(output_dir, "failed_sites.txt")
    with open(failed_path, 'w', encoding='utf-8') as f:
        for r in failed:
            reasons = " | ".join(r.get("reasons", [])[:3])
            f.write(f"{r['site']} → {reasons}\n")

    # 3) report.json
    report_path = os.path.join(output_dir, "site_check_report.json")
    with open(report_path, 'w', encoding='utf-8') as f:
        json.dump({
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "total": len(results),
            "working": len(working),
            "failed": len(failed),
            "results": results,
        }, f, indent=2, ensure_ascii=False)

    # 4) report.csv (جديد)
    csv_path = os.path.join(output_dir, "site_check_report.csv")
    with open(csv_path, 'w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f)
        writer.writerow([
            "site", "ok", "score", "product_count",
            "price_min", "price_max", "currency",
            "has_pmi", "has_session_token", "has_stable_id",
            "reason", "elapsed",
        ])
        for r in results:
            writer.writerow([
                r.get("site", ""),
                r.get("ok", False),
                r.get("score", 0),
                r.get("product_count", 0),
                r.get("price_min", 0),
                r.get("price_max", 0),
                r.get("currency", ""),
                r.get("has_pmi", False),
                r.get("has_session_token", False),
                r.get("has_stable_id", False),
                r.get("reason", ""),
                r.get("elapsed", 0),
            ])

    return working, failed, output_dir


def _calculate_score(result: Dict) -> int:
    """حساب النقاط (0-100)"""
    score = 0
    if result.get("product_count", 0) > 0:
        score += 20
    if result.get("has_direct_payment"):
        score += 15
    if result.get("has_pmi"):
        score += 20
    if result.get("has_session_token"):
        score += 20
    if result.get("has_stable_id"):
        score += 15
    if result.get("currency"):
        score += 5
    if result.get("gateway_gid"):
        score += 5
    return min(score, 100)


async def check_sites(sites: List[str], max_concurrent: int = MAX_CONCURRENT, verbose: bool = True) -> List[Dict]:
    """فحص متاجر متعددة بالتوازي"""
    semaphore = asyncio.Semaphore(max_concurrent)
    results = []

    async def worker(site: str):
        async with semaphore:
            t0 = time.time()
            r = await check_shop(site)
            elapsed = round(time.time() - t0, 2)

            result = {
                "site": _norm(site),
                "ok": r.get("ok", False),
                "score": _calculate_score(r),
                "reasons": r.get("steps", []) if not r.get("ok") else [],
                "reason": r.get("reason", ""),
                "product_count": r.get("product_count", 0),
                "has_direct_payment": r.get("has_direct_payment", False),
                "has_direct_payment_gateway": r.get("has_direct_payment_gateway", False),
                "has_pmi": r.get("has_pmi", False),
                "has_session_token": r.get("has_session_token", False),
                "has_stable_id": r.get("has_stable_id", False),
                "price_min": r.get("price_min", 0),
                "price_max": r.get("price_max", 0),
                "currency": r.get("currency", "USD"),
                "sample_product": r.get("sample_product", ""),
                "gateway_gid": r.get("gateway_gid", ""),
                "gateway_name": r.get("gateway_name", ""),
                "elapsed": elapsed,
                "steps": r.get("steps", []),
            }
            results.append(result)

            if verbose:
                status = "✅" if result["ok"] else "❌"
                score = result["score"]
                reason = result["reason"][:40] if not result["ok"] else "OK"
                print(f"{status} [{score:3d}/100] {site[:55]:55s} ({elapsed:.1f}s) {reason}")

            return result

    await asyncio.gather(*[worker(s) for s in sites])
    return results


# ═══════════════════════════════════════════════════════════════════════
#  CLI احترافي
# ═══════════════════════════════════════════════════════════════════════
async def cli_single():
    """فحص متجر واحد"""
    site = input("\nرابط المتجر: ").strip()
    if not site:
        print("❌ رابط فارغ")
        return

    print(f"\n🔍 فحص: {site}")
    print("=" * 60)

    t0 = time.time()
    result = await check_shop(site)
    elapsed = round(time.time() - t0, 2)

    result["elapsed"] = elapsed
    result["score"] = _calculate_score(result)

    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"\n⏱️ الوقت: {elapsed}s")


async def cli_mass():
    """فحص متاجر متعددة"""
    print("\n📋 فحص متاجر متعددة")
    print("=" * 60)

    mode = input("1. من ملف\n2. لصق مباشر\nاختر (1-2): ").strip()

    sites = []
    if mode == '1':
        path = input("مسار الملف: ").strip() or "sites.txt"
        sites = _load_sites(path)
    else:
        print("الصق المتاجر (سطر لكل متجر). اضغط Enter مرتين للانتهاء:")
        buf = []
        while True:
            try:
                line = input().strip()
            except EOFError:
                break
            if not line and buf and buf[-1] == "":
                buf.pop()
                break
            buf.append(line)
        sites = [s.strip() for s in buf if s.strip()]

    if not sites:
        print("❌ لا توجد متاجر")
        return

    print(f"\n📊 فحص {len(sites)} متجر...")
    print(f"⚡ {MAX_CONCURRENT} متاجر في نفس الوقت")
    print("=" * 60)

    results = await check_sites(sites)

    results.sort(key=lambda x: (-x["score"], x["elapsed"]))

    print("\n" + "=" * 60)
    print("📊 أفضل 10 متاجر:")
    print("=" * 60)
    for i, r in enumerate(results[:10], 1):
        status = "✅" if r["ok"] else "❌"
        print(f"{i:2d}. {status} [{r['score']:3d}/100] {r['site']}")
        if r["sample_product"]:
            print(f"     💰 {r['price_min']:.2f}-{r['price_max']:.2f} {r['currency']} - {r['sample_product'][:50]}")

    working, failed, output_dir = _save_results(results)

    print("\n" + "=" * 60)
    print("📁 الملفات:")
    print(f"   ✅ working_sites.txt: {len(working)} متجر")
    print(f"   ❌ failed_sites.txt: {len(failed)} متجر")
    print(f"   📊 site_check_report.json")
    print(f"   📊 site_check_report.csv")
    print(f"   📂 المجلد: {output_dir}")
    print("=" * 60)


async def cli_stats():
    """إحصائيات من آخر تقرير"""
    report_path = "site_check_report.json"
    if not os.path.exists(report_path):
        print("❌ لا يوجد تقرير سابق")
        return

    with open(report_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    print("\n" + "=" * 60)
    print("📊 إحصائيات آخر تقرير")
    print("=" * 60)
    print(f"  📅 التاريخ: {data.get('generated_at', 'N/A')}")
    print(f"  📊 المجموع: {data.get('total', 0)}")
    print(f"  ✅ شغالة: {data.get('working', 0)}")
    print(f"  ❌ فاشلة: {data.get('failed', 0)}")
    print(f"  📈 النسبة: {data.get('working', 0) / max(data.get('total', 1), 1) * 100:.1f}%")


async def cli_menu():
    """القائمة الرئيسية"""
    while True:
        print("\n" + "=" * 60)
        print("🛍️  SHOP CHECKER v2.0")
        print("=" * 60)
        print("1. فحص متجر واحد")
        print("2. فحص متاجر متعددة")
        print("3. إحصائيات آخر تقرير")
        print("4. خروج")
        print("=" * 60)

        choice = input("اختر (1-4): ").strip()

        if choice == '1':
            await cli_single()
        elif choice == '2':
            await cli_mass()
        elif choice == '3':
            await cli_stats()
        elif choice == '4':
            print("👋 مع السلامة")
            break
        else:
            print("❌ اختيار غير صحيح")


# ═══════════════════════════════════════════════════════════════════════
#  Main
# ═══════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    if len(sys.argv) > 1:
        # وضع CLI سريع
        if sys.argv[1] == "--single" and len(sys.argv) > 2:
            asyncio.run(check_shop(sys.argv[2]))
        elif sys.argv[1] == "--mass" and len(sys.argv) > 2:
            sites = _load_sites(sys.argv[2])
            if sites:
                results = asyncio.run(check_sites(sites))
                _save_results(results)
        elif sys.argv[1] == "--stats":
            asyncio.run(cli_stats())
        else:
            print("Usage:")
            print("  python shop_checker.py              # القائمة")
            print("  python shop_checker.py --single URL # فحص متجر واحد")
            print("  python shop_checker.py --mass FILE  # فحص متاجر متعددة")
            print("  python shop_checker.py --stats      # إحصائيات")
    else:
        asyncio.run(cli_menu())
