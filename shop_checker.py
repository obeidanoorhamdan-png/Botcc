"""
التحقق العملي من متجر Shopify: منتجات ← سلة ← checkout ← دفع مباشر.
+ التحقق من paymentMethodIdentifier / DirectPaymentGateway / stable_id
متوافق مع البوت (يُستخدم في admin_panel / shops_admin / scraper).
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx

TIMEOUT      = float(os.getenv("SHOP_CHECK_TIMEOUT", "20"))
MIN_PRODUCTS = int(os.getenv("SHOP_MIN_PRODUCTS", "1"))
MIN_PRICE    = float(os.getenv("SHOP_MIN_PRICE", "0.5"))
VERIFY_SSL   = os.getenv("SHOPIFY_VERIFY_SSL", "false").lower() == "true"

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


# ============================================================ helpers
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


# ============================================================ استخراج tokens
def _extract_tokens(html_body: str) -> Dict[str, Optional[str]]:
    """يستخرج session_token, stable_id, pmi من HTML."""
    body = html_body

    # 1) session_token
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

    # 2) stable_id / queue_token / pmi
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

    # 3) DirectPaymentGateway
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
    """يستخرج gid://shopify/DirectPaymentGateway/xxx من HTML."""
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


# ============================================================ الفحص الرئيسي
async def check_shop(url: str) -> Dict[str, Any]:
    """
    يعيد dict:
      ok, reason, product_count, has_direct_payment,
      has_direct_payment_gateway, has_pmi, has_session_token, has_stable_id,
      price_min, price_max, currency, sample_product, steps
    """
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

            data = _json_or_text(r)
            if not isinstance(data, dict):
                steps.append("products.json → JSON غير صالح")
                return _base("products.json لا يرجع JSON صالحاً", steps)

            products = data.get("products") or []
            steps.append(f"products.json → 200 · {len(products)} منتج")
            if len(products) < MIN_PRODUCTS:
                return _base(
                    f"منتجات غير كافية ({len(products)}/{MIN_PRODUCTS})", steps
                )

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

            # 2) العملة
            currency = "USD"
            try:
                cj = await s.get(f"{url}/cart.js")
                cdata = _json_or_text(cj)
                if isinstance(cdata, dict):
                    currency = cdata.get("currency") or "USD"
            except Exception:
                pass

            # 3) إضافة للسلة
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

            # ✨ جديد: التحقق من tokens (pmi, session_token, stable_id)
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

            # ❌ إذا pmi فارغ → المتجر غير مدعوم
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

            # ❌ إذا session_token فارغ → المتجر JS-only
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

            # ❌ إذا stable_id فارغ → GraphQL سيفشل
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

            # ✅ كل شيء موجود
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


# ============================================================ alias للتوافق
async def check_store(url: str) -> Dict[str, Any]:
    """alias لـ check_shop — يستخدمه scraper.py / shops_admin.py."""
    return await check_shop(url)


# ============================================================ CLI للاختبار
if __name__ == "__main__":
    import asyncio
    import json

    async def _cli():
        site = input("رابط المتجر: ").strip()
        res = await check_shop(site)
        print(json.dumps(res, indent=2, ensure_ascii=False))

    asyncio.run(_cli())
