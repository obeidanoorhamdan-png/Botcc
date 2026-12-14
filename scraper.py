"""جامع متاجر خلفي اختياري — نفس الواجهة التي يستخدمها البوت."""
import asyncio
import os
import time

import db as DB
import shop_checker as SC

ENABLED = os.getenv("SCRAPER_ENABLED", "0") == "1"
INTERVAL = int(os.getenv("SCRAPER_INTERVAL", "3600"))

_stats = {"found": 0, "ok": 0, "fail": 0}
_last_run = 0.0


def last_stats():
    return dict(_stats)


def last_run():
    return _last_run


async def loop():
    global _last_run
    if not ENABLED:
        return
    while True:
        _last_run = time.time()
        try:
            await asyncio.sleep(INTERVAL)
        except asyncio.CancelledError:
            return
