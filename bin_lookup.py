"""bin_lookup.py — جلب معلومات BIN (بنك، نوع، دولة)."""
import httpx

_BIN_CACHE: dict = {}


async def lookup(bin6: str) -> dict:
    if not bin6 or len(bin6) < 6:
        return {"bank": "Unknown", "type": "Unknown",
                "country": "Unknown", "country_flag": "", "brand": "Unknown"}

    bin6 = bin6[:6]
    if bin6 in _BIN_CACHE:
        return _BIN_CACHE[bin6]

    result = {"bank": "Unknown", "type": "Unknown",
              "country": "Unknown", "country_flag": "", "brand": "Unknown"}

    apis = [
        f"https://bins.antipublic.cc/bin/{bin6}",
        f"https://lookup.binlist.net/{bin6}",
    ]

    for url in apis:
        try:
            async with httpx.AsyncClient(
                timeout=8, verify=False,
                headers={"accept": "application/json",
                         "user-agent": "Mozilla/5.0"}
            ) as c:
                r = await c.get(url)
                if r.status_code != 200:
                    continue
                data = r.json()

                if "bank" in data and isinstance(data.get("bank"), str):
                    result = {
                        "bank": data.get("bank") or "Unknown",
                        "type": (data.get("type") or "Unknown").upper(),
                        "country": data.get("country") or "Unknown",
                        "country_flag": data.get("country_flag") or "",
                        "brand": (data.get("brand") or "Unknown").upper(),
                    }
                    break

                if "bank" in data and isinstance(data.get("bank"), dict):
                    country = data.get("country") or {}
                    result = {
                        "bank": (data.get("bank") or {}).get("name") or "Unknown",
                        "type": (data.get("type") or "Unknown").upper(),
                        "country": country.get("name") or "Unknown",
                        "country_flag": country.get("emoji") or "",
                        "brand": (data.get("scheme") or "Unknown").upper(),
                    }
                    break
        except Exception:
            continue

    _BIN_CACHE[bin6] = result
    return result
