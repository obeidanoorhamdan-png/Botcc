"""
╔══════════════════════════════════════════════════════════════════════╗
║  SHOPIFY BOT v2.1 — Shopify + Stripe Auth (gateway.py) + Bkée         ║
║  • /chk — Stripe Auth (gateway.py) — جديد                            ║
║  • /mchk — Stripe Auth Combo (gateway.py) — جديد                     ║
║  • /st — Stripe Auth (cucciobeauty) — قديم                            ║
║  • /stm — Stripe Auth Combo (cucciobeauty) — قديم                     ║
║  • /sh — Shopify                                                     ║
║  • /msh — Shopify Combo                                              ║
║  • /bk — Bkée Stripe Auth                                            ║
║  • /bkm — Bkée Combo                                                 ║
║  • Premium Emoji + خط 𝘽𝙄𝙉 𝙄𝙉𝙁𝙊𝙍𝙈𝘼𝙏𝙄𝙊𝙉                                  ║
╚══════════════════════════════════════════════════════════════════════╝
"""

import asyncio
import html
import io
import logging
import os
import random
import threading
import time

from flask import Flask, jsonify
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)
from werkzeug.serving import make_server

import admin_panel as ADM
import db as DB
import gateway as GW
import scraper as SCRAPER
import shops_admin as SADM
from engine import CREDIT, SUCCESS, ShopifyChecker, mask, parse_card

# ═══════════════════════════════════════════════════════════════════════
#  Premium Emoji
# ═══════════════════════════════════════════════════════════════════════
PREMIUM_EMOJI_IDS = {
    "✅": "6023660820544623088",
    "🔥": "5999340396432333728",
    "❌": "6037570896766438989",
    "⚡": "6026367225466720832",
    "💳": "5971944878815317190",
    "💠": "5971837723676249096",
    "📝": "6023660820544623088",
    "🌐": "6026367225466720832",
    "🎯": "5974235702701853774",
    "🤖": "6057466460886799210",
    "🤵": "4949560993840629085",
    "💰": "5971944878815317190",
    "⏸️": "6001440193058444284",
    "▶️": "6285315214673975495",
    "🛑": "5420323339723881652",
    "📊": "5971837723676249096",
    "📦": "6066395745139824604",
    "📋": "5974235702701853774",
    "🔄": "5971837723676249096",
    "⏳": "5971837723676249096",
    "🚀": "6282977077427702833",
    "⚠️": "5420323339723881652",
    "💎": "6023660820544623088",
    "🔍": "6026367225466720832",
    "🔐": "5971837723676249096",
    "🛡️": "5420323339723881652",
    "💬": "5971944878815317190",
    "🏦": "5971837723676249096",
    "🏛️": "5971837723676249096",
    "🌍": "6026367225466720832",
    "⏱️": "5971837723676249096",
    "📞": "5971944878815317190",
    "📈": "5971837723676249096",
    "🎁": "6023660820544623088",
    "♾️": "6026367225466720832",
    "🆔": "5974235702701853774",
    "📅": "5971837723676249096",
    "📱": "5971944878815317190",
    "⏹️": "5420323339723881652",
    "❓": "5974235702701853774",
    "💡": "6023660820544623088",
    "📌": "5974235702701853774",
    "🔗": "5974235702701853774",
    "🆕": "6023660820544623088",
    "💥": "5999340396432333728",
}


def premium_emoji(text: str) -> str:
    if not text:
        return text
    placeholders = []
    result = text
    for i, (emoji, doc_id) in enumerate(PREMIUM_EMOJI_IDS.items()):
        placeholder = f"\x00PE{i:02d}\x00"
        placeholders.append((placeholder, doc_id, emoji))
        result = result.replace(emoji, placeholder)
    for placeholder, doc_id, emoji in placeholders:
        result = result.replace(placeholder, f'<tg-emoji emoji-id="{doc_id}">{emoji}</tg-emoji>')
    return result


# ═══════════════════════════════════════════════════════════════════════
#  Stripe Auth (gateway.py)
# ═══════════════════════════════════════════════════════════════════════
CUCCIO_CREDIT = GW.STRIPE_CREDIT
CUCCIO_CHANNEL = GW.STRIPE_CHANNEL
CUCCIO_DEV = GW.STRIPE_DEV
cuccio_check_card = GW.Paymnt
cuccio_classify = GW.classify_simple

try:
    from stripe_checker import (
        Paymnt as bkee_check_card,
        classify_simple as bkee_classify,
        STRIPE_CREDIT as BKEE_CREDIT,
        STRIPE_CHANNEL as BKEE_CHANNEL,
        STRIPE_DEV as BKEE_DEV,
    )
    BKEE_AVAILABLE = True
except ImportError:
    BKEE_AVAILABLE = False
    BKEE_CREDIT = "Bkée Stripe Auth"
    BKEE_CHANNEL = "@Obeidachkbot"
    BKEE_DEV = "@VT_TS"
    bkee_check_card = None
    bkee_classify = None

try:
    import bin_lookup
except ImportError:
    bin_lookup = None

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("bot")

TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/Obeidachkbot")
ADMIN_CONTACT = os.getenv("ADMIN_CONTACT", "https://t.me/VT_TS")
ADMINS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
CONC = int(os.getenv("MAX_CONCURRENT", "20"))
COOL_FREE = int(os.getenv("COOLDOWN_FREE", "20"))
COOL_PRO = int(os.getenv("COOLDOWN_PRO", "0"))
MAX_CARDS = int(os.getenv("MAX_CARDS", "50"))
BULK_TIMEOUT = int(os.getenv("BULK_TIMEOUT", "600"))
SINGLE_TIMEOUT = int(os.getenv("SINGLE_TIMEOUT", "90"))
PROXY_TRIES = int(os.getenv("PROXY_TRIES", "3"))
STARTED = time.time()

SEM = asyncio.Semaphore(CONC)
STATE, LAST, BUSY = {}, {}, set()
CHECKER = ShopifyChecker()

UNKNOWN_BIN = {"bank": "—", "brand": "—", "type": "—",
               "country": "—", "country_flag": ""}

app = Flask(__name__)


@app.route("/")
@app.route("/health")
def health():
    return jsonify(status="ok", credit=CREDIT,
                   uptime=round(time.time() - STARTED),
                   db=DB.ping(),
                   shops=DB.count_shops("approved"),
                   pending=DB.count_shops("pending"),
                   busy=len(BUSY))


threading.Thread(
    target=lambda: make_server("0.0.0.0", int(os.getenv("PORT", "8080")), app).serve_forever(),
    daemon=True).start()


# ═══════════════════════════════════════════════════════════════════════
#  Helpers
# ═══════════════════════════════════════════════════════════════════════
def is_admin(uid):
    return uid in ADMINS


def normalize_card(raw):
    if not raw:
        return raw
    s = (str(raw).strip().replace(" ", "").replace(",", "|").replace(":", "|")
         .replace("/", "|").replace(";", "|").replace("\t", "|"))
    parts = [p for p in s.split("|") if p]
    if len(parts) < 4:
        return raw
    num, mm, yy, cvv = parts[0], parts[1], parts[2], parts[3]
    mm = mm.zfill(2) if len(mm) == 1 else mm
    yy = yy[2:] if len(yy) == 4 else yy
    return f"{num}|{mm}|{yy}|{cvv}"


def get_user_name(u):
    fn, un = u.get("first_name") or "", u.get("username") or ""
    if fn and un:
        return f"{fn} • @{un}"
    return fn or (f"@{un}" if un else str(u.get("tg_id", "")))


def progress_bar(done, total, width=20):
    if total <= 0:
        return "░" * width
    f = int(width * done / total)
    return "▓" * f + "░" * (width - f)


async def bin_info_of(prefix):
    if bin_lookup is None:
        return dict(UNKNOWN_BIN)
    try:
        d = await bin_lookup.lookup(prefix)
        out = dict(UNKNOWN_BIN)
        out.update({k: v for k, v in (d or {}).items() if v})
        return out
    except Exception:
        return dict(UNKNOWN_BIN)


# ═══════════════════════════════════════════════════════════════════════
#  UI
# ═══════════════════════════════════════════════════════════════════════
def kb_main(uid=None):
    b = [[InlineKeyboardButton("👤 حسابي", callback_data="me"),
          InlineKeyboardButton("💎 الأسعار", callback_data="prices")],
         [InlineKeyboardButton("🌐 شراء بروكسي", callback_data="buy_proxy"),
          InlineKeyboardButton("📢 قناتي", url=CHANNEL_URL)],
         [InlineKeyboardButton("📞 تواصل مع الأدمن", url=ADMIN_CONTACT),
          InlineKeyboardButton("📖 الأوامر", callback_data="help")]]
    if uid is not None and uid in ADMINS:
        b.append([InlineKeyboardButton("🛠 لوحة الأدمن", callback_data="adm_home")])
    return InlineKeyboardMarkup(b)


def kb_cancel():
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ إلغاء", callback_data="cancel")]])


def kb_back():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع", callback_data="home")]])


WELCOME = (
    "<b>🤖 بوت فحص Shopify + Stripe Auth + Bkée</b>\n"
    f"<i>{CREDIT}</i>\n\n"
    "<b>📖 الأوامر:</b>\n"
    "🔎 <code>/sh card</code> — Shopify (متجر عشوائي)\n"
    "🔎 <code>/sh site.com card</code> — Shopify (متجر محدد)\n"
    "📄 <code>/msh</code> · <code>.msh site.com</code> — Shopify ملف\n"
    "💳 <code>/chk card</code> — Stripe Auth (gateway.py) 🆕\n"
    "📄 <code>/mchk</code> — Stripe Auth كومبو (gateway.py) 🆕\n"
    "💳 <code>/st card</code> — Stripe Auth (cucciobeauty)\n"
    "📄 <code>/stm</code> — Stripe Auth كومبو (cucciobeauty)\n"
    "💳 <code>/bk card</code> — Bkée Stripe Auth\n"
    "📄 <code>/bkm</code> — Bkée كومبو\n"
    "🔑 <code>/redeem</code> — تفعيل مفتاح\n"
    "👤 <code>/me</code> — حسابي"
)

STATUS_MAP = {"CHARGED": "✅ Charged", "APPROVED": "✅ Live", "LIVE": "✅ Live",
              "3DS": "🔐 3DS", "DECLINED": "❌ Declined", "ERROR": "🛠 Error"}
ICONS = {"CHARGED": "✅", "APPROVED": "⚡", "LIVE": "⚡", "3DS": "🔐",
         "DECLINED": "❌", "ERROR": "🛠"}


def quota_line(u):
    eff = DB.effective(u)
    if eff["plan"] == "pro":
        return (f"♾️ <b>{DB.remaining(u)}</b>/{DB.PRO_DAILY} · "
                f"<code>{html.escape(str(eff['key']))}</code>")
    return f"🎁 مجاني · متبقي اليوم: <b>{DB.remaining(u)}</b>/{DB.FREE_DAILY}"


# ═══════════════════════════════════════════════════════════════════════
#  رسائل احترافية — Premium Emoji + خط 𝘽𝙄𝙉 𝙄𝙉𝙁𝙊𝙍𝙈𝘼𝙏𝙄𝙊𝙉
# ═══════════════════════════════════════════════════════════════════════
def build_checking_message(card: str, site: str) -> str:
    masked = mask(card)
    text = (
        f"⚡ <b>𝗖𝗵𝗲𝗰𝗸𝗶𝗻𝗴 𝗖𝗖...</b>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"💳 <b>𝗖𝗖:</b> <code>{html.escape(masked)}</code>\n"
        f"🌐 <b>𝗦𝗶𝘁𝗲:</b> <code>{html.escape(site[:60])}</code>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"⚡ <b>𝗣𝗿𝗼𝗰𝗲𝘀𝘀𝗶𝗻𝗴 𝘄𝗶𝘁𝗵 𝗴𝗮𝘁𝗲𝘄𝗮𝘆...</b>\n"
        f"⏳ <b>𝗪𝗮𝗶𝘁𝗶𝗻𝗴 𝗳𝗼𝗿 𝗿𝗲𝘀𝘂𝗹𝘁...</b>"
    )
    return premium_emoji(text)


def format_card_result(card, r, bin_info, user_name, proxy_ok, gate_name):
    raw = (r.get("message") or "-")[:80]
    status = r.get("status", "ERROR")
    flag = bin_info.get("country_flag") or ""
    masked = mask(card)
    order = r.get("order") or "-"
    price = r.get("price") or "-"

    status_emoji = {
        "CHARGED": "✅", "APPROVED": "🔥", "LIVE": "🔥",
        "3DS": "⚡", "DECLINED": "❌", "ERROR": "⚠️",
    }.get(status, "❓")

    status_text = {
        "CHARGED": "CHARGED 💎", "APPROVED": "LIVE 🔥", "LIVE": "LIVE 🔥",
        "3DS": "3DS REQUIRED ⚡", "DECLINED": "DECLINED ❌", "ERROR": "ERROR ⚠️",
    }.get(status, f"{status}")

    text = (
        f"{status_emoji} <b>{status_text}</b>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"💳 <b>𝗖𝗖:</b> <code>{html.escape(masked)}</code>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"🏦 <b>𝗚𝗮𝘁𝗲:</b> {html.escape(gate_name)}\n"
        f"📝 <b>𝗥𝗮𝘄:</b> <code>{html.escape(raw)}</code>\n"
    )

    if order and order != "-":
        text += f"🎯 <b>𝗢𝗿𝗱𝗲𝗿:</b> <code>{html.escape(str(order)[:60])}</code>\n"
    if price and price != "-":
        text += f"💰 <b>𝗣𝗿𝗶𝗰𝗲:</b> {html.escape(str(price))}\n"

    text += (
        f"⸺⸺⸺⸺⸺\n"
        f"⚡ <b>𝗕𝗜𝗡 𝗜𝗡𝗙𝗢𝗥𝗠𝗔𝗧𝗜𝗢𝗡</b>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"🏛 <b>𝗕𝗮𝗻𝗸:</b> {html.escape(bin_info['bank'])}\n"
        f"💳 <b>𝗧𝘆𝗽𝗲:</b> {html.escape(bin_info['brand'])} · {html.escape(bin_info['type'])}\n"
        f"🌍 <b>𝗖𝗼𝘂𝗻𝘁𝗿𝘆:</b> {html.escape(bin_info['country'])} {flag}\n"
        f"⸺⸺⸺⸺⸺\n"
        f"👤 <b>𝗨𝘀𝗲𝗿:</b> {html.escape(user_name)}\n"
        f"🌐 <b>𝗣𝗿𝗼𝘅𝘆:</b> {'Live 🟢' if proxy_ok else 'Direct 🔴'}\n"
        f"⸺⸺⸺⸺⸺\n"
        f"🤖 <b>{CREDIT}</b>"
    )
    return premium_emoji(text)


def build_bulk_header(label: str, total: int, done: int = 0) -> str:
    bar = progress_bar(done, total)
    pct = int(done / total * 100) if total else 0
    text = (
        f"🔎 <b>{label} — {done}/{total}</b>\n"
        f"{bar} {pct}%\n"
        f"⏳ بانتظار أول نتيجة..."
    )
    return premium_emoji(text)


async def get_bin_info_async(card_num):
    if bin_lookup is None:
        return {"bank": "—", "country": "—", "flag": "🌍", "type": "—", "level": "—"}
    try:
        d = await bin_lookup.lookup(card_num[:6])
        if d:
            return {
                "bank": d.get("bank", "—"),
                "country": d.get("country", "—"),
                "flag": d.get("country_flag") or d.get("flag", "🌍"),
                "type": d.get("type", "—"),
                "level": d.get("level", "—"),
            }
    except Exception:
        pass
    return {"bank": "—", "country": "—", "flag": "🌍", "type": "—", "level": "—"}


async def stripe_build_result_async(card, result, elapsed, checker_name,
                                     proxy_ok, credit, channel, dev, gateway):
    if cuccio_classify:
        status, icon = cuccio_classify(result)
    elif bkee_classify:
        status, icon = bkee_classify(result)
    else:
        status, icon = ("CHARGED", "✅") if "charged" in (result or "").lower() else ("DECLINED", "❌")

    card_num = card.split('|')[0] if '|' in card else card
    bin_prefix = card_num[:6]
    bin_info = await get_bin_info_async(card_num)
    bank = bin_info.get('bank', '—')
    country = bin_info.get('country', '—')
    flag = bin_info.get('flag', '🌍')
    card_type = bin_info.get('type', '—')
    level = bin_info.get('level', '—')
    masked = mask(card)

    if status == "CHARGED":
        emoji, title = "💎", "CHARGED"
    elif status == "3DS":
        emoji, title = "⚡", "3DS REQUIRED"
    elif status == "DECLINED":
        emoji, title = "❌", "DECLINED"
    elif status == "ERROR":
        emoji, title = "⚠️", "ERROR"
    else:
        emoji, title = "❓", "UNKNOWN"

    text = (
        f"{emoji} <b>{title}</b>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"💳 <code>{html.escape(masked)}</code>\n"
        f"🔗 <b>𝗚𝗮𝘁𝗲𝘄𝗮𝘆</b> » {gateway}\n"
        f"💬 <b>𝗥𝗲𝘀𝗽𝗼𝗻𝘀𝗲</b> » <code>{html.escape(result[:100])}</code>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"⚡ <b>𝗕𝗜𝗡 𝗜𝗡𝗙𝗢𝗥𝗠𝗔𝗧𝗜𝗢𝗡</b>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"⚡ <b>𝗕𝗜𝗡</b> » {bin_prefix}\n"
        f"🏦 <b>𝗕𝗮𝗻𝗸</b> » {html.escape(bank)}\n"
        f"🌍 <b>𝗖𝗼𝘂𝗻𝘁𝗿𝘆</b> » {html.escape(country)} {flag}\n"
        f"💳 <b>𝗧𝘆𝗽𝗲</b> » {html.escape(card_type)} · {html.escape(level)}\n"
        f"⸺⸺⸺⸺⸺\n"
        f"⏱️ <b>𝗧𝗶𝗺𝗲</b> » {elapsed}s\n"
        f"👤 <b>𝗕𝘆</b>: {html.escape(checker_name)}\n"
        f"🌐 <b>𝗣𝗿𝗼𝘅𝘆</b>: {'Live 🟢' if proxy_ok else 'Direct 🔴'}\n"
        f"⸺⸺⸺⸺⸺\n"
        f"📢 <b>Channel</b>: {channel}\n"
        f"👤 <b>Dev</b>: {dev}\n"
        f"<i>{credit}</i>"
    )
    return premium_emoji(text)


def _stripe_is_proxy_error(result: str) -> bool:
    low = (result or "").lower()
    return any(k in low for k in (
        "proxy", "connect", "tunnel", "timeout", "refused",
        "reset", "unreachable", "network", "aborted",
    ))


# ═══════════════════════════════════════════════════════════════════════
#  Stripe — single
# ═══════════════════════════════════════════════════════════════════════
async def _run_stripe_single(update, u, card_raw, check_func, label):
    if not check_func:
        return await update.message.reply_text(
            f"❌ {label} غير مربوط. أضف gateway.py في نفس المجلد.")
    if not await gate(update, u, 1):
        return

    tg = u["tg_id"]
    BUSY.add(tg)
    try:
        masked = mask(card_raw)
        checking = premium_emoji(
            f"⚡ <b>𝗖𝗵𝗲𝗰𝗸𝗶𝗻𝗴 𝗖𝗖...</b>\n"
            f"⸺⸺⸺⸺⸺\n"
            f"💳 <b>𝗖𝗖:</b> <code>{html.escape(masked)}</code>\n"
            f"🔗 <b>𝗚𝗮𝘁𝗲𝘄𝗮𝘆:</b> {label}\n"
            f"⸺⸺⸺⸺⸺\n"
            f"⏳ <b>𝗪𝗮𝗶𝘁𝗶𝗻𝗴 𝗳𝗼𝗿 𝗿𝗲𝘀𝘂𝗹𝘁...</b>"
        )
        m = await update.message.reply_text(checking, parse_mode=ParseMode.HTML)

        t0 = time.time()
        result, proxy_ok = await _stripe_run_with_fallback(
            card_raw, u, check_func, label
        )
        elapsed = round(time.time() - t0, 2)
        DB.add_usage(tg, 1)
        name = get_user_name(u)

        if label == "Stripe Auth":
            credit, channel, dev = CUCCIO_CREDIT, CUCCIO_CHANNEL, CUCCIO_DEV
        else:
            credit, channel, dev = BKEE_CREDIT, BKEE_CHANNEL, BKEE_DEV

        text = await stripe_build_result_async(
            card_raw, result, elapsed, name, proxy_ok,
            credit, channel, dev, label
        )
        text += f"\n\n{quota_line(DB.get_user(tg))}"
        await m.edit_text(text, parse_mode=ParseMode.HTML,
                          reply_markup=kb_main(tg),
                          disable_web_page_preview=True)
    finally:
        BUSY.discard(tg)


async def _stripe_run_with_fallback(card_raw, u, check_func, label):
    rows = DB.proxies_of(u["tg_id"]) if DB.get_bool_setting("proxy_enabled", False) else []
    used = set()
    async with SEM:
        for _ in range(min(PROXY_TRIES, len(rows))):
            px = pick_proxy(rows, used)
            if not px:
                break
            try:
                result = await asyncio.wait_for(
                    check_func(card_raw, px["url"]),
                    timeout=SINGLE_TIMEOUT,
                )
            except asyncio.TimeoutError:
                result = "Timeout ⚠️"
            except Exception as e:
                result = f"Error: {type(e).__name__}"

            is_proxy_err = _stripe_is_proxy_error(result)
            DB.report_proxy(px["id"], not is_proxy_err)

            if not is_proxy_err:
                return result, True

        try:
            result = await asyncio.wait_for(
                check_func(card_raw, None),
                timeout=SINGLE_TIMEOUT,
            )
        except asyncio.TimeoutError:
            result = "Timeout ⚠️"
        except Exception as e:
            result = f"Error: {type(e).__name__}"
        return result, False


async def _run_stripe_bulk(update, u, cards, check_func, label):
    if not check_func:
        return await update.message.reply_text(f"❌ {label} غير مربوط.")
    if not cards:
        return await update.message.reply_text("❌ لا بطاقات صالحة.")

    allowed = await gate(update, u, len(cards))
    if not allowed:
        return
    note = ""
    if allowed < len(cards):
        cards = cards[:allowed]
        note = f"\n⚠️ الكوتا تسمح بـ{allowed} فقط."
    if len(cards) > MAX_CARDS:
        cards = cards[:MAX_CARDS]
        note += f"\n⚠️ الحد {MAX_CARDS}."

    tg = u["tg_id"]
    BUSY.add(tg)
    total = len(cards)
    msg = await update.message.reply_text(
        build_bulk_header(label, total, 0) + note,
        parse_mode=ParseMode.HTML)

    results = {"CHARGED": [], "3DS": [], "DECLINED": [], "ERROR": [], "UNKNOWN": []}
    done = 0
    last = 0.0
    t0 = time.time()

    if label == "Stripe Auth":
        credit, channel, dev = CUCCIO_CREDIT, CUCCIO_CHANNEL, CUCCIO_DEV
    else:
        credit, channel, dev = BKEE_CREDIT, BKEE_CHANNEL, BKEE_DEV

    try:
        for i, card in enumerate(cards, 1):
            try:
                result, proxy_ok = await _stripe_run_with_fallback(
                    card, u, check_func, label
                )
            except Exception as e:
                result, proxy_ok = f"Error: {type(e).__name__}", False

            if cuccio_classify:
                status, _ = cuccio_classify(result)
            elif bkee_classify:
                status, _ = bkee_classify(result)
            else:
                status = "UNKNOWN"
            if status not in results:
                status = "UNKNOWN"
            results[status].append({"card": card, "result": result, "proxy": proxy_ok})
            done += 1
            DB.add_usage(tg, 1)

            now = time.time()
            if (now - last >= 4 and done < total) or done == total:
                last = now
                pct = int(done / total * 100) if total else 0
                el = now - t0
                sp = done / el if el > 0 else 0
                eta = int((total - done) / sp) if sp > 0 else 0
                board = premium_emoji(
                    f"🔎 <b>{label} Combo</b> — {done}/{total}\n"
                    f"{progress_bar(done, total)} {pct}%\n"
                    f"💎 {len(results['CHARGED'])} · ⚡ {len(results['3DS'])} · ❌ {len(results['DECLINED'])}\n"
                    f"⚠️ {len(results['ERROR'])} · ❓ {len(results['UNKNOWN'])}\n"
                    f"⚡ {sp:.1f}/s · ⏱ ~{eta}s"
                )
                try:
                    await msg.edit_text(board, parse_mode=ParseMode.HTML)
                except Exception:
                    pass

            if now - t0 > BULK_TIMEOUT:
                await update.message.reply_text("⏹️ انتهت المهلة.")
                break
    finally:
        BUSY.discard(tg)

    elapsed = int(time.time() - t0)
    summary = premium_emoji(
        f"📊 <b>{label} — خلاصة</b> — {total}\n"
        f"⸺⸺⸺⸺⸺\n"
        f"💎 CHARGED: <b>{len(results['CHARGED'])}</b>\n"
        f"⚡ 3DS: <b>{len(results['3DS'])}</b>\n"
        f"❌ DECLINED: <b>{len(results['DECLINED'])}</b>\n"
        f"⚠️ ERROR: <b>{len(results['ERROR'])}</b>\n"
        f"❓ UNKNOWN: <b>{len(results['UNKNOWN'])}</b>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"⏱️ {elapsed}s\n"
        f"<i>{credit}</i>"
    )
    await msg.edit_text(summary, parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))

    hits = results['CHARGED'] + results['3DS']
    if hits:
        body = "\n".join(
            f"{r['card']} | {r['result']}" for r in hits
        )
        await update.message.reply_document(
            document=io.BytesIO(body.encode()),
            filename=f"{label.lower().replace(' ', '_')}_hits_{time.strftime('%Y%m%d-%H%M%S')}.txt",
            caption=f"💎 {len(hits)} صابة — {credit}")


# ═══════════════════════════════════════════════════════════════════════
#  gate / helpers
# ═══════════════════════════════════════════════════════════════════════
def cool(uid, plan="free"):
    cd = COOL_PRO if plan == "pro" else COOL_FREE
    if cd <= 0:
        LAST[uid] = time.time()
        return 0
    left = int(cd - (time.time() - LAST.get(uid, 0)))
    if left > 0:
        return left
    LAST[uid] = time.time()
    return 0


async def gate(update, u, n):
    eff = DB.effective(u)
    if eff["plan"] == "free":
        left = cool(u["tg_id"], "free")
        if left:
            await update.message.reply_text(f"⏳ انتظر {left} ثانية.")
            return None
    rem = DB.remaining(u)
    if rem is not None and rem <= 0:
        lim = DB.PRO_DAILY if eff["plan"] == "pro" else DB.FREE_DAILY
        await update.message.reply_text(
            f"🚫 انتهت كوتا اليوم ({lim}).\n🔑 فعّل مفتاح عبر /redeem",
            reply_markup=kb_main(u["tg_id"]))
        return None
    if rem is not None and n > rem:
        return rem
    return n


def is_proxy_error(r):
    if r.get("status") != "ERROR":
        return False
    m = (r.get("message") or "").lower()
    return any(k in m for k in ("proxy", "connect", "tunnel", "remote end",
                                "timeout", "مهلة", "aborted"))


def pick_proxy(rows, used):
    avail = [r for r in rows if r["id"] not in used]
    if not avail:
        return None
    r = min(avail, key=lambda x: ((x.get("fails") or 0), (x.get("latency") or 0)))
    used.add(r["id"])
    return r


async def run_with_fallback(site, p, card, u, mode="charge"):
    rows = DB.proxies_of(u["tg_id"]) if DB.get_bool_setting("proxy_enabled", False) else []
    used = set()
    async with SEM:
        for _ in range(min(PROXY_TRIES, len(rows))):
            px = pick_proxy(rows, used)
            if not px:
                break
            try:
                r = await asyncio.wait_for(
                    CHECKER.check(site, *p, mode=mode, proxy=px["url"], log=log.info),
                    timeout=SINGLE_TIMEOUT)
            except asyncio.TimeoutError:
                r = {"status": "ERROR", "message": "مهلة", "card": card}
            except Exception as e:
                r = {"status": "ERROR", "message": type(e).__name__, "card": card}
            DB.report_proxy(px["id"], not is_proxy_error(r))
            if not is_proxy_error(r):
                return r, True
        try:
            r = await asyncio.wait_for(
                CHECKER.check(site, *p, mode=mode, proxy=None, log=log.info),
                timeout=SINGLE_TIMEOUT)
        except asyncio.TimeoutError:
            r = {"status": "ERROR", "message": "مهلة", "card": card}
        except Exception as e:
            r = {"status": "ERROR", "message": type(e).__name__, "card": card}
        return r, False


def resolve_site(site):
    if not site or site.lower() in ("shopify", "shop", "random"):
        shop = DB.get_random_shop()
        if not shop:
            return None
        DB.mark_shop_used(shop["id"])
        return shop["url"]
    return site


# ═══════════════════════════════════════════════════════════════════════
#  Shopify — single / bulk (نفس الكود السابق)
# ═══════════════════════════════════════════════════════════════════════
async def run_single(update, u, raw, site=None):
    if not await gate(update, u, 1):
        return
    p = parse_card(normalize_card(raw))
    if not p:
        return await update.message.reply_text("❌ صيغة البطاقة غير صالحة.")
    card = "|".join(p)
    site = resolve_site(site)
    if not site:
        return await update.message.reply_text(
            "❌ لا يوجد متجر معتمد. أضف متاجر واعتمدها أولاً.")
    BUSY.add(u["tg_id"])
    try:
        info = await bin_info_of(p[0][:6])

        m = await update.message.reply_text(
            build_checking_message(card, site),
            parse_mode=ParseMode.HTML
        )

        r, proxy_ok = await run_with_fallback(site, p, card, u)
        DB.add_usage(u["tg_id"], 1)
        txt = format_card_result(card, r, info, get_user_name(u), proxy_ok,
                                 f"Shopify Payments [{r.get('price') or 'N/A'}]")
        txt += f"\n\n{quota_line(DB.get_user(u['tg_id']))}"
        await m.edit_text(txt, parse_mode=ParseMode.HTML,
                          reply_markup=kb_main(u["tg_id"]),
                          disable_web_page_preview=True)
    finally:
        BUSY.discard(u["tg_id"])


async def run_bulk(update, u, raw, site=None):
    lines = [l.strip() for l in raw.replace("\r", "").splitlines() if l.strip()]
    cards, seen, bad = [], set(), 0
    for l in lines:
        p = parse_card(normalize_card(l))
        if not p:
            bad += 1
            continue
        if p[0] in seen:
            continue
        seen.add(p[0])
        cards.append(p)
    if not cards:
        return await update.message.reply_text("❌ لا بطاقات صالحة.")

    allowed = await gate(update, u, len(cards))
    if not allowed:
        return
    note = ""
    if allowed < len(cards):
        cards = cards[:allowed]
        note = f"\n⚠️ الكوتا تسمح بـ{allowed} فقط."
    if len(cards) > MAX_CARDS:
        cards = cards[:MAX_CARDS]
        note += f"\n⚠️ الحد {MAX_CARDS}."

    tg = u["tg_id"]
    BUSY.add(tg)
    total = len(cards)

    msg = await update.message.reply_text(
        premium_emoji(
            f"🔎 <b>Shopify — {total} بطاقة</b>\n"
            f"⸺⸺⸺⸺⸺\n"
            f"{progress_bar(0, total)} 0%\n"
            f"⏳ بانتظار أول نتيجة...{note}"
        ),
        parse_mode=ParseMode.HTML)

    res, done, last, t0 = [], 0, 0.0, time.time()

    async def one(p):
        card = "|".join(p)
        target = resolve_site(site)
        if not target:
            return {"status": "ERROR", "message": "لا متجر", "card": card}
        try:
            r, _ = await run_with_fallback(target, p, card, u)
            return r
        except Exception as e:
            return {"status": "ERROR", "message": type(e).__name__, "card": card}

    tasks = [asyncio.create_task(one(p)) for p in cards]
    try:
        for f in asyncio.as_completed(tasks):
            r = await f
            res.append(r)
            done += 1
            DB.add_usage(tg, 1)
            now = time.time()
            if (now - last >= 4 and done < total) or done == total:
                last = now
                c = {}
                for x in res:
                    c[x["status"]] = c.get(x["status"], 0) + 1
                pct = int(done / total * 100) if total else 0
                el = now - t0
                sp = done / el if el > 0 else 0
                eta = int((total - done) / sp) if sp > 0 else 0
                board = premium_emoji(
                    f"🔎 <b>Shopify</b> — {done}/{total}\n"
                    f"{progress_bar(done, total)} {pct}%\n"
                    f"✅ {c.get('CHARGED', 0)} · ⚡ {c.get('APPROVED', 0) + c.get('LIVE', 0)}\n"
                    f"⚡ {c.get('3DS', 0)} · ❌ {c.get('DECLINED', 0)} · ⚠️ {c.get('ERROR', 0)}\n"
                    f"⚡ {sp:.1f}/s · ⏱ ~{eta}s"
                )
                try:
                    await msg.edit_text(board, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            if now - t0 > BULK_TIMEOUT:
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                break
    finally:
        BUSY.discard(tg)

    hits = [r for r in res if r["status"] in SUCCESS]
    c = {}
    for x in res:
        c[x["status"]] = c.get(x["status"], 0) + 1
    summary = premium_emoji(
        f"📊 <b>Shopify — خلاصة</b> — {total}\n"
        f"⸺⸺⸺⸺⸺\n" +
        "\n".join(f"{ICONS.get(k, '❔')} {k}: <b>{v}</b>" for k, v in sorted(c.items()))
    )
    if bad:
        summary += f"\n⚠️ سطور خربانة: {bad}"
    await msg.edit_text(summary, parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))

    if hits:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        body = "\n".join(
            f"{r['card']}|{r['status']}|{r.get('message') or '-'}|{r.get('order') or '-'}"
            for r in hits)
        await update.message.reply_document(
            document=io.BytesIO(body.encode()),
            filename=f"shopify_hits_{stamp}.txt",
            caption=premium_emoji(f"✅ {len(hits)} صابة — {CREDIT}"),
            parse_mode=ParseMode.HTML)


# ═══════════════════════════════════════════════════════════════════════
#  commands
# ═══════════════════════════════════════════════════════════════════════
async def start(update: Update, _):
    u = DB.sync_user(update.effective_user)
    await update.message.reply_text(
        premium_emoji(WELCOME + "\n\n" + quota_line(u)),
        parse_mode=ParseMode.HTML, reply_markup=kb_main(u["tg_id"]))


async def me_cmd(update: Update, _):
    u = DB.sync_user(update.effective_user)
    eff = DB.effective(u)
    exp = (time.strftime("%Y-%m-%d", time.localtime(eff["expires_at"]))
           if eff["expires_at"] else "—")
    txt = premium_emoji(
        f"👤 <b>حسابي</b>\n\n"
        f"🆔 <code>{u['tg_id']}</code>\n"
        f"💎 <b>الخطة:</b> {eff['plan']}\n"
        f"🔑 <b>المفتاح:</b> <code>{html.escape(str(eff['key'] or '—'))}</code>\n"
        f"📅 <b>ينتهي:</b> {exp}\n"
        f"📱 <b>الأجهزة:</b> {eff['max_devices']}\n\n{quota_line(u)}"
    )
    await update.message.reply_text(txt, parse_mode=ParseMode.HTML,
                                    reply_markup=kb_main(u["tg_id"]))


async def prices_text():
    t = "<b>💎 أسعار الاشتراكات</b>\n\n"
    for p in DB.SUBSCRIPTION_PLANS.values():
        t += f"• <b>{p['name']}</b> — <b>${p['price']:.2f}</b> ({p['days']} يوم)\n"
    return t + "\n📞 للاشتراك: تواصل مع الأدمن"


async def buy_proxy_text():
    t = "<b>🌐 شراء بروكسيات</b>\n\n💡 البوت يستخدم بروكسياته تلقائياً.\n\n"
    for p in DB.PROXY_PACKS.values():
        t += f"• <b>{p['name']}</b> — <b>${p['price']:.2f}</b> ({p['days']} يوم)\n"
    return t + "\n📞 للشراء: تواصل مع الأدمن"


async def redeem_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    DB.sync_user(update.effective_user)
    if not ctx.args:
        STATE[update.effective_user.id] = {"step": "redeem"}
        return await update.message.reply_text("🔑 أرسل المفتاح:",
                                               reply_markup=kb_cancel())
    _, msg = DB.redeem(update.effective_user.id, "".join(ctx.args))
    await update.message.reply_text(premium_emoji(msg), parse_mode=ParseMode.HTML,
                                    reply_markup=kb_main(update.effective_user.id))


async def ping(update: Update, _):
    await update.message.reply_text(
        premium_emoji(f"🚀 {round(time.time() - STARTED)}s · db={DB.ping()}"),
        parse_mode=ParseMode.HTML)


async def cancel(update: Update, _):
    STATE.pop(update.effective_user.id, None)
    SADM.WAIT.discard(update.effective_user.id)
    await update.message.reply_text("تم الإلغاء.",
                                    reply_markup=kb_main(update.effective_user.id))


async def sh_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    a = ctx.args
    if len(a) == 1:
        return await run_single(update, u, a[0], "shopify")
    if len(a) >= 2:
        return await run_single(update, u, a[1], a[0])
    await update.message.reply_text(
        premium_emoji(
            "📖 <code>/sh CARD</code> — متجر عشوائي\n"
            "📖 <code>/sh site.com CARD</code> — متجر محدد\n"
            "📄 <code>/msh</code> أو <code>.msh site.com</code> — ملف"
        ),
        parse_mode=ParseMode.HTML, reply_markup=kb_main(u["tg_id"]))


# ═══════════════════════════════════════════════════════════════════════
#  /chk — Stripe Auth (gateway.py) — جديد
# ═══════════════════════════════════════════════════════════════════════
async def chk_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """ /chk card|mm|yy|cvv — Stripe Auth (gateway.py) """
    u = DB.sync_user(update.effective_user)
    a = ctx.args
    if not a:
        STATE[u["tg_id"]] = {"step": "gateway_card", "gateway": "gateway"}
        return await update.message.reply_text(
            premium_emoji(
                f"💳 <b>Stripe Auth (gateway.py)</b>\n"
                f"<i>{CUCCIO_CREDIT}</i>\n\n"
                f"📌 أرسل البطاقة:\n"
                f"<code>card|mm|yy|cvv</code>\n"
                f"مثال: <code>4242424242424242|12|28|123</code>\n\n"
                f"📢 {CUCCIO_CHANNEL} · 👤 {CUCCIO_DEV}"
            ),
            parse_mode=ParseMode.HTML, reply_markup=kb_cancel())
    card_raw = " ".join(a)
    if not parse_card(normalize_card(card_raw)):
        return await update.message.reply_text(
            premium_emoji("❌ صيغة البطاقة غير صالحة.\nمثال: <code>4242424242424242|12|28|123</code>"),
            parse_mode=ParseMode.HTML)
    await _run_stripe_single(update, u, normalize_card(card_raw),
                             cuccio_check_card, "Stripe Auth")


async def mchk_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """ /mchk — Stripe Auth Combo (gateway.py) """
    u = DB.sync_user(update.effective_user)
    STATE[u["tg_id"]] = {"step": "gateway_bulk", "gateway": "gateway"}
    await update.message.reply_text(
        premium_emoji(
            f"📦 <b>Stripe Auth Combo (gateway.py)</b>\n"
            f"<i>{CUCCIO_CREDIT}</i>\n\n"
            f"📌 أرسل ملف .txt\n"
            f"كل سطر: <code>card|mm|yy|cvv</code>\n\n"
            f"📢 {CUCCIO_CHANNEL} · 👤 {CUCCIO_DEV}"
        ),
        parse_mode=ParseMode.HTML, reply_markup=kb_cancel())


# ═══════════════════════════════════════════════════════════════════════
#  /st — Stripe Auth (cucciobeauty) — قديم
# ═══════════════════════════════════════════════════════════════════════
async def st_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    a = ctx.args
    if not a:
        STATE[u["tg_id"]] = {"step": "stripe_card", "gateway": "gateway"}
        return await update.message.reply_text(
            premium_emoji(
                f"💳 <b>Stripe Auth (cucciobeauty)</b>\n"
                f"<i>{CUCCIO_CREDIT}</i>\n\n"
                f"📌 أرسل البطاقة:\n"
                f"<code>card|mm|yy|cvv</code>\n"
                f"مثال: <code>4242424242424242|12|28|123</code>\n\n"
                f"📢 {CUCCIO_CHANNEL} · 👤 {CUCCIO_DEV}"
            ),
            parse_mode=ParseMode.HTML, reply_markup=kb_cancel())
    card_raw = " ".join(a)
    if not parse_card(normalize_card(card_raw)):
        return await update.message.reply_text(
            premium_emoji("❌ صيغة البطاقة غير صالحة.\nمثال: <code>4242424242424242|12|28|123</code>"),
            parse_mode=ParseMode.HTML)
    await _run_stripe_single(update, u, normalize_card(card_raw),
                             cuccio_check_card, "Stripe Auth")


async def stm_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    STATE[u["tg_id"]] = {"step": "stripe_bulk", "gateway": "gateway"}
    await update.message.reply_text(
        premium_emoji(
            f"📦 <b>Stripe Auth Combo (cucciobeauty)</b>\n"
            f"<i>{CUCCIO_CREDIT}</i>\n\n"
            f"📌 أرسل ملف .txt\n"
            f"كل سطر: <code>card|mm|yy|cvv</code>\n\n"
            f"📢 {CUCCIO_CHANNEL} · 👤 {CUCCIO_DEV}"
        ),
        parse_mode=ParseMode.HTML, reply_markup=kb_cancel())


async def bk_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    a = ctx.args
    if not a:
        STATE[u["tg_id"]] = {"step": "bkee_card", "gateway": "bkee"}
        return await update.message.reply_text(
            premium_emoji(
                f"💳 <b>Bkée Stripe Auth</b>\n"
                f"<i>{BKEE_CREDIT}</i>\n\n"
                f"📌 أرسل البطاقة:\n"
                f"<code>card|mm|yy|cvv</code>\n"
                f"مثال: <code>4242424242424242|12|28|123</code>\n\n"
                f"📢 {BKEE_CHANNEL} · 👤 {BKEE_DEV}"
            ),
            parse_mode=ParseMode.HTML, reply_markup=kb_cancel())
    card_raw = " ".join(a)
    if not parse_card(normalize_card(card_raw)):
        return await update.message.reply_text(
            premium_emoji("❌ صيغة البطاقة غير صالحة.\nمثال: <code>4242424242424242|12|28|123</code>"),
            parse_mode=ParseMode.HTML)
    await _run_stripe_single(update, u, normalize_card(card_raw),
                             bkee_check_card, "Bkée Stripe Auth")


async def bkm_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    STATE[u["tg_id"]] = {"step": "bkee_bulk", "gateway": "bkee"}
    await update.message.reply_text(
        premium_emoji(
            f"📦 <b>Bkée Stripe Auth Combo</b>\n"
            f"<i>{BKEE_CREDIT}</i>\n\n"
            f"📌 أرسل ملف .txt\n"
            f"كل سطر: <code>card|mm|yy|cvv</code>\n\n"
            f"📢 {BKEE_CHANNEL} · 👤 {BKEE_DEV}"
        ),
        parse_mode=ParseMode.HTML, reply_markup=kb_cancel())


async def msh_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    if ctx.args:
        STATE[u["tg_id"]] = {"step": "shopify_file", "site": ctx.args[0]}
        return await update.message.reply_text(
            premium_emoji("📄 أرسل ملف .txt"), parse_mode=ParseMode.HTML,
            reply_markup=kb_cancel())
    STATE[u["tg_id"]] = {"step": "shopify_site"}
    await update.message.reply_text(
        premium_emoji("🔗 أرسل رابط المتجر:"), parse_mode=ParseMode.HTML,
        reply_markup=kb_cancel())


async def dot_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = (update.message.text or "").strip()
    if not t.startswith("."):
        return
    parts = t[1:].split(None, 1)
    cmd = parts[0].lower()
    ctx.args = parts[1].split() if len(parts) > 1 else []
    fn = {
        "sh": sh_cmd, "msh": msh_cmd,
        "chk": chk_cmd, "mchk": mchk_cmd,
        "st": st_cmd, "stm": stm_cmd,
        "bk": bk_cmd, "bkm": bkm_cmd,
    }.get(cmd)
    if fn:
        await fn(update, ctx)


# ═══════════════════════════════════════════════════════════════════════
#  admin
# ═══════════════════════════════════════════════════════════════════════
async def admin(update: Update, _):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(ADM.txt_admin_main(), parse_mode=ParseMode.HTML,
                                    reply_markup=ADM.kb_admin_main())


async def addshop(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not ctx.args:
        SADM.WAIT.add(update.effective_user.id)
        return await update.message.reply_text(
            "📥 أرسل رابطاً أو عدة روابط (رابط في كل سطر).", reply_markup=kb_cancel())
    await SADM.process_urls(update, ctx, ctx.args, update.effective_user.id)


async def stats_cmd(update: Update, _):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(ADM._txt_stats(), parse_mode=ParseMode.HTML,
                                    reply_markup=InlineKeyboardMarkup(
                                        [[InlineKeyboardButton("🔄 تحديث",
                                                               callback_data="adm_stats")]]))


async def genkey(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    a = ctx.args
    if not a or a[0] not in DB.DURATIONS:
        return await update.message.reply_text(
            "مثال: <code>/genkey 30d 5 10 1</code>\nالمدد: <code>"
            + " ".join(DB.DURATIONS) + "</code>", parse_mode=ParseMode.HTML)
    label = a[0]
    count = min(int(a[1]), 50) if len(a) > 1 and a[1].isdigit() else 1
    slots = int(a[2]) if len(a) > 2 and a[2].isdigit() else 1
    dev = int(a[3]) if len(a) > 3 and a[3].isdigit() else 1
    for code in DB.new_keys(label, count, update.effective_user.id, dev, slots):
        await update.message.reply_text(
            premium_emoji(
                f"⚡ <b>𝙆𝙚𝙮 𝙂𝙚𝙣𝙚𝙧𝙖𝙩𝙚𝙙</b>\n\n"
                f"🔑 <code>{code}</code>\n"
                f"👥 {slots} مستخدم · 📱 {dev} جهاز\n"
                f"📦 {DB.DURATIONS.get(label)} يوم\n\n<code>/redeem {code}</code>"
            ),
            parse_mode=ParseMode.HTML)


async def keys_cmd(update: Update, _):
    if not is_admin(update.effective_user.id):
        return
    rows = DB.list_keys()
    if not rows:
        return await update.message.reply_text("لا مفاتيح.")
    out = []
    for r in rows:
        st = "🚫" if r["revoked"] else ("⌛️" if (r["expires_at"] or 0) < time.time() else "✅")
        out.append(f"{st} <code>{r['code']}</code> · {r['label']} · "
                   f"{len(DB.devices_of(r['code']))}/{r.get('slots') or 1}")
    await update.message.reply_text("\n".join(out), parse_mode=ParseMode.HTML)


async def revoke(update, ctx):
    if not is_admin(update.effective_user.id) or not ctx.args:
        return
    ok = DB.revoke_key("".join(ctx.args))
    await update.message.reply_text("🚫 تم الإلغاء." if ok else "❌ غير موجود.")


async def resetdev(update, ctx):
    if not is_admin(update.effective_user.id) or not ctx.args:
        return
    ok = DB.reset_devices("".join(ctx.args))
    await update.message.reply_text("♻️ تم التصفير." if ok else "❌ غير موجود.")


async def _bc(update, ctx, only=None):
    if not is_admin(update.effective_user.id):
        return
    txt = update.message.text.partition(" ")[2]
    if not txt:
        return await update.message.reply_text("أرسل النص.")
    ok = 0
    for r in DB.all_users():
        try:
            if only:
                usr = DB.get_user(r["tg_id"])
                if not usr or DB.effective(usr)["plan"] != only:
                    continue
            await ctx.bot.send_message(r["tg_id"], txt)
            ok += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass
    await update.message.reply_text(f"📢 {ok} وصل.")


async def broadcast(update, ctx):
    await _bc(update, ctx)


async def broadcast_pro(update, ctx):
    await _bc(update, ctx, "pro")


async def broadcast_free(update, ctx):
    await _bc(update, ctx, "free")


async def proxy_toggle(update, _):
    if not is_admin(update.effective_user.id):
        return
    cur = DB.get_bool_setting("proxy_enabled", False)
    DB.set_bool_setting("proxy_enabled", not cur)
    await update.message.reply_text(f"🔧 بروكسي الفحص: {'❌ معطّل' if cur else '✅ مفعّل'}")


# ═══════════════════════════════════════════════════════════════════════
#  callbacks / messages
# ═══════════════════════════════════════════════════════════════════════
async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    d = q.data
    if d.startswith("adm_"):
        return await ADM.handle_admin_callback(update, ctx)
    if d.startswith("sh_"):
        return await SADM.handle(update, ctx)

    await q.answer()
    u = DB.sync_user(q.from_user)
    tg = q.from_user.id

    if d == "home":
        STATE.pop(tg, None)
        SADM.WAIT.discard(tg)
        return await q.edit_message_text(
            premium_emoji(WELCOME + "\n\n" + quota_line(u)),
            parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))
    if d == "cancel":
        STATE.pop(tg, None)
        SADM.WAIT.discard(tg)
        return await q.edit_message_text("تم الإلغاء.", reply_markup=kb_main(tg))
    if d == "me":
        eff = DB.effective(u)
        exp = (time.strftime("%Y-%m-%d", time.localtime(eff["expires_at"]))
               if eff["expires_at"] else "—")
        return await q.edit_message_text(
            premium_emoji(
                f"👤 <b>حسابي</b>\n\n💎 {eff['plan']}\n🔑 <code>"
                f"{html.escape(str(eff['key'] or '—'))}</code>\n📅 {exp}\n\n{quota_line(u)}"
            ),
            parse_mode=ParseMode.HTML, reply_markup=kb_back())
    if d == "prices":
        return await q.edit_message_text(
            premium_emoji(await prices_text()), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("📞 الأدمن", url=ADMIN_CONTACT)],
                 [InlineKeyboardButton("🔙 رجوع", callback_data="home")]]))
    if d == "buy_proxy":
        return await q.edit_message_text(
            premium_emoji(await buy_proxy_text()), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("📞 الأدمن", url=ADMIN_CONTACT)],
                 [InlineKeyboardButton("🔙 رجوع", callback_data="home")]]))
    if d == "help":
        return await q.edit_message_text(
            premium_emoji(WELCOME), parse_mode=ParseMode.HTML,
            reply_markup=kb_back())


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    tg = u["tg_id"]
    t = (update.message.text or "").strip()
    st = STATE.get(tg)

    if tg in SADM.WAIT:
        SADM.WAIT.discard(tg)
        urls = [l.strip() for l in t.splitlines() if l.strip()]
        return await SADM.process_urls(update, ctx, urls, tg)

    if not st:
        return

    if tg in BUSY:
        return await update.message.reply_text("⏳ عندك فحص شغّال.")

    step = st["step"]
    if step == "redeem":
        STATE.pop(tg, None)
        _, msg = DB.redeem(tg, t)
        return await update.message.reply_text(
            premium_emoji(msg), parse_mode=ParseMode.HTML,
            reply_markup=kb_main(tg))
    if step == "shopify_site":
        if " " in t or "." not in t:
            return await update.message.reply_text("رابط غير صحيح.")
        st["site"] = t
        st["step"] = "shopify_file"
        return await update.message.reply_text(
            premium_emoji("📄 أرسل ملف .txt"), parse_mode=ParseMode.HTML,
            reply_markup=kb_cancel())

    if step == "gateway_card":
        STATE.pop(tg, None)
        if not parse_card(normalize_card(t)):
            return await update.message.reply_text(
                premium_emoji("❌ صيغة البطاقة غير صالحة.\nمثال: <code>4242424242424242|12|28|123</code>"),
                parse_mode=ParseMode.HTML)
        return await _run_stripe_single(update, u, normalize_card(t),
                                        cuccio_check_card, "Stripe Auth")

    if step == "stripe_card":
        STATE.pop(tg, None)
        if not parse_card(normalize_card(t)):
            return await update.message.reply_text(
                premium_emoji("❌ صيغة البطاقة غير صالحة.\nمثال: <code>4242424242424242|12|28|123</code>"),
                parse_mode=ParseMode.HTML)
        return await _run_stripe_single(update, u, normalize_card(t),
                                        cuccio_check_card, "Stripe Auth")

    if step == "bkee_card":
        STATE.pop(tg, None)
        if not parse_card(normalize_card(t)):
            return await update.message.reply_text(
                premium_emoji("❌ صيغة البطاقة غير صالحة.\nمثال: <code>4242424242424242|12|28|123</code>"),
                parse_mode=ParseMode.HTML)
        return await _run_stripe_single(update, u, normalize_card(t),
                                        bkee_check_card, "Bkée Stripe Auth")


async def on_doc(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    tg = u["tg_id"]
    doc = update.message.document
    if tg in BUSY:
        return await update.message.reply_text("⏳ مشغول.")
    if not (doc.file_name or "").lower().endswith((".txt", ".csv")):
        return await update.message.reply_text("❌ ملف .txt فقط")
    if doc.file_size and doc.file_size > 5 * 1024 * 1024:
        return await update.message.reply_text("❌ أكبر من 5MB")

    raw = (await (await doc.get_file()).download_as_bytearray()).decode("utf-8", "ignore")

    if tg in SADM.WAIT:
        SADM.WAIT.discard(tg)
        urls = [l.strip() for l in raw.replace("\r", "").splitlines() if l.strip()]
        return await SADM.process_urls(update, ctx, urls, tg)

    st = STATE.get(tg)
    if not st:
        return

    if st["step"] == "gateway_bulk":
        STATE.pop(tg, None)
        cards = _parse_cards_from_raw(raw)
        if not cards:
            return await update.message.reply_text("❌ لا بطاقات صالحة في الملف.")
        return await _run_stripe_bulk(update, u, cards,
                                      cuccio_check_card, "Stripe Auth")

    if st["step"] == "stripe_bulk":
        STATE.pop(tg, None)
        cards = _parse_cards_from_raw(raw)
        if not cards:
            return await update.message.reply_text("❌ لا بطاقات صالحة في الملف.")
        return await _run_stripe_bulk(update, u, cards,
                                      cuccio_check_card, "Stripe Auth")

    if st["step"] == "bkee_bulk":
        STATE.pop(tg, None)
        cards = _parse_cards_from_raw(raw)
        if not cards:
            return await update.message.reply_text("❌ لا بطاقات صالحة في الملف.")
        return await _run_stripe_bulk(update, u, cards,
                                      bkee_check_card, "Bkée Stripe Auth")

    if st["step"] != "shopify_file":
        return
    site = st.get("site")
    STATE.pop(tg, None)
    return await run_bulk(update, u, raw, site or "shopify")


def _parse_cards_from_raw(raw: str) -> List[str]:
    lines = [l.strip() for l in raw.replace("\r", "").splitlines() if l.strip()]
    cards, seen = [], set()
    for l in lines:
        p = parse_card(normalize_card(l))
        if not p:
            continue
        card = "|".join(p)
        if card in seen:
            continue
        seen.add(card)
        cards.append(card)
    return cards


async def on_err(update, ctx):
    log.exception("handler error", exc_info=ctx.error)


async def _post_init(application):
    ADM.set_started(STARTED)
    try:
        application.create_task(SCRAPER.loop())
    except Exception as e:
        log.exception("post_init: %s", e)


def main():
    DB.init()
    log.info("db ready · admins=%s", ADMINS)
    if DB.get_setting("proxy_enabled") is None:
        DB.set_bool_setting("proxy_enabled", False)

    a = Application.builder().token(TOKEN).post_init(_post_init).build()
    for name, fn in [
        ("start", start), ("sh", sh_cmd), ("msh", msh_cmd),
        ("chk", chk_cmd), ("mchk", mchk_cmd),
        ("st", st_cmd), ("stm", stm_cmd),
        ("bk", bk_cmd), ("bkm", bkm_cmd),
        ("redeem", redeem_cmd), ("me", me_cmd), ("ping", ping), ("cancel", cancel),
        ("admin", admin), ("panel", admin), ("stats", stats_cmd), ("addshop", addshop),
        ("genkey", genkey), ("keys", keys_cmd), ("revoke", revoke),
        ("resetdev", resetdev), ("broadcast", broadcast),
        ("broadcast_pro", broadcast_pro), ("broadcast_free", broadcast_free),
        ("proxytoggle", proxy_toggle),
    ]:
        a.add_handler(CommandHandler(name, fn))
    a.add_handler(CallbackQueryHandler(on_button))
    a.add_handler(MessageHandler(filters.Document.ALL, on_doc))
    a.add_handler(MessageHandler(filters.Regex(r"^\."), dot_handler))
    a.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    a.add_error_handler(on_err)

    log.info("polling started · conc=%s", CONC)
    a.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
