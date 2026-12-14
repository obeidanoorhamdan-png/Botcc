"""بوت فحص البطاقات — Shopify + بوابات + إدارة متاجر."""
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
import shops_admin as SADM
from engine import CREDIT, STATUSES, SUCCESS, ShopifyChecker, mask, parse_card

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("bot")

TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/YourChannel")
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
    return jsonify(status="ok", credit=CREDIT,
                   uptime=round(time.time() - STARTED),
                   shops=DB.count_shops("approved"),
                   pending=DB.count_shops("pending"),
                   scraper=SCRAPER.last_stats())


threading.Thread(
    target=lambda: make_server("0.0.0.0", int(os.getenv("PORT", "8080")), app).serve_forever(),
    daemon=True).start()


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


# ---------------- UI ----------------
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
    "<b>🤖 بوت فحص البطاقات</b>\n"
    f"<i>{CREDIT}</i>\n\n"
    "<b>📖 الأوامر:</b>\n"
    "🔎 <code>/chk card</code> — Shopify (متجر عشوائي)\n"
    "🔎 <code>/chk site.com card</code> — متجر محدد\n"
    "💳 <code>/st card</code> — Braintree\n"
    "💰 <code>/pp card</code> — PayPal\n"
    "💎 <code>/ppd card</code> — PayPal Direct\n"
    "🎯 <code>/af card</code> — afscv\n"
    "📄 <code>/mchk</code> · <code>/mst</code> · <code>/mpp</code> · "
    "<code>/mppd</code> · <code>/maf</code>\n"
    "🔑 <code>/redeem</code> — تفعيل مفتاح\n"
    "👤 <code>/me</code> — حسابي"
)


def quota_line(u):
    eff = DB.effective(u)
    if eff["plan"] == "pro":
        return (f"♾️ <b>{DB.remaining(u)}</b>/{DB.PRO_DAILY} · "
                f"<code>{html.escape(eff['key'])}</code>")
    return f"🎁 مجاني · متبقي اليوم: <b>{DB.remaining(u)}</b>/{DB.FREE_DAILY}"


STATUS_MAP = {"CHARGED": "✅ Charged", "APPROVED": "✅ Live", "LIVE": "✅ Live",
              "3DS": "🔐 3DS", "DECLINED": "❌ Declined", "ERROR": "🛠 Error"}
ICONS = {"CHARGED": "✅", "APPROVED": "⚡", "LIVE": "⚡", "3DS": "🔐",
         "DECLINED": "❌", "ERROR": "🛠"}


def format_card_result(card, r, bin_info, user_name, proxy_ok, gate_name):
    raw = (r.get("message") or "-")[:80]
    status = r.get("status", "ERROR")
    flag = bin_info.get("country_flag") or ""
    return (
        f"💳 <b>Card :</b> <code>{html.escape(card)}</code>\n"
        f"⸺⸺⸺⸺⸺\n"
        f"🏦 <b>Gate :</b> {html.escape(gate_name)}\n"
        f"📝 <b>Raw :</b> <code>{html.escape(raw)}</code>\n"
        f"📊 <b>Status :</b> {STATUS_MAP.get(status, f'❔ {status}')}\n"
        f"⸺⸺⸺⸺⸺\n"
        f"🏛 <b>Bank :</b> {html.escape(bin_info['bank'])}\n"
        f"💳 <b>Type :</b> {html.escape(bin_info['brand'])} · {html.escape(bin_info['type'])}\n"
        f"🌍 <b>Country :</b> {html.escape(bin_info['country'])} {flag}\n"
        f"⸺⸺⸺⸺⸺\n"
        f"👤 <b>User :</b> {html.escape(user_name)}\n"
        f"🌐 <b>Proxy :</b> {'Live 🟢' if proxy_ok else 'Direct 🔴'}\n"
        f"⸺⸺⸺⸺⸺"
    )


# ---------------- basic ----------------
async def start(update: Update, _):
    u = DB.sync_user(update.effective_user)
    await update.message.reply_text(WELCOME + "\n\n" + quota_line(u),
                                    parse_mode=ParseMode.HTML, reply_markup=kb_main(u["tg_id"]))


async def me_cmd(update: Update, _):
    u = DB.sync_user(update.effective_user)
    eff = DB.effective(u)
    exp = time.strftime("%Y-%m-%d", time.localtime(eff["expires_at"])) if eff["expires_at"] else "—"
    txt = (f"👤 <b>حسابي</b>\n\n"
           f"🆔 <code>{u['tg_id']}</code>\n"
           f"💎 <b>الخطة:</b> {eff['plan']}\n"
           f"🔑 <b>المفتاح:</b> <code>{html.escape(str(eff['key'] or '—'))}</code>\n"
           f"📅 <b>ينتهي:</b> {exp}\n"
           f"📱 <b>الأجهزة:</b> {eff['max_devices']}\n\n{quota_line(u)}")
    await update.message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=kb_main(u["tg_id"]))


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
        return await update.message.reply_text("🔑 أرسل المفتاح:", reply_markup=kb_cancel())
    ok, msg = DB.redeem(update.effective_user.id, "".join(ctx.args))
    await update.message.reply_text(msg, parse_mode=ParseMode.HTML,
                                    reply_markup=kb_main(update.effective_user.id))


async def ping(update: Update, _):
    await update.message.reply_text(f"🏓 {round(time.time() - STARTED)}s")


async def cancel(update: Update, _):
    STATE.pop(update.effective_user.id, None)
    SADM.WAIT.discard(update.effective_user.id)
    await update.message.reply_text("تم الإلغاء.", reply_markup=kb_main(update.effective_user.id))


# ---------------- gate / limits ----------------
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


def get_user_name(u):
    fn, un = u.get("first_name") or "", u.get("username") or ""
    if fn and un:
        return f"{fn} • @{un}"
    return fn or (f"@{un}" if un else str(u.get("tg_id", "")))


def is_proxy_error(r):
    if r.get("status") != "ERROR":
        return False
    m = (r.get("message") or "").lower()
    return any(k in m for k in ("proxy", "connect", "tunnel", "remote end",
                                "timeout", "مهلة", "aborted"))


async def run_with_fallback(check_fn, u, card):
    use_proxy = DB.get_bool_setting("proxy_enabled", False)
    rows = DB.proxies_of(u["tg_id"]) if use_proxy else []
    async with SEM:
        if rows:
            for _ in range(min(PROXY_TRIES, len(rows))):
                px = PX.POOL.next(u["tg_id"], rows)
                if not px:
                    continue
                try:
                    r = await asyncio.wait_for(check_fn(proxy=px["url"]),
                                               timeout=SINGLE_TIMEOUT)
                except asyncio.TimeoutError:
                    r = {"status": "ERROR", "message": "مهلة", "card": card}
                except Exception as e:
                    r = {"status": "ERROR", "message": type(e).__name__, "card": card}
                DB.report_proxy(px["id"], not is_proxy_error(r))
                if not is_proxy_error(r):
                    return r, True
        try:
            r = await asyncio.wait_for(check_fn(proxy=None), timeout=SINGLE_TIMEOUT)
        except asyncio.TimeoutError:
            r = {"status": "ERROR", "message": "مهلة", "card": card}
        except Exception as e:
            r = {"status": "ERROR", "message": type(e).__name__, "card": card}
        return r, False


# ---------------- gates registry ----------------
def _shopify_site(site):
    if site.lower() in ("shopify", "shop", "random"):
        shop = DB.get_random_shop()
        if not shop:
            return None
        DB.mark_shop_used(shop["id"])
        return shop["url"]
    return site


GATES = {
    "shopify": {
        "name": "Shopify", "emoji": "🔎", "needs_site": True,
        "parse": lambda raw: parse_card(normalize_card(raw)),
        "card": lambda p: "|".join(p),
        "call": lambda p, site, mode, proxy: CHECKER.check(
            site, *p, mode=mode, proxy=proxy, log=log.info),
        "gate": lambda r: f"Shopify Payments [{r.get('price') or 'N/A'}]",
    },
    "braintree": {
        "name": "Braintree", "emoji": "💳",
        "parse": lambda raw: (lambda d: (d["cc"], d["mm"], d["yy"], d["cvv"]))(
            BE.parse_card(raw)) if BE.parse_card(raw) else None,
        "card": lambda p: "|".join(p),
        "call": lambda p, site, mode, proxy: BRAINTREE.check(
            p[0], p[1], p[2], p[3], proxy=proxy, log=log.info),
        "gate": lambda r: "Braintree $1",
    },
    "paypal": {
        "name": "PayPal", "emoji": "💰",
        "parse": lambda raw: (lambda d: (d["cc"], d["mm"], d["yy"], d["cvv"]))(
            PPE.parse_card(raw)) if PPE.parse_card(raw) else None,
        "card": lambda p: "|".join(p),
        "call": lambda p, site, mode, proxy: PAYPAL.check(
            p[0], p[1], p[2], p[3], proxy=proxy, log=log.info),
        "gate": lambda r: getattr(PPE, "GATE_NAME", "PayPal"),
    },
    "ppd": {
        "name": "PayPal Direct", "emoji": "💎",
        "parse": lambda raw: (lambda d: (d["cc"], d["mm"], d["yy"], d["cvv"]))(
            PPD.parse_card(raw)) if PPD.parse_card(raw) else None,
        "card": lambda p: "|".join(p),
        "call": lambda p, site, mode, proxy: PAYPAL_DIRECT.check(
            p[0], p[1], p[2], p[3], proxy=proxy, log=log.info),
        "gate": lambda r: "PayPal Direct",
    },
    "afscv": {
        "name": "afscv", "emoji": "🎯",
        "parse": lambda raw: (lambda d: (d["cc"], d["mm"], d["yy"], d["cvv"]))(
            AF.parse_card(raw)) if AF.parse_card(raw) else None,
        "card": lambda p: "|".join(p),
        "call": lambda p, site, mode, proxy: AFSCV.check(
            p[0], p[1], p[2], p[3], proxy=proxy, log=log.info),
        "gate": lambda r: getattr(AF, "GATE_NAME", "afscv"),
    },
}


def progress_bar(done, total, width=20):
    if total <= 0:
        return "░" * width
    f = int(width * done / total)
    return "▓" * f + "░" * (width - f)


# ---------------- single ----------------
async def run_single(update, u, key, raw, site=None, mode="charge"):
    g = GATES[key]
    if not await gate(update, u, 1):
        return
    p = g["parse"](raw)
    if not p:
        return await update.message.reply_text("❌ صيغة البطاقة غير صالحة.")
    card = g["card"](p)
    if g.get("needs_site"):
        site = _shopify_site(site or "shopify")
        if not site:
            return await update.message.reply_text("❌ لا يوجد متجر معتمد. أضف متاجر أولاً.")
    BUSY.add(u["tg_id"])
    try:
        bin_info = await bin_lookup.lookup(p[0][:6])
        m = await update.message.reply_text(
            f"⚡ <b>𝗖𝗵𝗲𝗰𝗸𝗶𝗻𝗴 𝗖𝗖...</b>\n\n"
            f"⚡ <b>𝗖𝗖:</b> <code>{html.escape(mask(card))}</code>\n"
            f"⚡ <b>𝗣𝗿𝗼𝗰𝗲𝘀𝘀𝗶𝗻𝗴 𝘄𝗶𝘁𝗵 𝗴𝗮𝘁𝗲𝘄𝗮𝘆...</b>",
            parse_mode=ParseMode.HTML)

        async def cf(proxy=None):
            return await g["call"](p, site, mode, proxy)

        r, proxy_ok = await run_with_fallback(cf, u, card)
        DB.add_usage(u["tg_id"], 1)
        txt = format_card_result(card, r, bin_info, get_user_name(u), proxy_ok, g["gate"](r))
        txt += f"\n\n{quota_line(DB.get_user(u['tg_id']))}"
        await m.edit_text(txt, parse_mode=ParseMode.HTML,
                          reply_markup=kb_main(u["tg_id"]), disable_web_page_preview=True)
    finally:
        BUSY.discard(u["tg_id"])


# ---------------- bulk ----------------
async def run_bulk(update, u, key, raw, site=None, mode="charge"):
    g = GATES[key]
    lines = [l.strip() for l in raw.replace("\r", "").splitlines() if l.strip()]
    cards, seen, bad = [], set(), 0
    for l in lines:
        p = g["parse"](l)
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

    if g.get("needs_site") and site and site.lower() not in ("shopify", "shop", "random"):
        if not DB.get_shop_by_url(site if site.startswith("http") else f"https://{site}"):
            pass

    tg = u["tg_id"]
    BUSY.add(tg)
    total = len(cards)
    msg = await update.message.reply_text(
        f"{g['emoji']} <b>{g['name']} — {total} بطاقة</b>\n"
        f"{progress_bar(0, total)} 0%\n⏱ بانتظار أول نتيجة...{note}",
        parse_mode=ParseMode.HTML)

    res, done, last, t0 = [], 0, 0.0, time.time()

    async def one(p):
        card = g["card"](p)
        actual = site
        if g.get("needs_site"):
            actual = _shopify_site(site or "shopify")
            if not actual:
                return {"status": "ERROR", "message": "لا متجر", "card": card}

        async def cf(proxy=None):
            return await g["call"](p, actual, mode, proxy)

        try:
            r, _ = await run_with_fallback(cf, u, card)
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
                board = (f"{g['emoji']} <b>{g['name']}</b> — {done}/{total}\n"
                         f"{progress_bar(done, total)} {pct}%\n"
                         f"✅ {c.get('CHARGED', 0)} · ⚡ {c.get('APPROVED', 0) + c.get('LIVE', 0)}\n"
                         f"🔐 {c.get('3DS', 0)} · ❌ {c.get('DECLINED', 0)} · 🛠 {c.get('ERROR', 0)}\n"
                         f"⚡ {sp:.1f}/s · ⏱ ~{eta}s")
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
    summary = f"<b>{g['emoji']} {g['name']} — خلاصة</b> — {total}\n" + " · ".join(
        f"{ICONS.get(k, '❔')} {k}: <b>{v}</b>" for k, v in sorted(c.items()))
    if bad:
        summary += f"\nسطور خربانة: {bad}"
    await msg.edit_text(summary, parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))

    if hits:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        body = "\n".join(
            f"{r['card']}|{r['status']}|{r.get('message') or '-'}|{r.get('order') or '-'}"
            for r in hits)
        await update.message.reply_document(
            document=io.BytesIO(body.encode()),
            filename=f"{key}_hits_{stamp}.txt",
            caption=f"✅ {len(hits)} صابة {g['name']} — {CREDIT}")


# ---------------- commands ----------------
async def chk_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    a = ctx.args
    if len(a) == 1:
        return await run_single(update, u, "shopify", a[0], "shopify")
    if len(a) >= 2:
        return await run_single(update, u, "shopify", a[1], a[0])
    await update.message.reply_text(
        "📖 <code>/chk CARD</code> — متجر عشوائي\n"
        "📖 <code>/chk site.com CARD</code> — متجر محدد",
        parse_mode=ParseMode.HTML, reply_markup=kb_main(u["tg_id"]))


async def _simple_single(update, ctx, key, step, hint):
    u = DB.sync_user(update.effective_user)
    if ctx.args:
        return await run_single(update, u, key, ctx.args[0])
    STATE[u["tg_id"]] = {"step": step}
    await update.message.reply_text(f"{hint}\n<code>5143...|04|30|340</code>",
                                    parse_mode=ParseMode.HTML, reply_markup=kb_cancel())


async def _simple_bulk(update, ctx, step):
    u = DB.sync_user(update.effective_user)
    STATE[u["tg_id"]] = {"step": step}
    await update.message.reply_text("📄 أرسل ملف .txt", reply_markup=kb_cancel())


async def st_cmd(update, ctx):
    await _simple_single(update, ctx, "braintree", "braintree_card", "💳 أرسل البطاقة")


async def mst_cmd(update, ctx):
    await _simple_bulk(update, ctx, "braintree_file")


async def pp_cmd(update, ctx):
    await _simple_single(update, ctx, "paypal", "paypal_card", "💰 أرسل البطاقة")


async def mpp_cmd(update, ctx):
    await _simple_bulk(update, ctx, "paypal_file")


async def ppd_cmd(update, ctx):
    await _simple_single(update, ctx, "ppd", "ppd_card", "💎 أرسل البطاقة")


async def mppd_cmd(update, ctx):
    await _simple_bulk(update, ctx, "ppd_file")


async def af_cmd(update, ctx):
    await _simple_single(update, ctx, "afscv", "afscv_card", "🎯 أرسل البطاقة")


async def maf_cmd(update, ctx):
    await _simple_bulk(update, ctx, "afscv_file")


async def mchk_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    if ctx.args:
        STATE[u["tg_id"]] = {"step": "shopify_file", "site": ctx.args[0]}
        return await update.message.reply_text("📄 أرسل ملف .txt", reply_markup=kb_cancel())
    STATE[u["tg_id"]] = {"step": "shopify_site"}
    await update.message.reply_text("🔗 أرسل رابط المتجر:", reply_markup=kb_cancel())


async def dot_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = (update.message.text or "").strip()
    if not t.startswith("."):
        return
    parts = t[1:].split(None, 1)
    cmd = parts[0].lower()
    ctx.args = (parts[1].split() if len(parts) > 1 else [])
    fn = {"chk": chk_cmd, "mchk": mchk_cmd, "st": st_cmd, "mst": mst_cmd,
          "pp": pp_cmd, "mpp": mpp_cmd, "ppd": ppd_cmd, "mppd": mppd_cmd,
          "af": af_cmd, "maf": maf_cmd}.get(cmd)
    if fn:
        await fn(update, ctx)


# ---------------- admin ----------------
async def admin(update: Update, _):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(ADM.txt_admin_main(), parse_mode=ParseMode.HTML,
                                    reply_markup=ADM.kb_admin_main())


async def stats_cmd(update: Update, _):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(_stats_text(), parse_mode=ParseMode.HTML,
                                    reply_markup=InlineKeyboardMarkup(
                                        [[InlineKeyboardButton("🔄 تحديث", callback_data="st_ref")]]))


def _stats_text():
    s = DB.stats()
    return (
        "📊 <b>إحصائيات مباشرة</b>\n\n"
        f"⏱ التشغيل: {round(time.time() - STARTED)}s\n"
        f"👥 المستخدمون: <b>{s['users']}</b>\n"
        f"💎 برو: <b>{s['pro']}</b>\n"
        f"🔑 مفاتيح نشطة: <b>{s['keys']}</b>\n"
        f"🌐 بروكسي: <b>{s['proxies']}</b>\n"
        f"📈 فحوصات اليوم: <b>{s['today']}</b>\n\n"
        f"🏪 معتمدة: <b>{DB.count_shops('approved')}</b>\n"
        f"⏳ معلقة: <b>{DB.count_shops('pending')}</b>\n"
        f"❌ مرفوضة: <b>{DB.count_shops('rejected')}</b>\n\n"
        f"⚙️ بروكسي الفحص: {'✅' if DB.get_bool_setting('proxy_enabled', False) else '❌'}"
    )


async def genkey(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    a = ctx.args
    if not a or a[0] not in DB.DURATIONS:
        return await update.message.reply_text(
            "مثال: <code>/genkey 30d 5</code>\nالمدد: <code>"
            + " ".join(DB.DURATIONS) + "</code>", parse_mode=ParseMode.HTML)
    label = a[0]
    count = min(int(a[1]), 50) if len(a) > 1 and a[1].isdigit() else 1
    slots = int(a[2]) if len(a) > 2 and a[2].isdigit() else 1
    dev = int(a[3]) if len(a) > 3 and a[3].isdigit() else 1
    for code in DB.new_keys(label, count, update.effective_user.id, dev, slots):
        await update.message.reply_text(
            f"⚡ <b>𝙆𝙚𝙮 𝙂𝙚𝙣𝙚𝙧𝙖𝙩𝙚𝙙</b>\n\n"
            f"🔑 <code>{code}</code>\n"
            f"👥 {slots} مستخدم · 📱 {dev} جهاز\n"
            f"📦 {DB.DURATIONS.get(label)} يوم\n\n"
            f"<code>/redeem {code}</code>", parse_mode=ParseMode.HTML)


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
                u = DB.get_user(r["tg_id"])
                if not u or DB.effective(u)["plan"] != only:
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
    await update.message.reply_text(
        f"🔧 بروكسي الفحص: {'❌ معطّل' if cur else '✅ مفعّل'}")


# ---------------- callbacks ----------------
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
        return await q.edit_message_text(WELCOME + "\n\n" + quota_line(u),
                                         parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))
    if d == "cancel":
        STATE.pop(tg, None)
        SADM.WAIT.discard(tg)
        return await q.edit_message_text("تم الإلغاء.", reply_markup=kb_main(tg))
    if d == "st_ref":
        return await q.edit_message_text(_stats_text(), parse_mode=ParseMode.HTML,
                                         reply_markup=InlineKeyboardMarkup(
                                             [[InlineKeyboardButton("🔄 تحديث",
                                                                    callback_data="st_ref")]]))
    if d == "me":
        eff = DB.effective(u)
        exp = time.strftime("%Y-%m-%d", time.localtime(eff["expires_at"])) if eff["expires_at"] else "—"
        return await q.edit_message_text(
            f"👤 <b>حسابي</b>\n\n💎 {eff['plan']}\n🔑 <code>"
            f"{html.escape(str(eff['key'] or '—'))}</code>\n📅 {exp}\n\n{quota_line(u)}",
            parse_mode=ParseMode.HTML, reply_markup=kb_back())
    if d == "prices":
        return await q.edit_message_text(await prices_text(), parse_mode=ParseMode.HTML,
                                         reply_markup=InlineKeyboardMarkup(
                                             [[InlineKeyboardButton("📞 الأدمن", url=ADMIN_CONTACT)],
                                              [InlineKeyboardButton("🔙 رجوع", callback_data="home")]]))
    if d == "buy_proxy":
        return await q.edit_message_text(await buy_proxy_text(), parse_mode=ParseMode.HTML,
                                         reply_markup=InlineKeyboardMarkup(
                                             [[InlineKeyboardButton("📞 الأدمن", url=ADMIN_CONTACT)],
                                              [InlineKeyboardButton("🔙 رجوع", callback_data="home")]]))
    if d == "help":
        return await q.edit_message_text(WELCOME, parse_mode=ParseMode.HTML, reply_markup=kb_back())


# ---------------- messages ----------------
async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = DB.sync_user(update.effective_user)
    tg = u["tg_id"]
    t = (update.message.text or "").strip()

    if tg in BUSY:
        return await update.message.reply_text("⏳ عندك فحص شغّال.")

    if tg in SADM.WAIT:
        SADM.WAIT.discard(tg)
        urls = [l.strip() for l in t.splitlines() if l.strip()]
        return await SADM.process_urls(update, ctx, urls, tg)

    st = STATE.get(tg)
    if st:
        step = st["step"]
        if step == "redeem":
            STATE.pop(tg, None)
            ok, msg = DB.redeem(tg, t)
            return await update.message.reply_text(msg, parse_mode=ParseMode.HTML,
                                                   reply_markup=kb_main(tg))
        if step == "shopify_site":
            if " " in t or "." not in t:
                return await update.message.reply_text("رابط غير صحيح.")
            st["site"] = t
            st["step"] = "shopify_file"
            return await update.message.reply_text("📄 أرسل ملف .txt", reply_markup=kb_cancel())
        singles = {"braintree_card": "braintree", "paypal_card": "paypal",
                   "ppd_card": "ppd", "afscv_card": "afscv"}
        if step in singles:
            STATE.pop(tg, None)
            return await run_single(update, u, singles[step], t.splitlines()[0])

    await update.message.reply_text(
        "📖 استخدم:\n<code>/chk CARD</code> · <code>/st CARD</code> · "
        "<code>/pp CARD</code> · <code>/ppd CARD</code> · <code>/af CARD</code>",
        parse_mode=ParseMode.HTML, reply_markup=kb_main(tg))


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
        return await update.message.reply_text("ابدأ من /mchk أو /mst أو /mpp أو /mppd أو /maf.")

    step = st["step"]
    site = st.get("site")
    STATE.pop(tg, None)
    files = {"braintree_file": "braintree", "paypal_file": "paypal",
             "ppd_file": "ppd", "afscv_file": "afscv"}
    if step == "shopify_file":
        return await run_bulk(update, u, "shopify", raw, site or "shopify")
    if step in files:
        return await run_bulk(update, u, files[step], raw)


async def on_err(update, ctx):
    log.exception("err", exc_info=ctx.error)


async def _post_init(application):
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
        ("start", start), ("chk", chk_cmd), ("mchk", mchk_cmd),
        ("st", st_cmd), ("mst", mst_cmd), ("pp", pp_cmd), ("mpp", mpp_cmd),
        ("ppd", ppd_cmd), ("mppd", mppd_cmd), ("af", af_cmd), ("maf", maf_cmd),
        ("redeem", redeem_cmd), ("me", me_cmd), ("ping", ping), ("cancel", cancel),
        ("admin", admin), ("panel", admin), ("stats", stats_cmd),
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
    a.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
