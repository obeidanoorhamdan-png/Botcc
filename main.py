"""بوت فحص البطاقات — نسخة نهائية + إدارة متاجر Shopify."""
import asyncio
import html
import io
import logging
import os
import threading
import time

from flask import Flask, jsonify
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)
from werkzeug.serving import make_server

import admin_panel as ADM
import afscv_engine as AF
import bin_lookup
import braintree_engine as BE
import db as DB
import paypal_direct as PPD
import paypal_engine as PPE
import px as PX
import scraper as SCRAPER
import shop_checker as SC
from engine import CREDIT, ShopifyChecker, mask, parse_card

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("bot")

TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/YourChannel")
CHANNEL_NAME = os.getenv("CHANNEL_NAME", "قناتي")
ADMIN_CONTACT = os.getenv("ADMIN_CONTACT", "https://t.me/YourAdmin")
ADMINS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
CONC = int(os.getenv("MAX_CONCURRENT", "20"))
COOL_FREE = int(os.getenv("COOLDOWN_FREE", "20"))
COOL_PRO = int(os.getenv("COOLDOWN_PRO", "0"))
MAX_CARDS = int(os.getenv("MAX_CARDS", "50"))
MAX_PROXIES = int(os.getenv("MAX_PROXIES", "200"))
BULK_TIMEOUT = int(os.getenv("BULK_TIMEOUT", "600"))
SINGLE_TIMEOUT = int(os.getenv("SINGLE_TIMEOUT", "90"))
PROXY_TRIES = int(os.getenv("PROXY_TRIES", "3"))
STARTED = time.time()

SEM = asyncio.Semaphore(CONC)
STATE, LAST, BUSY = {}, {}, set()
CHECKER = ShopifyChecker()
BRAINTREE = BE.BraintreeChecker()
PAYPAL = PPE.PayPalChecker()
PAYPAL_DIRECT = PPD.PayPalDirect()
AFSCV = AF.AfscvChecker()

app = Flask(__name__)


@app.route("/")
@app.route("/health")
def health():
    s = SCRAPER.last_stats()
    return jsonify(status="ok", credit=CREDIT,
                   uptime=round(time.time() - STARTED),
                   scraper=s, last_run=SCRAPER.last_run(),
                   shops_approved=DB.count_shops("approved"))


threading.Thread(
    target=lambda: make_server("0.0.0.0", int(os.getenv("PORT", "8080")), app).serve_forever(),
    daemon=True).start()


def is_admin(uid):
    return uid in ADMINS


def normalize_card(raw):
    if not raw:
        return raw
    s = (str(raw).strip()
         .replace(" ", "")
         .replace(",", "|")
         .replace(":", "|")
         .replace("/", "|")
         .replace(";", "|")
         .replace("\t", "|"))
    parts = [p for p in s.split("|") if p]
    if len(parts) < 4:
        return raw
    num, mm, yy, cvv = parts[0], parts[1], parts[2], parts[3]
    if len(mm) == 1:
        mm = "0" + mm
    if len(yy) == 4:
        yy = yy[2:]
    return f"{num}|{mm}|{yy}|{cvv}"


# ---------------- UI ----------------
def kb_main(uid=None):
    buttons = [
        [InlineKeyboardButton("👤 حسابي", callback_data="me"),
         InlineKeyboardButton("💎 الأسعار", callback_data="prices")],
        [InlineKeyboardButton("🌐 شراء بروكسي", callback_data="buy_proxy"),
         InlineKeyboardButton("📢 قناتي", url=CHANNEL_URL)],
        [InlineKeyboardButton("📞 تواصل مع الأدمن", url=ADMIN_CONTACT),
         InlineKeyboardButton("📖 الأوامر", callback_data="help")],
    ]
    if uid is not None and uid in ADMINS:
        buttons.append([InlineKeyboardButton("🛠 لوحة الأدمن", callback_data="adm_home")])
    return InlineKeyboardMarkup(buttons)


def kb_cancel():
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ إلغاء", callback_data="cancel")]])


def kb_back():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع", callback_data="home")]])


WELCOME = (
    "<b>🤖 بوت فحص البطاقات</b>\n"
    f"<i>{CREDIT}</i>\n\n"
    "<b>📖 الأوامر:</b>\n"
    "🔎 <code>/chk card</code> — Shopify (متجر عشوائي)\n"
    "🔎 <code>/chk shopify card</code> — Shopify (متجر عشوائي)\n"
    "🔎 <code>/chk site.com card</code> — Shopify (متجر محدد)\n"
    "💳 <code>/st card</code> — Braintree\n"
    "💰 <code>/pp card</code> — PayPal\n"
    "💎 <code>/ppd card</code> — PayPal Direct\n"
    "🎯 <code>/af card</code> — afscv\n"
    "📄 <code>/mchk card</code> — Shopify ملف\n"
    "🗂 <code>/mst</code> · <code>/mpp</code> · <code>/mppd</code> · <code>/maf</code>\n"
    "🔑 <code>/redeem</code> — تفعيل مفتاح\n"
    "👤 <code>/me</code> — حسابي"
)


def quota_line(u):
    eff = DB.effective(u)
    if eff["plan"] == "pro":
        return (f"♾️ <b>{DB.remaining(u)}</b>/{DB.PRO_DAILY} · "
                f"<code>{html.escape(eff['key'])}</code>")
    return f"🎁 مجاني · متبقي اليوم: <b>{DB.remaining(u)}</b>/{DB.FREE_DAILY}"


def format_card_result(card, r, bin_info, user_name, proxy_ok, gate_name):
    raw = (r.get("message") or "-")[:80]
    status = r.get("status", "ERROR")
    status_map = {
        "CHARGED": "✅ Charged", "APPROVED": "✅ Live", "LIVE": "✅ Live",
        "3DS": "🔐 3DS", "DECLINED": "❌ Declined", "ERROR": "🛠 Error",
    }
    status_text = status_map.get(status, f"❔ {status}")
    proxy_icon = "🟢" if proxy_ok else "🔴"
    proxy_label = "Live" if proxy_ok else "Direct"
    flag = bin_info.get("country_flag") or ""

    return (
        f"💳 <b>Card :</b> <code>{html.escape(card)}</code>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"🏦 <b>Gate :</b> {html.escape(gate_name)}\n"
        f"📝 <b>Raw :</b> <code>{html.escape(raw)}</code>\n"
        f"📊 <b>Status :</b> {status_text}\n"
        f"⸺⸺⸺⸺⸺\n"
        f"🏛 <b>Bank :</b> {html.escape(bin_info['bank'])}\n"
        f"💳 <b>Type :</b> {html.escape(bin_info['brand'])} · {html.escape(bin_info['type'])}\n"
        f"🌍 <b>Country :</b> {html.escape(bin_info['country'])} {flag}\n"
        f"⸺⸺⸺⸺⸺\n"
        f"👤 <b>User :</b> {html.escape(user_name)}\n"
        f"🌐 <b>Proxy :</b> {proxy_label} {proxy_icon}\n"
        f"⸺⸺⸺⸺⸺"
    )


# ---------------- basic ----------------
async def start(update: Update, _):
    try:
        u = DB.sync_user(update.effective_user)
        await update.message.reply_text(
            WELCOME + "\n\n" + quota_line(u),
            parse_mode=ParseMode.HTML,
            reply_markup=kb_main(update.effective_user.id))
    except Exception as e:
        log.exception("start error: %s", e)


async def me_cmd(update: Update, _):
    try:
        u = DB.sync_user(update.effective_user)
        eff = DB.effective(u)
        exp = time.strftime("%Y-%m-%d", time.localtime(eff["expires_at"])) if eff["expires_at"] else "—"
        count = DB.count_proxies(u["tg_id"])
        txt = (
            f"👤 <b>حسابي</b>\n\n"
            f"🆔 ID: <code>{u['tg_id']}</code>\n"
            f"👤 الاسم: {html.escape(u.get('first_name') or '—')}\n"
            f"📛 اليوزر: @{html.escape(u.get('username') or '—')}\n\n"
            f"💎 <b>الخطة:</b> {eff['plan']}\n"
            f"🔑 <b>المفتاح:</b> <code>{html.escape(str(eff['key'] or '—'))}</code>\n"
            f"📅 <b>ينتهي:</b> {exp}\n"
            f"📱 <b>الأجهزة:</b> {eff['max_devices']}\n"
            f"🌐 <b>البروكسيات المتاحة:</b> {count}\n\n"
            f"{quota_line(u)}"
        )
        await update.message.reply_text(txt, parse_mode=ParseMode.HTML,
                                        reply_markup=kb_main(u["tg_id"]))
    except Exception as e:
        log.exception("me error: %s", e)


async def prices_text():
    txt = "<b>💎 أسعار الاشتراكات</b>\n\n"
    for key, plan in DB.SUBSCRIPTION_PLANS.items():
        txt += f"• <b>{plan['name']}</b> — <b>${plan['price']:.2f}</b> ({plan['days']} يوم)\n"
    txt += "\n📞 للاشتراك: تواصل مع الأدمن"
    return txt


async def buy_proxy_text():
    txt = ("<b>🌐 شراء بروكسيات</b>\n\n"
           "💡 البوت يستخدم بروكسياته تلقائياً — هذه الباقات للاستخدام الخارجي.\n\n")
    for key, pack in DB.PROXY_PACKS.items():
        txt += f"• <b>{pack['name']}</b> — <b>${pack['price']:.2f}</b> ({pack['days']} يوم)\n"
    txt += "\n📞 للشراء: تواصل مع الأدمن"
    return txt


async def help_text():
    return (
        "<b>📖 الأوامر</b>\n\n"
        "🔎 <code>/chk card</code> — Shopify (متجر عشوائي)\n"
        "🔎 <code>/chk shopify card</code> — Shopify (متجر عشوائي)\n"
        "🔎 <code>/chk site.com card</code> — Shopify (متجر محدد)\n"
        "💳 <code>/st card</code> — Braintree\n"
        "💰 <code>/pp card</code> — PayPal\n"
        "💎 <code>/ppd card</code> — PayPal Direct\n"
        "🎯 <code>/af card</code> — afscv\n"
        "📄 <code>/mchk</code> — Shopify ملف\n"
        "🗂 <code>/mst</code> · <code>/mpp</code> · <code>/mppd</code> · <code>/maf</code>\n"
        "🔑 <code>/redeem</code> — تفعيل مفتاح\n"
        "👤 <code>/me</code> — حسابي"
    )


async def redeem_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    DB.sync_user(update.effective_user)
    if not ctx.args:
        STATE[update.effective_user.id] = {"step": "redeem"}
        return await update.message.reply_text("🔑 أرسل المفتاح:", reply_markup=kb_cancel())
    raw = "".join(ctx.args)
    ok, msg = DB.redeem(update.effective_user.id, raw)
    await update.message.reply_text(msg, parse_mode=ParseMode.HTML,
                                    reply_markup=kb_main(update.effective_user.id))


async def channel(update: Update, _):
    await update.message.reply_text(f"📢 {CHANNEL_URL}", disable_web_page_preview=True)


async def ping(update: Update, _):
    await update.message.reply_text(f"🏓 {round(time.time() - STARTED)}s")


async def cancel(update: Update, _):
    STATE.pop(update.effective_user.id, None)
    await update.message.reply_text("تم الإلغاء.",
                                    reply_markup=kb_main(update.effective_user.id))


# ---------------- proxy ----------------
async def proxy_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    if not is_admin(u["tg_id"]):
        return await update.message.reply_text(
            "🌐 البروكسيات تُدار من قبل الإدارة.\n📞 تواصل مع الأدمن.",
            reply_markup=kb_main(u["tg_id"]))
    rows = DB.proxies_of(u["tg_id"])
    head = f"🌐 <b>بروكسياتك (أدمن)</b> — {len(rows)}/{MAX_PROXIES}\n"
    if not rows:
        text = head + "\nلا يوجد."
    else:
        body = "\n".join(
            f"<code>{i + 1}. {html.escape(r['host'])}:{r['port']}</code> · {r['latency']}ms"
            for i, r in enumerate(rows[:20]))
        text = head + "\n" + body
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


# ---------------- shops admin ----------------
async def addshop_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not ctx.args:
        return await update.message.reply_text(
            "📖 <code>/addshop site.myshopify.com</code>",
            parse_mode=ParseMode.HTML)
    url = ctx.args[0].strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    m = await update.message.reply_text(
        f"🔍 <b>فحص المتجر...</b>\n<code>{html.escape(url)}</code>",
        parse_mode=ParseMode.HTML)

    shop = DB.add_shop(url, update.effective_user.id)
    result = await SC.check_shop(url)
    DB.update_shop_check(
        shop["id"], result["ok"],
        result["product_count"], result["has_direct_payment"],
        result["price_min"], result["price_max"], result["currency"],
        result["sample_product"], result["reason"])

    if result["ok"]:
        txt = (
            f"✅ <b>متجر صالح!</b>\n\n"
            f"🌐 <code>{html.escape(url)}</code>\n"
            f"📦 المنتجات: {result['product_count']}\n"
            f"💳 دفع مباشر: {'✅' if result['has_direct_payment'] else '❌'}\n"
            f"💰 السعر: ${result['price_min']:.0f}-${result['price_max']:.0f} {result['currency']}\n"
            f"📝 {html.escape(result['sample_product'])}\n\n"
            f"هل تريد حفظه؟"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ حفظ", callback_data=f"shop_save:{shop['id']}"),
             InlineKeyboardButton("❌ تخطي", callback_data=f"shop_del:{shop['id']}")],
        ])
    else:
        txt = (
            f"❌ <b>متجر غير صالح</b>\n\n"
            f"🌐 <code>{html.escape(url)}</code>\n"
            f"📝 السبب: {html.escape(result['reason'])}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🗑 حذف", callback_data=f"shop_del:{shop['id']}")],
        ])
    await m.edit_text(txt, parse_mode=ParseMode.HTML, reply_markup=kb)


async def addshops_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if ctx.args:
        return await _process_shop_urls(update, ctx.args)
    STATE[update.effective_user.id] = {"step": "addshops"}
    await update.message.reply_text(
        "📥 <b>أرسل قائمة روابط المتاجر</b>\n\n"
        "• رابط في كل سطر\n"
        "• أو ملف .txt\n\n"
        "سأفحصها واحداً تلو الآخر وأخبرك بالصالح فقط.",
        parse_mode=ParseMode.HTML,
        reply_markup=kb_cancel())


async def _process_shop_urls(update: Update, urls: list):
    cleaned = []
    seen = set()
    for u in urls:
        u = str(u).strip()
        if not u:
            continue
        if not u.startswith(("http://", "https://")):
            u = "https://" + u
        u = u.rstrip("/")
        if u not in seen:
            seen.add(u)
            cleaned.append(u)

    if not cleaned:
        return await update.message.reply_text("❌ لا روابط صالحة.")

    total = len(cleaned)
    msg = await update.message.reply_text(
        f"🔍 <b>فحص {total} متجر...</b>\n"
        f"⏳ قد يستغرق {total * 15} ثانية تقريباً.",
        parse_mode=ParseMode.HTML)

    good = []
    bad = []
    done = 0

    for url in cleaned:
        done += 1
        try:
            shop = DB.add_shop(url, update.effective_user.id)
        except Exception:
            continue

        try:
            result = await SC.check_shop(url)
        except Exception as e:
            result = {"ok": False, "reason": type(e).__name__,
                      "product_count": 0, "has_direct_payment": False,
                      "price_min": 0, "price_max": 0, "currency": "USD",
                      "sample_product": ""}

        try:
            DB.update_shop_check(
                shop["id"], result["ok"],
                result["product_count"], result["has_direct_payment"],
                result["price_min"], result["price_max"], result["currency"],
                result["sample_product"], result["reason"])
        except Exception:
            pass

        if result["ok"]:
            good.append((url, result))
        else:
            bad.append((url, result["reason"]))

        if done % 3 == 0 or done == total:
            txt = (
                f"🔍 <b>فحص {done}/{total}...</b>\n\n"
                f"✅ صالح: {len(good)}\n"
                f"❌ فاشل: {len(bad)}"
            )
            try:
                await msg.edit_text(txt, parse_mode=ParseMode.HTML)
            except Exception:
                pass

    report = [f"<b>📊 النتائج</b>\n", f"📦 المجموع: {total}",
              f"✅ صالح: {len(good)}", f"❌ فاشل: {len(bad)}\n"]

    if good:
        report.append("<b>✅ الصالح:</b>")
        for url, res in good:
            report.append(
                f"• <code>{html.escape(url)}</code>\n"
                f"   📦 {res['product_count']} · "
                f"💳 {res['has_direct_payment']} · "
                f"💰 ${res['price_min']:.0f}-${res['price_max']:.0f}")
        report.append("")

    if bad:
        report.append("<b>❌ الفاشل:</b>")
        for url, reason in bad[:10]:
            report.append(f"• <code>{html.escape(url)}</code> — {html.escape(reason)}")
        if len(bad) > 10:
            report.append(f"... و {len(bad) - 10} أخرى")

    report.append("\n💡 <b>احفظ الصالح:</b>")
    report.append("<code>/saveshops</code> — يحفظ كل الصالح")

    await msg.edit_text("\n".join(report)[:4000],
                        parse_mode=ParseMode.HTML,
                        reply_markup=kb_main(update.effective_user.id))


async def saveshops_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    pending = DB.list_shops(status="pending", limit=1000)
    saved = 0
    for s in pending:
        if s.get("product_count", 0) >= 3 and s.get("has_direct_payment"):
            DB.approve_shop(s["id"])
            saved += 1
    await update.message.reply_text(
        f"✅ <b>تم الحفظ</b>\n\n"
        f"📦 المحفوظ: {saved}\n"
        f"📊 المعتمدة الآن: {DB.count_shops('approved')}",
        parse_mode=ParseMode.HTML)


async def shops_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    approved = DB.count_shops("approved")
    pending = DB.count_shops("pending")
    rejected = DB.count_shops("rejected")
    txt = (
        f"🏪 <b>المتاجر</b>\n\n"
        f"✅ معتمدة: <b>{approved}</b>\n"
        f"⏳ معلقة: <b>{pending}</b>\n"
        f"❌ مرفوضة: <b>{rejected}</b>\n"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 معتمدة", callback_data="shops_list:approved"),
         InlineKeyboardButton("⏳ معلقة", callback_data="shops_list:pending")],
        [InlineKeyboardButton("❌ مرفوضة", callback_data="shops_list:rejected")],
        [InlineKeyboardButton("🔄 فحص الكل", callback_data="shops_recheck")],
    ])
    await update.message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=kb)


async def recheck_shops_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    shops = DB.list_shops(limit=1000)
    if not shops:
        return await update.message.reply_text("لا متاجر.")
    m = await update.message.reply_text(f"🔄 فحص {len(shops)} متجر...")
    ok_count = 0
    for s in shops:
        result = await SC.check_shop(s["url"])
        DB.update_shop_check(
            s["id"], result["ok"], result["product_count"],
            result["has_direct_payment"], result["price_min"],
            result["price_max"], result["currency"],
            result["sample_product"], result["reason"])
        if result["ok"]:
            ok_count += 1
    await m.edit_text(
        f"✅ تم الفحص\n\n📊 صالح: {ok_count}/{len(shops)}",
        parse_mode=ParseMode.HTML)


async def proxy_toggle_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    current = DB.get_bool_setting("proxy_enabled", False)
    DB.set_bool_setting("proxy_enabled", not current)
    new_state = not current
    icon = "✅ مفعّل" if new_state else "❌ معطّل"
    await update.message.reply_text(
        f"🔧 <b>البروكسي للفحص:</b> {icon}",
        parse_mode=ParseMode.HTML)


# ---------------- messages ----------------
async def push_hit(bot, user_tg, r):
    return


ICONS = {"CHARGED": "✅", "APPROVED": "⚡", "LIVE": "⚡", "3DS": "🔐",
         "DECLINED": "❌", "UNKNOWN": "⚠️", "ERROR": "🛠"}
PROXY_ERRORS = ("proxy", "connection", "disconnected", "aborted", "tunnel",
                "remote end", "timeout", "مهلة")


def is_proxy_error(r):
    if r.get("status") != "ERROR":
        return False
    msg = (r.get("message") or "").lower()
    return any(k in msg for k in PROXY_ERRORS)


def progress_bar(done, total, width=20):
    if total <= 0:
        return "░" * width
    filled = int(width * done / total)
    return "▓" * filled + "░" * (width - filled)


def cool(uid, plan="free"):
    cooldown = COOL_PRO if plan == "pro" else COOL_FREE
    if cooldown <= 0:
        LAST[uid] = time.time()
        return 0
    left = int(cooldown - (time.time() - LAST.get(uid, 0)))
    if left > 0:
        return left
    LAST[uid] = time.time()
    return 0


async def gate(update, u, n):
    eff = DB.effective(u)
    plan = eff["plan"]
    if plan == "free":
        if (l := cool(u["tg_id"], "free")):
            await update.message.reply_text(f"⏳ انتظر {l} ثانية.")
            return None
    rem = DB.remaining(u)
    if rem is not None and rem <= 0:
        lim = DB.PRO_DAILY if plan == "pro" else DB.FREE_DAILY
        await update.message.reply_text(
            f"🚫 انتهت كوتا اليوم ({lim}).\n🔑 فعّل مفتاح عبر /redeem",
            reply_markup=kb_main(u["tg_id"]))
        return None
    if rem is not None and n > rem:
        return rem
    return n


def get_user_name(u):
    fn = u.get("first_name") or ""
    un = u.get("username") or ""
    if fn and un:
        return f"{fn} • @{un}"
    return fn or (f"@{un}" if un else str(u.get("tg_id", "")))


async def run_check_with_fallback(check_fn, u, card):
    use_proxy = DB.get_bool_setting("proxy_enabled", False)
    rows = DB.proxies_of(u["tg_id"]) if use_proxy else []
    last_r = None
    if rows:
        tries = min(PROXY_TRIES, len(rows))
        for i in range(tries):
            px = PX.POOL.next(u["tg_id"], rows)
            if not px:
                continue
            try:
                r = await asyncio.wait_for(check_fn(proxy=px["url"]),
                                           timeout=SINGLE_TIMEOUT)
            except asyncio.TimeoutError:
                r = {"status": "ERROR", "message": "مهلة", "card": card,
                     "elapsed": SINGLE_TIMEOUT, "proxy": px["url"]}
            except Exception as e:
                r = {"status": "ERROR", "message": f"{type(e).__name__}",
                     "card": card, "elapsed": 0, "proxy": px["url"]}
            is_fail = is_proxy_error(r)
            DB.report_proxy(px["id"], not is_fail)
            last_r = r
            if not is_fail:
                return r, True

    try:
        r = await asyncio.wait_for(check_fn(proxy=None), timeout=SINGLE_TIMEOUT)
    except asyncio.TimeoutError:
        r = {"status": "ERROR", "message": "مهلة", "card": card,
             "elapsed": SINGLE_TIMEOUT, "proxy": "direct"}
    except Exception as e:
        r = {"status": "ERROR", "message": f"{type(e).__name__}",
             "card": card, "elapsed": 0, "proxy": "direct"}
    return r, False


# ---------------- Shopify ----------------
async def run_single_shopify(update, u, site, card, mode):
    if not await gate(update, u, 1):
        return
    BUSY.add(u["tg_id"])
    try:
        p = parse_card(normalize_card(card))
        if not p:
            return await update.message.reply_text("❌ صيغة البطاقة غير صالحة.")
        if site.lower() in ("shopify", "shop", "random"):
            shop = DB.get_random_shop()
            if not shop:
                return await update.message.reply_text("❌ لا يوجد متجر متاح حالياً.")
            site = shop["url"]
            DB.mark_shop_used(shop["id"])
        bin_info = await bin_lookup.lookup(p[0][:6])
        user_name = get_user_name(u)
        m = await update.message.reply_text(
            f"⚡ <b>𝗖𝗵𝗲𝗰𝗸𝗶𝗻𝗴 𝗖𝗖...</b>\n\n"
            f"⚡ <b>𝗖𝗖:</b> <code>{html.escape(mask(card))}</code>\n"
            f"⚡ <b>𝗣𝗿𝗼𝗰𝗲𝘀𝘀𝗶𝗻𝗴 𝘄𝗶𝘁𝗵 𝗴𝗮𝘁𝗲𝘄𝗮𝘆...</b>",
            parse_mode=ParseMode.HTML)
        async def check_fn(proxy=None):
            return await CHECKER.check(site, *p, mode=mode,
                                       proxy=proxy, log=log.info)
        r, proxy_ok = await run_check_with_fallback(check_fn, u, card)
        DB.add_usage(u["tg_id"], 1)
        gate_name = f"Shopify Payments [{r.get('price') or 'N/A'}]"
        txt = format_card_result(card, r, bin_info, user_name, proxy_ok, gate_name)
        txt += f"\n\n{quota_line(DB.get_user(u['tg_id']))}"
        await m.edit_text(txt, parse_mode=ParseMode.HTML,
                          reply_markup=kb_main(u["tg_id"]),
                          disable_web_page_preview=True)
    finally:
        BUSY.discard(u["tg_id"])


async def run_bulk_shopify(update, u, site, raw, mode):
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
        cards.append("|".join(p))
    if not cards:
        return await update.message.reply_text("❌ لا بطاقات صالحة.")
    allowed = await gate(update, u, len(cards))
    if not allowed:
        return
    note = ""
    if allowed < len(cards):
        note = f"\n⚠️ الكوتا تسمح بـ{allowed} فقط."
        cards = cards[:allowed]
    if len(cards) > MAX_CARDS:
        cards = cards[:MAX_CARDS]
        note += f"\n⚠️ الحد {MAX_CARDS}."
    tg = u["tg_id"]
    BUSY.add(tg)
    total = len(cards)
    msg = await update.message.reply_text(
        f"📊 <b>Shopify — {total} بطاقة</b>\n"
        f"{progress_bar(0, total)} 0%\n⏱ بانتظار أول نتيجة...{note}",
        parse_mode=ParseMode.HTML)
    res, done, last, t0 = [], 0, 0.0, time.time()

    async def one(c):
        p = parse_card(normalize_card(c))
        if not p:
            return {"status": "ERROR", "message": "صيغة غير صالحة",
                    "card": c, "elapsed": 0, "proxy": "-"}
        if site.lower() in ("shopify", "shop", "random"):
            shop = DB.get_random_shop()
            if not shop:
                return {"status": "ERROR", "message": "لا متجر", "card": c,
                        "elapsed": 0, "proxy": "-"}
            actual_site = shop["url"]
            DB.mark_shop_used(shop["id"])
        else:
            actual_site = site
        async def check_fn(proxy=None):
            return await CHECKER.check(actual_site, *p, mode=mode,
                                       proxy=proxy, log=log.info)
        try:
            r, _ = await run_check_with_fallback(check_fn, u, c)
            return r
        except Exception as e:
            return {"status": "ERROR", "message": f"{type(e).__name__}",
                    "card": c, "elapsed": 0, "proxy": "-"}

    tasks = [asyncio.create_task(one(c)) for c in cards]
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
                elapsed = now - t0
                speed = done / elapsed if elapsed > 0 else 0
                eta = int((total - done) / speed) if speed > 0 else 0
                board = (f"📊 <b>Shopify</b> — {done}/{total}\n"
                         f"{progress_bar(done, total)} {pct}%\n"
                         f"✅ {c.get('CHARGED', 0)} · ⚡ {c.get('APPROVED', 0) + c.get('LIVE', 0)}\n"
                         f"🔐 {c.get('3DS', 0)} · ❌ {c.get('DECLINED', 0)} · 🛠 {c.get('ERROR', 0)}\n"
                         f"⚡ {speed:.1f}/s · ⏱ ~{eta}s")
                try:
                    await msg.edit_text(board, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            if now - t0 > BULK_TIMEOUT:
                for t in tasks:
                    t.cancel()
                break
    finally:
        BUSY.discard(tg)

    hits = [r for r in res if r["status"] in ("CHARGED", "APPROVED", "LIVE", "3DS")]
    c = {}
    for x in res:
        c[x["status"]] = c.get(x["status"], 0) + 1
    summary = f"<b>📊 خلاصة</b> — {total}\n" + " · ".join(
        f"{ICONS.get(k, '❔')} {k}: <b>{v}</b>" for k, v in sorted(c.items()))
    if bad:
        summary += f"\nسطور خربانة: {bad}"
    await msg.edit_text(summary, parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if hits:
        body = "\n".join(f"{r['card']}|{r['status']}|{r.get('message') or '-'}|{r.get('order') or '-'}"
                         for r in hits)
        await update.message.reply_document(
            document=io.BytesIO(body.encode()), filename=f"shopify_hits_{stamp}.txt",
            caption=f"✅ {len(hits)} صابة — {CREDIT}")


# ---------------- Braintree ----------------
async def run_single_braintree(update, u, card):
    if not await gate(update, u, 1):
        return
    BUSY.add(u["tg_id"])
    try:
        p = BE.parse_card(card)
        if not p:
            return await update.message.reply_text("❌ صيغة البطاقة غير صالحة.")
        bin_info = await bin_lookup.lookup(p["cc"][:6])
        user_name = get_user_name(u)
        m = await update.message.reply_text(
            f"⚡ <b>𝗖𝗵𝗲𝗰𝗸𝗶𝗻𝗴 𝗖𝗖...</b>\n\n"
            f"⚡ <b>𝗖𝗖:</b> <code>{html.escape(mask(card))}</code>\n"
            f"⚡ <b>𝗣𝗿𝗼𝗰𝗲𝘀𝘀𝗶𝗻𝗴 𝘄𝗶𝘁𝗵 𝗴𝗮𝘁𝗲𝘄𝗮𝘆...</b>",
            parse_mode=ParseMode.HTML)
        async def check_fn(proxy=None):
            return await BRAINTREE.check(p["cc"], p["mm"], p["yy"], p["cvv"],
                                         proxy=proxy, log=log.info)
        r, proxy_ok = await run_check_with_fallback(check_fn, u, card)
        DB.add_usage(u["tg_id"], 1)
        txt = format_card_result(card, r, bin_info, user_name, proxy_ok, "Braintree $1")
        txt += f"\n\n{quota_line(DB.get_user(u['tg_id']))}"
        await m.edit_text(txt, parse_mode=ParseMode.HTML,
                          reply_markup=kb_main(u["tg_id"]),
                          disable_web_page_preview=True)
    finally:
        BUSY.discard(u["tg_id"])


async def run_bulk_braintree(update, u, raw):
    lines = [l.strip() for l in raw.replace("\r", "").splitlines() if l.strip()]
    cards, seen, bad = [], set(), 0
    for l in lines:
        p = BE.parse_card(l)
        if not p:
            bad += 1
            continue
        if p["cc"] in seen:
            continue
        seen.add(p["cc"])
        cards.append(p)
    if not cards:
        return await update.message.reply_text("❌ لا بطاقات صالحة.")
    allowed = await gate(update, u, len(cards))
    if not allowed:
        return
    note = ""
    if allowed < len(cards):
        note = f"\n⚠️ الكوتا تسمح بـ{allowed} فقط."
        cards = cards[:allowed]
    if len(cards) > MAX_CARDS:
        cards = cards[:MAX_CARDS]
        note += f"\n⚠️ الحد {MAX_CARDS}."
    tg = u["tg_id"]
    BUSY.add(tg)
    total = len(cards)
    msg = await update.message.reply_text(
        f"💳 <b>Braintree — {total} بطاقة</b>\n"
        f"{progress_bar(0, total)} 0%\n⏱ بانتظار أول نتيجة...{note}",
        parse_mode=ParseMode.HTML)
    res, done, last, t0 = [], 0, 0.0, time.time()

    async def one(c):
        card_str = f"{c['cc']}|{c['mm']}|{c['yy']}|{c['cvv']}"
        async def check_fn(proxy=None):
            return await BRAINTREE.check(c["cc"], c["mm"], c["yy"], c["cvv"],
                                         proxy=proxy, log=log.info)
        try:
            r, _ = await run_check_with_fallback(check_fn, u, card_str)
            return r
        except Exception as e:
            return {"status": "ERROR", "message": f"{type(e).__name__}",
                    "card": card_str, "elapsed": 0, "proxy": "-"}

    tasks = [asyncio.create_task(one(c)) for c in cards]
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
                elapsed = now - t0
                speed = done / elapsed if elapsed > 0 else 0
                eta = int((total - done) / speed) if speed > 0 else 0
                board = (f"💳 <b>Braintree</b> — {done}/{total}\n"
                         f"{progress_bar(done, total)} {pct}%\n"
                         f"✅ {c.get('CHARGED', 0)} · ⚡ {c.get('APPROVED', 0) + c.get('LIVE', 0)}\n"
                         f"🔐 {c.get('3DS', 0)} · ❌ {c.get('DECLINED', 0)} · 🛠 {c.get('ERROR', 0)}\n"
                         f"⚡ {speed:.1f}/s · ⏱ ~{eta}s")
                try:
                    await msg.edit_text(board, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            if now - t0 > BULK_TIMEOUT:
                for t in tasks:
                    t.cancel()
                break
    finally:
        BUSY.discard(tg)

    hits = [r for r in res if r["status"] in ("CHARGED", "APPROVED", "LIVE", "3DS")]
    c = {}
    for x in res:
        c[x["status"]] = c.get(x["status"], 0) + 1
    summary = f"<b>💳 Braintree — خلاصة</b> — {total}\n" + " · ".join(
        f"{ICONS.get(k, '❔')} {k}: <b>{v}</b>" for k, v in sorted(c.items()))
    if bad:
        summary += f"\nسطور خربانة: {bad}"
    await msg.edit_text(summary, parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if hits:
        body = "\n".join(f"{r['card']}|{r['status']}|{r.get('message') or '-'}"
                         for r in hits)
        await update.message.reply_document(
            document=io.BytesIO(body.encode()),
            filename=f"braintree_hits_{stamp}.txt",
            caption=f"✅ {len(hits)} صابة Braintree — {CREDIT}")


# ---------------- PayPal ----------------
async def run_single_paypal(update, u, card):
    if not await gate(update, u, 1):
        return
    BUSY.add(u["tg_id"])
    try:
        p = PPE.parse_card(card)
        if not p:
            return await update.message.reply_text("❌ صيغة البطاقة غير صالحة.")
        bin_info = await bin_lookup.lookup(p["cc"][:6])
        user_name = get_user_name(u)
        m = await update.message.reply_text(
            f"⚡ <b>𝗖𝗵𝗲𝗰𝗸𝗶𝗻𝗴 𝗖𝗖...</b>\n\n"
            f"⚡ <b>𝗖𝗖:</b> <code>{html.escape(mask(card))}</code>\n"
            f"⚡ <b>𝗣𝗿𝗼𝗰𝗲𝘀𝘀𝗶𝗻𝗴 𝘄𝗶𝘁𝗵 𝗴𝗮𝘁𝗲𝘄𝗮𝘆...</b>",
            parse_mode=ParseMode.HTML)
        async def check_fn(proxy=None):
            return await PAYPAL.check(p["cc"], p["mm"], p["yy"], p["cvv"],
                                      proxy=proxy, log=log.info)
        r, proxy_ok = await run_check_with_fallback(check_fn, u, card)
        DB.add_usage(u["tg_id"], 1)
        txt = format_card_result(card, r, bin_info, user_name, proxy_ok, PPE.GATE_NAME)
        txt += f"\n\n{quota_line(DB.get_user(u['tg_id']))}"
        await m.edit_text(txt, parse_mode=ParseMode.HTML,
                          reply_markup=kb_main(u["tg_id"]),
                          disable_web_page_preview=True)
    finally:
        BUSY.discard(u["tg_id"])


async def run_bulk_paypal(update, u, raw):
    lines = [l.strip() for l in raw.replace("\r", "").splitlines() if l.strip()]
    cards, seen, bad = [], set(), 0
    for l in lines:
        p = PPE.parse_card(l)
        if not p:
            bad += 1
            continue
        if p["cc"] in seen:
            continue
        seen.add(p["cc"])
        cards.append(p)
    if not cards:
        return await update.message.reply_text("❌ لا بطاقات صالحة.")
    allowed = await gate(update, u, len(cards))
    if not allowed:
        return
    note = ""
    if allowed < len(cards):
        note = f"\n⚠️ الكوتا تسمح بـ{allowed} فقط."
        cards = cards[:allowed]
    if len(cards) > MAX_CARDS:
        cards = cards[:MAX_CARDS]
        note += f"\n⚠️ الحد {MAX_CARDS}."
    tg = u["tg_id"]
    BUSY.add(tg)
    total = len(cards)
    msg = await update.message.reply_text(
        f"💰 <b>PayPal — {total} بطاقة</b>\n"
        f"{progress_bar(0, total)} 0%\n⏱ بانتظار أول نتيجة...{note}",
        parse_mode=ParseMode.HTML)
    res, done, last, t0 = [], 0, 0.0, time.time()

    async def one(c):
        card_str = f"{c['cc']}|{c['mm']}|{c['yy']}|{c['cvv']}"
        async def check_fn(proxy=None):
            return await PAYPAL.check(c["cc"], c["mm"], c["yy"], c["cvv"],
                                      proxy=proxy, log=log.info)
        try:
            r, _ = await run_check_with_fallback(check_fn, u, card_str)
            return r
        except Exception as e:
            return {"status": "ERROR", "message": f"{type(e).__name__}",
                    "card": card_str, "elapsed": 0, "proxy": "-"}

    tasks = [asyncio.create_task(one(c)) for c in cards]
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
                elapsed = now - t0
                speed = done / elapsed if elapsed > 0 else 0
                eta = int((total - done) / speed) if speed > 0 else 0
                board = (f"💰 <b>PayPal</b> — {done}/{total}\n"
                         f"{progress_bar(done, total)} {pct}%\n"
                         f"✅ {c.get('CHARGED', 0)} · ⚡ {c.get('APPROVED', 0) + c.get('LIVE', 0)}\n"
                         f"🔐 {c.get('3DS', 0)} · ❌ {c.get('DECLINED', 0)} · 🛠 {c.get('ERROR', 0)}\n"
                         f"⚡ {speed:.1f}/s · ⏱ ~{eta}s")
                try:
                    await msg.edit_text(board, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            if now - t0 > BULK_TIMEOUT:
                for t in tasks:
                    t.cancel()
                break
    finally:
        BUSY.discard(tg)

    hits = [r for r in res if r["status"] in ("CHARGED", "APPROVED", "LIVE", "3DS")]
    c = {}
    for x in res:
        c[x["status"]] = c.get(x["status"], 0) + 1
    summary = f"<b>💰 PayPal — خلاصة</b> — {total}\n" + " · ".join(
        f"{ICONS.get(k, '❔')} {k}: <b>{v}</b>" for k, v in sorted(c.items()))
    if bad:
        summary += f"\nسطور خربانة: {bad}"
    await msg.edit_text(summary, parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if hits:
        body = "\n".join(f"{r['card']}|{r['status']}|{r.get('message') or '-'}"
                         for r in hits)
        await update.message.reply_document(
            document=io.BytesIO(body.encode()),
            filename=f"paypal_hits_{stamp}.txt",
            caption=f"✅ {len(hits)} صابة PayPal — {CREDIT}")


# ---------------- PayPal Direct ----------------
async def run_single_paypal_direct(update, u, card):
    if not await gate(update, u, 1):
        return
    BUSY.add(u["tg_id"])
    try:
        p = PPD.parse_card(card)
        if not p:
            return await update.message.reply_text("❌ صيغة البطاقة غير صالحة.")
        bin_info = await bin_lookup.lookup(p["cc"][:6])
        user_name = get_user_name(u)
        m = await update.message.reply_text(
            f"⚡ <b>𝗖𝗵𝗲𝗰𝗸𝗶𝗻𝗴 𝗖𝗖...</b>\n\n"
            f"⚡ <b>𝗖𝗖:</b> <code>{html.escape(mask(card))}</code>\n"
            f"⚡ <b>𝗣𝗿𝗼𝗰𝗲𝘀𝘀𝗶𝗻𝗴 𝘄𝗶𝘁𝗵 𝗴𝗮𝘁𝗲𝘄𝗮𝘆...</b>",
            parse_mode=ParseMode.HTML)
        async def check_fn(proxy=None):
            return await PAYPAL_DIRECT.check(p["cc"], p["mm"], p["yy"], p["cvv"],
                                             proxy=proxy, log=log.info)
        r, proxy_ok = await run_check_with_fallback(check_fn, u, card)
        DB.add_usage(u["tg_id"], 1)
        txt = format_card_result(card, r, bin_info, user_name, proxy_ok, "PayPal Direct")
        txt += f"\n\n{quota_line(DB.get_user(u['tg_id']))}"
        await m.edit_text(txt, parse_mode=ParseMode.HTML,
                          reply_markup=kb_main(u["tg_id"]),
                          disable_web_page_preview=True)
    finally:
        BUSY.discard(u["tg_id"])


async def run_bulk_paypal_direct(update, u, raw):
    lines = [l.strip() for l in raw.replace("\r", "").splitlines() if l.strip()]
    cards, seen, bad = [], set(), 0
    for l in lines:
        p = PPD.parse_card(l)
        if not p:
            bad += 1
            continue
        if p["cc"] in seen:
            continue
        seen.add(p["cc"])
        cards.append(p)
    if not cards:
        return await update.message.reply_text("❌ لا بطاقات صالحة.")
    allowed = await gate(update, u, len(cards))
    if not allowed:
        return
    note = ""
    if allowed < len(cards):
        note = f"\n⚠️ الكوتا تسمح بـ{allowed} فقط."
        cards = cards[:allowed]
    if len(cards) > MAX_CARDS:
        cards = cards[:MAX_CARDS]
        note += f"\n⚠️ الحد {MAX_CARDS}."
    tg = u["tg_id"]
    BUSY.add(tg)
    total = len(cards)
    msg = await update.message.reply_text(
        f"💎 <b>PayPal Direct — {total} بطاقة</b>\n"
        f"{progress_bar(0, total)} 0%\n⏱ بانتظار أول نتيجة...{note}",
        parse_mode=ParseMode.HTML)
    res, done, last, t0 = [], 0, 0.0, time.time()

    async def one(c):
        card_str = f"{c['cc']}|{c['mm']}|{c['yy']}|{c['cvv']}"
        async def check_fn(proxy=None):
            return await PAYPAL_DIRECT.check(c["cc"], c["mm"], c["yy"], c["cvv"],
                                             proxy=proxy, log=log.info)
        try:
            r, _ = await run_check_with_fallback(check_fn, u, card_str)
            return r
        except Exception as e:
            return {"status": "ERROR", "message": f"{type(e).__name__}",
                    "card": card_str, "elapsed": 0, "proxy": "-"}

    tasks = [asyncio.create_task(one(c)) for c in cards]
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
                elapsed = now - t0
                speed = done / elapsed if elapsed > 0 else 0
                eta = int((total - done) / speed) if speed > 0 else 0
                board = (f"💎 <b>PayPal Direct</b> — {done}/{total}\n"
                         f"{progress_bar(done, total)} {pct}%\n"
                         f"✅ {c.get('CHARGED', 0)} · ⚡ {c.get('APPROVED', 0) + c.get('LIVE', 0)}\n"
                         f"🔐 {c.get('3DS', 0)} · ❌ {c.get('DECLINED', 0)} · 🛠 {c.get('ERROR', 0)}\n"
                         f"⚡ {speed:.1f}/s · ⏱ ~{eta}s")
                try:
                    await msg.edit_text(board, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            if now - t0 > BULK_TIMEOUT:
                for t in tasks:
                    t.cancel()
                break
    finally:
        BUSY.discard(tg)

    hits = [r for r in res if r["status"] in ("CHARGED", "APPROVED", "LIVE", "3DS")]
    c = {}
    for x in res:
        c[x["status"]] = c.get(x["status"], 0) + 1
    summary = f"<b>💎 PayPal Direct — خلاصة</b> — {total}\n" + " · ".join(
        f"{ICONS.get(k, '❔')} {k}: <b>{v}</b>" for k, v in sorted(c.items()))
    if bad:
        summary += f"\nسطور خربانة: {bad}"
    await msg.edit_text(summary, parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if hits:
        body = "\n".join(f"{r['card']}|{r['status']}|{r.get('message') or '-'}"
                         for r in hits)
        await update.message.reply_document(
            document=io.BytesIO(body.encode()),
            filename=f"paypal_direct_hits_{stamp}.txt",
            caption=f"✅ {len(hits)} صابة PayPal Direct — {CREDIT}")


# ---------------- afscv ----------------
async def run_single_afscv(update, u, card):
    if not await gate(update, u, 1):
        return
    BUSY.add(u["tg_id"])
    try:
        p = AF.parse_card(card)
        if not p:
            return await update.message.reply_text("❌ صيغة البطاقة غير صالحة.")
        bin_info = await bin_lookup.lookup(p["cc"][:6])
        user_name = get_user_name(u)
        m = await update.message.reply_text(
            f"⚡ <b>𝗖𝗵𝗲𝗰𝗸𝗶𝗻𝗴 𝗖𝗖...</b>\n\n"
            f"⚡ <b>𝗖𝗖:</b> <code>{html.escape(mask(card))}</code>\n"
            f"⚡ <b>𝗣𝗿𝗼𝗰𝗲𝘀𝘀𝗶𝗻𝗴 𝘄𝗶𝘁𝗵 𝗴𝗮𝘁𝗲𝘄𝗮𝘆...</b>",
            parse_mode=ParseMode.HTML)
        async def check_fn(proxy=None):
            return await AFSCV.check(p["cc"], p["mm"], p["yy"], p["cvv"],
                                     proxy=proxy, log=log.info)
        r, proxy_ok = await run_check_with_fallback(check_fn, u, card)
        DB.add_usage(u["tg_id"], 1)
        txt = format_card_result(card, r, bin_info, user_name, proxy_ok, AF.GATE_NAME)
        txt += f"\n\n{quota_line(DB.get_user(u['tg_id']))}"
        await m.edit_text(txt, parse_mode=ParseMode.HTML,
                          reply_markup=kb_main(u["tg_id"]),
                          disable_web_page_preview=True)
    finally:
        BUSY.discard(u["tg_id"])


async def run_bulk_afscv(update, u, raw):
    lines = [l.strip() for l in raw.replace("\r", "").splitlines() if l.strip()]
    cards, seen, bad = [], set(), 0
    for l in lines:
        p = AF.parse_card(l)
        if not p:
            bad += 1
            continue
        if p["cc"] in seen:
            continue
        seen.add(p["cc"])
        cards.append(p)
    if not cards:
        return await update.message.reply_text("❌ لا بطاقات صالحة.")
    allowed = await gate(update, u, len(cards))
    if not allowed:
        return
    note = ""
    if allowed < len(cards):
        note = f"\n⚠️ الكوتا تسمح بـ{allowed} فقط."
        cards = cards[:allowed]
    if len(cards) > MAX_CARDS:
        cards = cards[:MAX_CARDS]
        note += f"\n⚠️ الحد {MAX_CARDS}."
    tg = u["tg_id"]
    BUSY.add(tg)
    total = len(cards)
    msg = await update.message.reply_text(
        f"🎯 <b>afscv — {total} بطاقة</b>\n"
        f"{progress_bar(0, total)} 0%\n⏱ بانتظار أول نتيجة...{note}",
        parse_mode=ParseMode.HTML)
    res, done, last, t0 = [], 0, 0.0, time.time()

    async def one(c):
        card_str = f"{c['cc']}|{c['mm']}|{c['yy']}|{c['cvv']}"
        async def check_fn(proxy=None):
            return await AFSCV.check(c["cc"], c["mm"], c["yy"], c["cvv"],
                                     proxy=proxy, log=log.info)
        try:
            r, _ = await run_check_with_fallback(check_fn, u, card_str)
            return r
        except Exception as e:
            return {"status": "ERROR", "message": f"{type(e).__name__}",
                    "card": card_str, "elapsed": 0, "proxy": "-"}

    tasks = [asyncio.create_task(one(c)) for c in cards]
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
                elapsed = now - t0
                speed = done / elapsed if elapsed > 0 else 0
                eta = int((total - done) / speed) if speed > 0 else 0
                board = (f"🎯 <b>afscv</b> — {done}/{total}\n"
                         f"{progress_bar(done, total)} {pct}%\n"
                         f"✅ {c.get('CHARGED', 0)} · ⚡ {c.get('APPROVED', 0) + c.get('LIVE', 0)}\n"
                         f"🔐 {c.get('3DS', 0)} · ❌ {c.get('DECLINED', 0)} · 🛠 {c.get('ERROR', 0)}\n"
                         f"⚡ {speed:.1f}/s · ⏱ ~{eta}s")
                try:
                    await msg.edit_text(board, parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            if now - t0 > BULK_TIMEOUT:
                for t in tasks:
                    t.cancel()
                break
    finally:
        BUSY.discard(tg)

    hits = [r for r in res if r["status"] in ("CHARGED", "APPROVED", "LIVE", "3DS")]
    c = {}
    for x in res:
        c[x["status"]] = c.get(x["status"], 0) + 1
    summary = f"<b>🎯 afscv — خلاصة</b> — {total}\n" + " · ".join(
        f"{ICONS.get(k, '❔')} {k}: <b>{v}</b>" for k, v in sorted(c.items()))
    if bad:
        summary += f"\nسطور خربانة: {bad}"
    await msg.edit_text(summary, parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if hits:
        body = "\n".join(f"{r['card']}|{r['status']}|{r.get('message') or '-'}"
                         for r in hits)
        await update.message.reply_document(
            document=io.BytesIO(body.encode()),
            filename=f"afscv_hits_{stamp}.txt",
            caption=f"✅ {len(hits)} صابة afscv — {CREDIT}")


# ---------------- commands ----------------
async def chk_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """/chk card — Shopify (متجر عشوائي)."""
    u = DB.sync_user(update.effective_user)
    a = ctx.args

    # ✅ بطاقة فقط → متجر عشوائي
    if len(a) == 1:
        return await run_single_shopify(update, u, "shopify", a[0], "charge")

    # ✅ shopify/site + card
    if len(a) >= 2:
        return await run_single_shopify(update, u, a[0], a[1], "charge")

    # لا شيء
    return await update.message.reply_text(
        "📖 <b>الاستخدام:</b>\n"
        "• <code>/chk CARD</code> — متجر عشوائي\n"
        "• <code>/chk shopify CARD</code> — متجر عشوائي\n"
        "• <code>/chk site.com CARD</code> — متجر محدد",
        parse_mode=ParseMode.HTML,
        reply_markup=kb_main(u["tg_id"]))


async def mchk_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    a = ctx.args
    if a:
        STATE[u["tg_id"]] = {"step": "shopify_file", "site": a[0]}
        return await update.message.reply_text("📄 أرسل ملف .txt", reply_markup=kb_cancel())
    STATE[u["tg_id"]] = {"step": "shopify_site"}
    return await update.message.reply_text("🔗 أرسل رابط المتجر:", reply_markup=kb_cancel())


async def st_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    if ctx.args:
        return await run_single_braintree(update, u, ctx.args[0])
    STATE[u["tg_id"]] = {"step": "braintree_card"}
    return await update.message.reply_text(
        "💳 أرسل البطاقة\n<code>5143...|04|30|340</code>",
        parse_mode=ParseMode.HTML, reply_markup=kb_cancel())


async def mst_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    STATE[u["tg_id"]] = {"step": "braintree_file"}
    return await update.message.reply_text("📄 أرسل ملف .txt", reply_markup=kb_cancel())


async def pp_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    if ctx.args:
        return await run_single_paypal(update, u, ctx.args[0])
    STATE[u["tg_id"]] = {"step": "paypal_card"}
    return await update.message.reply_text(
        "💰 أرسل البطاقة\n<code>5143...|04|30|340</code>",
        parse_mode=ParseMode.HTML, reply_markup=kb_cancel())


async def mpp_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    STATE[u["tg_id"]] = {"step": "paypal_file"}
    return await update.message.reply_text("📄 أرسل ملف .txt", reply_markup=kb_cancel())


async def ppd_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    if ctx.args:
        return await run_single_paypal_direct(update, u, ctx.args[0])
    STATE[u["tg_id"]] = {"step": "paypal_direct_card"}
    return await update.message.reply_text(
        "💎 أرسل البطاقة\n<code>5143...|04|30|340</code>",
        parse_mode=ParseMode.HTML, reply_markup=kb_cancel())


async def mppd_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    STATE[u["tg_id"]] = {"step": "paypal_direct_file"}
    return await update.message.reply_text("📄 أرسل ملف .txt", reply_markup=kb_cancel())


async def af_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    if ctx.args:
        return await run_single_afscv(update, u, ctx.args[0])
    STATE[u["tg_id"]] = {"step": "afscv_card"}
    return await update.message.reply_text(
        "🎯 أرسل البطاقة\n<code>5143...|04|30|340</code>",
        parse_mode=ParseMode.HTML, reply_markup=kb_cancel())


async def maf_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    STATE[u["tg_id"]] = {"step": "afscv_file"}
    return await update.message.reply_text("📄 أرسل ملف .txt", reply_markup=kb_cancel())


# ---------------- dot commands ----------------
async def dot_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if not text.startswith("."):
        return
    parts = text[1:].split(None, 1)
    cmd = parts[0].lower()
    rest = parts[1] if len(parts) > 1 else ""
    ctx.args = rest.split() if rest else []
    handlers = {
        "chk": chk_cmd, "mchk": mchk_cmd, "st": st_cmd, "mst": mst_cmd,
        "pp": pp_cmd, "mpp": mpp_cmd, "ppd": ppd_cmd, "mppd": mppd_cmd,
        "af": af_cmd, "maf": maf_cmd,
    }
    fn = handlers.get(cmd)
    if fn:
        return await fn(update, ctx)


# ---------------- router ----------------
async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    d = q.data
    if d.startswith("adm_"):
        return await ADM.handle_admin_callback(update, ctx)
    await q.answer()
    u = DB.sync_user(q.from_user)
    tg = q.from_user.id

    if d.startswith("shop_save:"):
        sid = int(d.split(":")[1])
        DB.approve_shop(sid)
        return await q.edit_message_text("✅ تم الحفظ")
    if d.startswith("shop_del:"):
        sid = int(d.split(":")[1])
        DB.delete_shop(sid)
        return await q.edit_message_text("🗑 تم الحذف")
    if d.startswith("shops_list:"):
        status = d.split(":")[1]
        shops = DB.list_shops(status=status, limit=20)
        if not shops:
            return await q.edit_message_text("لا متاجر.", reply_markup=kb_back())
        lines = [f"<b>📋 {status} ({len(shops)})</b>\n"]
        for s in shops:
            icon = {"approved": "✅", "rejected": "❌", "pending": "⏳"}.get(s["status"], "❔")
            lines.append(
                f"{icon} <code>{html.escape(s['domain'])}</code>\n"
                f"   📦 {s['product_count']} · 💳 {s['has_direct_payment']}")
        await q.edit_message_text("\n".join(lines[:20]),
                                  parse_mode=ParseMode.HTML,
                                  reply_markup=kb_back())
    if d == "shops_recheck":
        return await recheck_shops_cmd(update, ctx)

    if d == "home":
        STATE.pop(tg, None)
        return await q.edit_message_text(WELCOME + "\n\n" + quota_line(u),
                                         parse_mode=ParseMode.HTML,
                                         reply_markup=kb_main(tg))
    if d == "cancel":
        STATE.pop(tg, None)
        return await q.edit_message_text("تم الإلغاء.", reply_markup=kb_main(tg))
    if d == "me":
        eff = DB.effective(u)
        exp = time.strftime("%Y-%m-%d", time.localtime(eff["expires_at"])) if eff["expires_at"] else "—"
        count = DB.count_proxies(u["tg_id"])
        txt = (
            f"👤 <b>حسابي</b>\n\n"
            f"🆔 ID: <code>{u['tg_id']}</code>\n"
            f"💎 <b>الخطة:</b> {eff['plan']}\n"
            f"🔑 <b>المفتاح:</b> <code>{html.escape(str(eff['key'] or '—'))}</code>\n"
            f"📅 <b>ينتهي:</b> {exp}\n"
            f"📱 <b>الأجهزة:</b> {eff['max_devices']}\n"
            f"🌐 <b>البروكسيات المتاحة:</b> {count}\n\n"
            f"{quota_line(u)}"
        )
        return await q.edit_message_text(txt, parse_mode=ParseMode.HTML,
                                         reply_markup=kb_back())
    if d == "prices":
        return await q.edit_message_text(
            await prices_text(), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📞 تواصل مع الأدمن", url=ADMIN_CONTACT)],
                [InlineKeyboardButton("🔙 رجوع", callback_data="home")],
            ]))
    if d == "buy_proxy":
        return await q.edit_message_text(
            await buy_proxy_text(), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📞 تواصل مع الأدمن", url=ADMIN_CONTACT)],
                [InlineKeyboardButton("🔙 رجوع", callback_data="home")],
            ]))
    if d == "help":
        return await q.edit_message_text(
            await help_text(), parse_mode=ParseMode.HTML, reply_markup=kb_back())
    if d == "redeem":
        STATE[tg] = {"step": "redeem"}
        return await q.edit_message_text("🔑 أرسل المفتاح:", reply_markup=kb_cancel())


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    tg = u["tg_id"]
    t = (update.message.text or "").strip()
    st = STATE.get(tg)

    if tg in BUSY:
        return await update.message.reply_text("⏳ عندك فحص شغّال.")

    if st and st["step"] == "redeem":
        STATE.pop(tg, None)
        ok, msg = DB.redeem(tg, t)
        return await update.message.reply_text(msg, parse_mode=ParseMode.HTML,
                                               reply_markup=kb_main(tg))
    if st and st["step"] == "addshops":
        STATE.pop(tg, None)
        urls = [l.strip() for l in t.replace("\r", "").splitlines() if l.strip()]
        return await _process_shop_urls(update, urls)
    if st and st["step"] == "braintree_card":
        STATE.pop(tg, None)
        return await run_single_braintree(update, u, t.splitlines()[0])
    if st and st["step"] == "paypal_card":
        STATE.pop(tg, None)
        return await run_single_paypal(update, u, t.splitlines()[0])
    if st and st["step"] == "paypal_direct_card":
        STATE.pop(tg, None)
        return await run_single_paypal_direct(update, u, t.splitlines()[0])
    if st and st["step"] == "afscv_card":
        STATE.pop(tg, None)
        return await run_single_afscv(update, u, t.splitlines()[0])
    if st and st["step"] == "shopify_site":
        if " " in t or "." not in t:
            return await update.message.reply_text("رابط غير صحيح.")
        st["site"] = t
        st["step"] = "shopify_file"
        return await update.message.reply_text("📄 أرسل ملف .txt", reply_markup=kb_cancel())
    if not st:
        return await update.message.reply_text(
            "📖 استخدم الأوامر:\n"
            "• <code>/chk card</code>\n"
            "• <code>/st card</code>\n"
            "• <code>/pp card</code>\n"
            "• <code>/ppd card</code>\n"
            "• <code>/af card</code>\n"
            "• <code>/me</code>",
            parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))


async def on_doc(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    tg = u["tg_id"]
    doc = update.message.document
    st = STATE.get(tg)
    if tg in BUSY:
        return await update.message.reply_text("⏳ مشغول.")
    valid_steps = ("shopify_file", "braintree_file", "paypal_file",
                   "paypal_direct_file", "afscv_file", "addshops_file")
    if not st or st["step"] not in valid_steps:
        return await update.message.reply_text("ابدأ من /mchk أو /mst أو /mpp أو /mppd أو /maf.")
    if not (doc.file_name or "").lower().endswith((".txt", ".csv")):
        return await update.message.reply_text("❌ ملف .txt فقط")
    if doc.file_size and doc.file_size > 5 * 1024 * 1024:
        return await update.message.reply_text("❌ أكبر من 5MB")

    raw = (await (await doc.get_file()).download_as_bytearray()).decode("utf-8", "ignore")
    site = st.get("site")
    step = st["step"]
    STATE.pop(tg, None)

    if step == "addshops_file":
        urls = [l.strip() for l in raw.replace("\r", "").splitlines() if l.strip()]
        return await _process_shop_urls(update, urls)
    if step == "braintree_file":
        return await run_bulk_braintree(update, u, raw)
    if step == "paypal_file":
        return await run_bulk_paypal(update, u, raw)
    if step == "paypal_direct_file":
        return await run_bulk_paypal_direct(update, u, raw)
    if step == "afscv_file":
        return await run_bulk_afscv(update, u, raw)
    if step == "shopify_file":
        return await run_bulk_shopify(update, u, site or "shopify", raw, "charge")


# ---------------- admin commands ----------------
async def admin(update: Update, _):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(
        ADM.txt_admin_main(), parse_mode=ParseMode.HTML,
        reply_markup=ADM.kb_admin_main())


async def genkey(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    a = ctx.args
    if not a or a[0] not in DB.DURATIONS:
        return await update.message.reply_text(
            "مثال: <code>/genkey 30d 5</code>\n"
            "أو <code>/genkey 30d 5 10 3</code>\n"
            "المدد: <code>" + " ".join(DB.DURATIONS) + "</code>",
            parse_mode=ParseMode.HTML)
    label = a[0]
    count = min(int(a[1]), 50) if len(a) > 1 and a[1].isdigit() else 1
    slots = int(a[2]) if len(a) > 2 and a[2].isdigit() else 1
    devices = int(a[3]) if len(a) > 3 and a[3].isdigit() else 1
    codes = DB.new_keys(label, count, update.effective_user.id, devices, slots)
    if not codes:
        return await update.message.reply_text("❌ فشل إنشاء المفاتيح.")
    days = DB.DURATIONS.get(label, 0)
    days_text = "مدى الحياة" if days >= 36500 else f"{days} يوم"
    for code in codes:
        msg = (
            f"⚡ <b>𝙆𝙚𝙮 𝙂𝙚𝙣𝙚𝙧𝙖𝙩𝙚𝙙</b> ⚡\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"┣ ⚡ <b>𝗞𝗲𝘆</b> ➜ <code>{code}</code>\n"
            f"┣ ⚡ <b>𝗦𝗹𝗼𝘁𝘀</b> ➜ <b>{slots}</b> users can redeem\n"
            f"┣ ⚡ <b>𝗗𝗲𝘃𝗶𝗰𝗲𝘀</b> ➜ <b>{devices}</b> per user\n"
            f"┣ ⚡ <b>𝗣𝗹𝗮𝗻</b> ➜ <b>{days_text}</b>\n\n"
            f"⚡ <b>Users redeem with</b>\n"
            f"<code>/redeem {code}</code>"
        )
        await update.message.reply_text(msg, parse_mode=ParseMode.HTML)


async def keys_cmd(update: Update, _):
    if not is_admin(update.effective_user.id):
        return
    rows = DB.list_keys()
    if not rows:
        return await update.message.reply_text("لا مفاتيح.")
    out = []
    for r in rows:
        st = "🚫" if r["revoked"] else ("⌛️" if (r["expires_at"] or 0) < time.time() else "✅")
        slots = r.get("slots") or 1
        devices = r.get("max_devices") or 1
        used = len(DB.devices_of(r["code"]))
        out.append(f"{st} <code>{r['code']}</code>\n"
                   f"   📦 {r['label']} · {used}/{slots} users · {devices} devices")
    await update.message.reply_text("\n".join(out), parse_mode=ParseMode.HTML)


async def revoke(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id) or not ctx.args:
        return
    ok = DB.revoke_key("".join(ctx.args))
    await update.message.reply_text("🚫 تم الإلغاء." if ok else "❌ المفتاح غير موجود.")


async def resetdev(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id) or not ctx.args:
        return
    ok = DB.reset_devices("".join(ctx.args))
    await update.message.reply_text("♻️ تم تصفير الأجهزة." if ok else "❌ المفتاح غير موجود.")


async def broadcast(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    txt = update.message.text.partition(" ")[2]
    if not txt:
        return await update.message.reply_text("أرسل النص.")
    ok = 0
    for r in DB.all_users():
        try:
            await ctx.bot.send_message(r["tg_id"], txt)
            ok += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass
    await update.message.reply_text(f"📢 {ok} وصل.")


async def broadcast_pro(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    txt = update.message.text.partition(" ")[2]
    if not txt:
        return await update.message.reply_text("أرسل النص.")
    ok = 0
    for r in DB.all_users():
        try:
            u = DB.get_user(r["tg_id"])
            if u and DB.effective(u)["plan"] == "pro":
                await ctx.bot.send_message(r["tg_id"], txt)
                ok += 1
                await asyncio.sleep(0.05)
        except Exception:
            pass
    await update.message.reply_text(f"💎 {ok} وصل.")


async def broadcast_free(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    txt = update.message.text.partition(" ")[2]
    if not txt:
        return await update.message.reply_text("أرسل النص.")
    ok = 0
    for r in DB.all_users():
        try:
            u = DB.get_user(r["tg_id"])
            if u and DB.effective(u)["plan"] == "free":
                await ctx.bot.send_message(r["tg_id"], txt)
                ok += 1
                await asyncio.sleep(0.05)
        except Exception:
            pass
    await update.message.reply_text(f"🎁 {ok} وصل.")


async def on_err(update, ctx):
    log.exception("err", exc_info=ctx.error)


async def _post_init(application):
    try:
        application.create_task(SCRAPER.loop())
        log.info("scraper: بدأت الخدمة الخلفية")
    except Exception as e:
        log.exception("post_init error: %s", e)


def main():
    try:
        DB.init()
        log.info("db ready · admins=%s", ADMINS)
        if DB.get_setting("proxy_enabled") is None:
            DB.set_bool_setting("proxy_enabled", False)
        a = (Application.builder().token(TOKEN).post_init(_post_init).build())
        for name, fn in [
            ("start", start), ("chk", chk_cmd), ("mchk", mchk_cmd),
            ("st", st_cmd), ("mst", mst_cmd),
            ("pp", pp_cmd), ("mpp", mpp_cmd),
            ("ppd", ppd_cmd), ("mppd", mppd_cmd),
            ("af", af_cmd), ("maf", maf_cmd),
            ("addshop", addshop_cmd), ("addshops", addshops_cmd),
            ("saveshops", saveshops_cmd),
            ("shops", shops_cmd), ("recheckshops", recheck_shops_cmd),
            ("proxytoggle", proxy_toggle_cmd),
            ("redeem", redeem_cmd), ("me", me_cmd), ("proxy", proxy_cmd),
            ("channel", channel), ("ping", ping), ("cancel", cancel),
            ("admin", admin), ("panel", admin),
            ("genkey", genkey), ("keys", keys_cmd),
            ("revoke", revoke), ("resetdev", resetdev), ("broadcast", broadcast),
            ("broadcast_pro", broadcast_pro), ("broadcast_free", broadcast_free),
        ]:
            a.add_handler(CommandHandler(name, fn))
        a.add_handler(CallbackQueryHandler(on_button))
        a.add_handler(MessageHandler(filters.Document.ALL, on_doc))
        a.add_handler(MessageHandler(filters.Regex(r"^\."), dot_handler))
        a.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
        a.add_error_handler(on_err)
        log.info("starting bot polling...")
        a.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)
    except Exception as e:
        log.exception("main error: %s", e)
        raise


if __name__ == "__main__":
    main()
