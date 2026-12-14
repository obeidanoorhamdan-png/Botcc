"""التحقق العملي من متجر Shopify: منتجات ← سلة ← checkout ← دفع مباشر."""
import os

import httpx

TIMEOUT = float(os.getenv("SHOP_CHECK_TIMEOUT", "20"))
MIN_PRODUCTS = int(os.getenv("SHOP_MIN_PRODUCTS", "1"))
MIN_PRICE = float(os.getenv("SHOP_MIN_PRICE", "0.5"))

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

PAY_MARKERS = ("paymentmethodidentifier", "serialized-sessiontoken",
               "shopify-payment-button", "payment_method_identifier",
               "shopify-installments", "shop-pay-button")


def _norm(url):
    u = str(url).strip().rstrip("/")
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    return u


def _base(reason, steps, ok=False, **extra):
    d = {"ok": ok, "reason": reason, "product_count": 0,
         "has_direct_payment": False, "price_min": 0, "price_max": 0,
         "currency": "USD", "sample_product": "", "steps": list(steps)}
    d.update(extra)
    return d


async def check_shop(url):
    url = _norm(url)
    steps = []
    h = {"user-agent": UA, "accept-language": "en-US,en;q=0.9"}

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=TIMEOUT,
                                     verify=False, headers=h) as s:
            # 1) المنتجات
            try:
                r = await s.get(f"{url}/products.json?limit=250")
            except httpx.TimeoutException:
                return _base("مهلة في products.json", steps)
            except Exception as e:
                return _base(f"فشل الاتصال ({type(e).__name__})", steps)

            if r.status_code != 200:
                steps.append(f"products.json → {r.status_code}")
                return _base(f"products.json غير متاح ({r.status_code})", steps)

            try:
                products = (r.json() or {}).get("products") or []
            except Exception:
                steps.append("products.json → JSON غير صالح")
                return _base("products.json لا يرجع JSON صالحاً", steps)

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
                    if variant is None and val >= MIN_PRICE and v.get("available", True):
                        variant = v
            if not prices:
                return _base("لا أسعار صالحة", steps)
            if max(prices) < MIN_PRICE:
                return _base(f"كل الأسعار تحت {MIN_PRICE}", steps)
            if not variant:
                return _base("لا يوجد متغير متاح للشراء", steps)

            sample = (products[0].get("title") or "")[:80]

            # 2) العملة
            currency = "USD"
            try:
                cj = await s.get(f"{url}/cart.js")
                currency = (cj.json() or {}).get("currency") or "USD"
            except Exception:
                pass

            # 3) إضافة للسلة
            try:
                ar = await s.post(
                    f"{url}/cart/add.js",
                    headers={**h, "content-type": "application/x-www-form-urlencoded",
                             "x-requested-with": "XMLHttpRequest"},
                    data={"id": str(variant["id"]), "quantity": "1"})
            except Exception as e:
                return _base(f"فشل إضافة السلة ({type(e).__name__})", steps,
                             price_min=min(prices), price_max=max(prices),
                             currency=currency, sample_product=sample)

            if ar.status_code != 200:
                steps.append(f"cart/add.js → {ar.status_code}")
                return _base(f"إضافة السلة مرفوضة ({ar.status_code})", steps,
                             price_min=min(prices), price_max=max(prices),
                             currency=currency, sample_product=sample)

            steps.append("cart/add.js → 200")

            # 4) الـcheckout
            try:
                cr = await s.get(f"{url}/checkout")
            except Exception as e:
                return _base(f"فشل checkout ({type(e).__name__})", steps,
                             price_min=min(prices), price_max=max(prices),
                             currency=currency, sample_product=sample)

            steps.append(f"checkout → {cr.status_code} · {str(cr.url)}")
            if cr.status_code >= 400:
                return _base(f"checkout يرجع {cr.status_code}", steps,
                             price_min=min(prices), price_max=max(prices),
                             currency=currency, sample_product=sample)

            low = cr.text.lower()
            if "/password" in str(cr.url).lower():
                return _base("المتجر محمي بكلمة سر", steps,
                             price_min=min(prices), price_max=max(prices),
                             currency=currency, sample_product=sample)

            direct = any(mk in low for mk in PAY_MARKERS)
            steps.append(f"دفع مباشر: {'✅' if direct else '❌'}")

            if not direct:
                return _base("checkout بلا دفع مباشر (Shopify Payments)", steps,
                             price_min=min(prices), price_max=max(prices),
                             currency=currency, sample_product=sample)

            return _base("ok", steps, ok=True,
                         product_count=len(products),
                         has_direct_payment=True,
                         price_min=min(prices), price_max=max(prices),
                         currency=currency, sample_product=sample)

    except httpx.TimeoutException:
        return _base("مهلة عامة", steps)
    except Exception as e:
        return _base(type(e).__name__, steps)
