"""التحقق من صلاحية متجر Shopify قبل اعتماده."""
import os
import random
import re

import httpx

TIMEOUT = float(os.getenv("SHOP_CHECK_TIMEOUT", "20"))
MIN_PRODUCTS = int(os.getenv("SHOP_MIN_PRODUCTS", "1"))

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

DIRECT_MARKERS = ("shopify-payment-button", "dynamic-checkout",
                  "data-shopify=\"payment-button\"", "shop-pay-button")


def _norm(url):
    u = str(url).strip().rstrip("/")
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    return u


def _fail(reason):
    return {"ok": False, "reason": reason, "product_count": 0,
            "has_direct_payment": False, "price_min": 0, "price_max": 0,
            "currency": "USD", "sample_product": ""}


async def check_shop(url):
    url = _norm(url)
    h = {"user-agent": UA, "accept-language": "en-US,en;q=0.9"}
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=TIMEOUT,
                                     verify=False, headers=h) as s:
            try:
                r = await s.get(f"{url}/products.json?limit=250")
                products = (r.json() or {}).get("products") or []
            except Exception:
                return _fail("products.json غير متاح")

            if len(products) < MIN_PRODUCTS:
                return _fail(f"عدد المنتجات {len(products)} أقل من {MIN_PRODUCTS}")

            prices = []
            currency = "USD"
            for p in products:
                for v in p.get("variants") or []:
                    try:
                        prices.append(float(v.get("price") or 0))
                    except Exception:
                        pass
            if not prices:
                return _fail("لا أسعار صالحة")
            if max(prices) <= 0:
                return _fail("كل المنتجات بسعر صفر")

            try:
                cj = await s.get(f"{url}/cart.js")
                currency = (cj.json() or {}).get("currency") or "USD"
            except Exception:
                pass

            has_direct = False
            try:
                handle = (products[0].get("handle") or "").strip()
                page = await s.get(f"{url}/products/{handle}")
                low = page.text.lower()
                has_direct = any(mk in low for mk in DIRECT_MARKERS)
            except Exception:
                pass

            if not has_direct:
                return _fail("لا يوجد دفع مباشر (Shopify Payments)")

            sample = (products[0].get("title") or "")[:80]
            return {"ok": True, "reason": "ok",
                    "product_count": len(products),
                    "has_direct_payment": True,
                    "price_min": min(prices), "price_max": max(prices),
                    "currency": currency, "sample_product": sample}
    except httpx.TimeoutException:
        return _fail("مهلة الاتصال")
    except Exception as e:
        return _fail(type(e).__name__)
