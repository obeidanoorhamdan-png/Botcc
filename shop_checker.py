"""shop_checker.py — فحص متاجر Shopify (نسخة مُصححة)."""
import logging
import re

import httpx

log = logging.getLogger("shop_checker")

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# ✅ علامات وجود بوابة دفع في /checkout
PAYMENT_MARKERS = [
    r'name="checkout\[payment_method\]',
    r'stripe\.com',
    r'js\.stripe\.com',
    r'paypal\.com',
    r'checkout\.shopify\.com',
    r'data-payment-method',
    r'paymentMethodIdentifier',
    r'payment-method',
]


async def check_shop(url: str) -> dict:
    result = {
        "ok": False, "product_count": 0, "has_direct_payment": False,
        "price_min": 0, "price_max": 0, "currency": "USD",
        "sample_product": "", "reason": "",
    }
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    base = url.rstrip("/")

    try:
        async with httpx.AsyncClient(timeout=30, verify=False,
                                     follow_redirects=True) as c:
            # 1) /products.json
            try:
                r = await c.get(f"{base}/products.json?limit=50",
                                headers={"user-agent": USER_AGENT})
            except Exception as e:
                result["reason"] = f"فشل الاتصال: {type(e).__name__}"
                return result

            if r.status_code != 200:
                result["reason"] = f"HTTP {r.status_code}"
                return result

            ct = r.headers.get("content-type", "").lower()
            body = r.text[:300].lower().strip()
            if "json" not in ct or body.startswith("<!doctype") or body.startswith("<html"):
                result["reason"] = "ليس Shopify (HTML بدل JSON)"
                return result

            try:
                data = r.json()
            except Exception:
                result["reason"] = "JSON غير صالح"
                return result

            products = data.get("products") or []
            result["product_count"] = len(products)
            if len(products) < 3:
                result["reason"] = f"منتجات قليلة ({len(products)})"
                return result

            # demo markers
            demo = ["shopify t-shirt", "example product", "sample product", "demo product"]
            for p in products[:5]:
                t = (p.get("title") or "").lower()
                if any(m in t for m in demo):
                    result["reason"] = "متجر demo"
                    return result

            # 2) منتجات متوفرة + أسعار
            available = []
            prices = []
            for p in products:
                for v in p.get("variants", []):
                    # ✅ إذا available غير موجود → افترض متوفر
                    if v.get("available", True):
                        available.append((p, v))
                        try:
                            prices.append(float(v.get("price", 0)))
                        except (TypeError, ValueError):
                            pass
                        break

            if not available:
                result["reason"] = "كل المنتجات نفدت"
                return result

            result["sample_product"] = (available[0][0].get("title") or "")[:40]
            if prices:
                result["price_min"] = min(prices)
                result["price_max"] = max(prices)
                if result["price_max"] > 5000 or result["price_min"] < 1:
                    result["reason"] = "سعر غير معقول"
                    return result

            # 3) عملة
            try:
                sr = await c.get(f"{base}/meta.json",
                                 headers={"user-agent": USER_AGENT})
                if sr.status_code == 200:
                    result["currency"] = (sr.json().get("shop") or {}).get("currency", "USD")
            except Exception:
                pass

            # 4) إضافة للسلة + checkout
            payment_ok = False
            try:
                variant_id = available[0][1]["id"]
                add = await c.post(
                    f"{base}/cart/add.js",
                    headers={"user-agent": USER_AGENT,
                             "content-type": "application/x-www-form-urlencoded",
                             "origin": base,
                             "referer": f"{base}/cart"},
                    data={"id": str(variant_id), "quantity": "1",
                          "form_type": "product"})
                if add.status_code != 200:
                    result["reason"] = f"فشل الإضافة للسلة: HTTP {add.status_code}"
                    return result

                checkout = await c.get(f"{base}/checkout",
                                       headers={"user-agent": USER_AGENT,
                                                "referer": f"{base}/cart"},
                                       follow_redirects=True)
                checkout_text = checkout.text

                # ✅ فحص علامات الدفع (أوسع من paymentMethodIdentifier)
                for marker in PAYMENT_MARKERS:
                    if re.search(marker, checkout_text, re.IGNORECASE):
                        payment_ok = True
                        break

                # ✅ فحص إضافي: إذا checkout URL يحتوي على /checkouts/ → Shopify
                if not payment_ok and "/checkouts/" in str(checkout.url).lower():
                    payment_ok = True

            except Exception as e:
                result["reason"] = f"فشل فحص الدفع: {type(e).__name__}"
                return result

            if not payment_ok:
                result["reason"] = "لا يدعم الدفع المباشر"
                return result

            result["has_direct_payment"] = True
            result["ok"] = True
            result["reason"] = "متجر صالح"
            return result

    except Exception as e:
        result["reason"] = f"خطأ: {type(e).__name__}"
        return result
