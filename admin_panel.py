"""admin_panel.py — لوحة تحكم أزرار كاملة للأدمن."""
import asyncio
import html
import io
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import db as DB
import scraper as SCRAPER
import store_finder as SF


# ─────────────────────────── أزرار اللوحة ───────────────────────────
def kb_admin_main():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 الإحصائيات", callback_data="adm_stats"),
         InlineKeyboardButton("👥 المستخدمون", callback_data="adm_users")],
        [InlineKeyboardButton("🔑 المفاتيح", callback_data="adm_keys"),
         InlineKeyboardButton("🌐 البروكسيات", callback_data="adm_proxies")],
        [InlineKeyboardButton("🏪 باحث المتاجر", callback_data="adm_finder"),
         InlineKeyboardButton("🛒 المشتريات", callback_data="adm_purchases")],
        [InlineKeyboardButton("📢 البث", callback_data="adm_broadcast"),
         InlineKeyboardButton("🔄 تحديث", callback_data="adm_refresh")],
        [InlineKeyboardButton("❌ إغلاق", callback_data="adm_close")],
    ])


def kb_admin_back():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 رجوع", callback_data="adm_home")],
    ])


def kb_admin_keys():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ إنشاء مفاتيح", callback_data="adm_genkey")],
        [InlineKeyboardButton("📋 قائمة المفاتيح", callback_data="adm_keys_list")],
        [InlineKeyboardButton("🚫 إلغاء مفتاح", callback_data="adm_revoke")],
        [InlineKeyboardButton("♻️ تصفير أجهزة", callback_data="adm_resetdev")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="adm_home")],
    ])


def kb_admin_proxies():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 إحصائيات", callback_data="adm_px_stats")],
        [InlineKeyboardButton("🔄 آخر تحديث", callback_data="adm_px_last")],
        [InlineKeyboardButton("🎯 جودة المصادر", callback_data="adm_px_quality")],
        [InlineKeyboardButton("▶️ جلب الآن", callback_data="adm_px_fetch")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="adm_home")],
    ])


def kb_admin_finder():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("▶️ تشغيل", callback_data="adm_finder_start"),
         InlineKeyboardButton("⏹ إيقاف", callback_data="adm_finder_stop")],
        [InlineKeyboardButton("📊 حالة", callback_data="adm_finder_status")],
        [InlineKeyboardButton("📋 المتاجر المحفوظة", callback_data="adm_finder_stores")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="adm_home")],
    ])


def kb_admin_purchases():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 آخر 20", callback_data="adm_purchases_list")],
        [InlineKeyboardButton("💰 المدفوعة", callback_data="adm_purchases_paid")],
        [InlineKeyboardButton("⏳ المعلقة", callback_data="adm_purchases_pending")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="adm_home")],
    ])


def kb_admin_broadcast():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 بث للجميع", callback_data="adm_bc_all")],
        [InlineKeyboardButton("💎 بث للمدفوعين", callback_data="adm_bc_pro")],
        [InlineKeyboardButton("🎁 بث للمجانيين", callback_data="adm_bc_free")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="adm_home")],
    ])


# ─────────────────────────── نصوص اللوحات ───────────────────────────
def txt_admin_main():
    s = DB.stats()
    sc = SCRAPER.last_stats()
    sf_status = "🟢 يعمل" if _finder_running() else "🔴 متوقف"

    sc_line = (f"خام: {sc.get('raw', 0)} · صالح: {sc.get('valid', 0)} · "
               f"جودة: {sc.get('quality', 0)} · محفوظ: {sc.get('stored', 0)}") if sc else "لم تكتمل دورة"

    purchases = DB.all_purchases(limit=1000)
    pending = sum(1 for p in purchases if p["status"] == "pending")

    return (
        f"<b>🛠 لوحة تحكم الأدمن</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 المستخدمون: <b>{s['users']}</b> · 💎 مدفوع: <b>{s['pro']}</b>\n"
        f"🔑 المفاتيح: <b>{s['keys']}</b>\n"
        f"🌐 البروكسيات: <b>{s['proxies']}</b>\n"
        f"🛒 المشتريات: <b>{len(purchases)}</b> · ⏳ معلقة: <b>{pending}</b>\n"
        f"📊 اليوم: <b>{s['today']}</b> بطاقة\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔄 آخر دورة جلب:\n{sc_line}\n"
        f"🏪 باحث المتاجر: {sf_status}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🕐 {time.strftime('%Y-%m-%d %H:%M:%S')}"
    )


def txt_admin_users():
    s = DB.stats()
    return (
        f"<b>👥 المستخدمون</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"إجمالي: <b>{s['users']}</b>\n"
        f"مدفوع: <b>{s['pro']}</b>\n"
        f"مجاني: <b>{s['users'] - s['pro']}</b>\n"
        f"نشط اليوم: <b>{s['today'] and '?'}</b>"
    )


def txt_admin_keys():
    keys = DB.list_keys(limit=30)
    if not keys:
        return "🔑 <b>المفاتيح</b>\n\nلا مفاتيح."
    lines = [f"<b>🔑 المفاتيح ({len(keys)})</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for r in keys[:15]:
        st = "🚫" if r["revoked"] else ("⌛️" if (r["expires_at"] or 0) < time.time() else "✅")
        devs = len(DB.devices_of(r["code"]))
        lines.append(
            f"{st} <code>{r['code']}</code>\n"
            f"   {r['label']} · {devs}/{r['max_devices']} جهاز"
        )
    return "\n".join(lines)


def txt_admin_proxies():
    s = DB.stats()
    sc = SCRAPER.last_stats()
    if not sc:
        return (f"<b>🌐 البروكسيات</b>\n\n"
                f"إجمالي: <b>{s['proxies']}</b>\n"
                f"لم تكتمل أي دورة جلب بعد.")
    return (
        f"<b>🌐 البروكسيات</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"إجمالي: <b>{s['proxies']}</b>\n\n"
        f"<b>آخر دورة:</b>\n"
        f"📦 خام: {sc.get('raw', 0)}\n"
        f"✅ صالح: {sc.get('valid', 0)}\n"
        f"🎯 جودة: {sc.get('quality', 0)}\n"
        f"💾 محفوظ: {sc.get('stored', 0)}\n"
        f"⏱ {sc.get('elapsed', 0)}s"
    )


def txt_admin_px_quality():
    """جودة المصادر."""
    stats = SCRAPER.source_stats()
    if not stats:
        return "🎯 <b>جودة المصادر</b>\n\nلا بيانات بعد."

    lines = [f"<b>🎯 جودة المصادر ({len(stats)})</b>\n━━━━━━━━━━━━━━━━━━━━"]
    # ترتيب حسب الفعالية
    items = []
    for src, s in stats.items():
        if s["tried"] > 0:
            eff = s["got"] / max(1, s["tried"])
            items.append((src, s, eff))
    items.sort(key=lambda x: -x[2])

    for src, s, eff in items[:15]:
        name = src.split("/")[2] if "//" in src else src[:30]
        lines.append(
            f"• <code>{html.escape(name[:25])}</code>\n"
            f"  tried: {s['tried']} · got: {s['got']} · eff: {eff:.1f}"
        )
    return "\n".join(lines)


def txt_admin_finder():
    status = "🟢 يعمل" if _finder_running() else "🔴 متوقف"
    lines = [f"<b>🏪 باحث المتاجر</b>\n━━━━━━━━━━━━━━━━━━━━\nالحالة: {status}\n"]
    try:
        if SF.STATE_FILE.exists():
            import json as _j
            st = _j.loads(SF.STATE_FILE.read_text(encoding="utf-8"))
            lines.append(
                f"📊 فحص: {st.get('total_checked', 0)}\n"
                f"✅ صالح: {st.get('total_good', 0)}\n"
                f"⏱ {st.get('elapsed', 0)}s"
            )
    except Exception:
        pass
    try:
        if SF.OUTPUT_FILE.exists():
            n = len([l for l in SF.OUTPUT_FILE.read_text(encoding="utf-8").splitlines() if l.strip()])
            lines.append(f"💾 متاجر محفوظة: {n}")
    except Exception:
        pass
    return "\n".join(lines)


def txt_admin_purchases(limit=20, status_filter=None):
    purchases = DB.all_purchases(limit=200)
    if status_filter:
        purchases = [p for p in purchases if p["status"] == status_filter]
    if not purchases:
        return "🛒 <b>المشتريات</b>\n\nلا مشتريات."

    lines = [f"<b>🛒 المشتريات ({len(purchases)})</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for p in purchases[:limit]:
        user = DB.get_user(p["tg_id"])
        uname = f"@{user['username']}" if user and user.get("username") else str(p["tg_id"])
        date = time.strftime("%Y-%m-%d", time.localtime(p["created_at"]))
        icon = "💰" if p["status"] == "paid" else "⏳"
        lines.append(
            f"{icon} <code>#{p['id']}</code> · {p['item_type']}:{p['item_id'] or '-'}\n"
            f"   👤 {html.escape(uname)} · ${p['amount']:.2f} · {date}"
        )
    return "\n".join(lines)


def _finder_running() -> bool:
    try:
        import main
        return bool(main.STORE_FINDER_TASK and not main.STORE_FINDER_TASK.done())
    except Exception:
        return False


# ─────────────────────────── المعالج الرئيسي ───────────────────────────
async def handle_admin_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    d = q.data

    import main
    if q.from_user.id not in main.ADMINS:
        return await q.answer("❌ غير مصرح.", show_alert=True)

    await q.answer()

    # الصفحة الرئيسية
    if d in ("adm_home", "adm_refresh"):
        return await q.edit_message_text(
            txt_admin_main(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_main())

    if d == "adm_close":
        return await q.edit_message_text("✅ تم إغلاق اللوحة.")

    if d == "adm_stats":
        return await q.edit_message_text(
            txt_admin_main(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_back())

    if d == "adm_users":
        return await q.edit_message_text(
            txt_admin_users(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_back())

    # المفاتيح
    if d == "adm_keys":
        return await q.edit_message_text(
            txt_admin_keys(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_keys())

    if d == "adm_keys_list":
        return await q.edit_message_text(
            txt_admin_keys(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_keys())

    if d == "adm_genkey":
        return await q.edit_message_text(
            "<b>➕ إنشاء مفاتيح</b>\n\n"
            "أرسل الأمر بالصيغة:\n"
            "<code>/genkey 30d 5</code>\n"
            "أو <code>/genkey LTD 1 5</code>\n\n"
            "المدد المتاحة:\n"
            "<code>" + " ".join(DB.DURATIONS) + "</code>",
            parse_mode=ParseMode.HTML, reply_markup=kb_admin_keys())

    if d == "adm_revoke":
        return await q.edit_message_text(
            "🚫 <b>إلغاء مفتاح</b>\n\nأرسل:\n<code>/revoke CODE</code>",
            parse_mode=ParseMode.HTML, reply_markup=kb_admin_keys())

    if d == "adm_resetdev":
        return await q.edit_message_text(
            "♻️ <b>تصفير أجهزة</b>\n\nأرسل:\n<code>/resetdev CODE</code>",
            parse_mode=ParseMode.HTML, reply_markup=kb_admin_keys())

    # البروكسيات
    if d == "adm_proxies":
        return await q.edit_message_text(
            txt_admin_proxies(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_proxies())

    if d == "adm_px_stats":
        return await q.edit_message_text(
            txt_admin_proxies(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_proxies())

    if d == "adm_px_last":
        s = SCRAPER.last_stats()
        t = SCRAPER.last_run()
        when = time.strftime("%H:%M:%S", time.localtime(t)) if t else "—"
        if not s:
            return await q.edit_message_text(
                "🔄 لم تكتمل أي دورة بعد.", reply_markup=kb_admin_proxies())
        return await q.edit_message_text(
            f"🔄 <b>آخر تحديث</b> — {when}\n\n"
            f"📦 خام: {s.get('raw', 0)}\n"
            f"✅ صالح: {s.get('valid', 0)}\n"
            f"🎯 جودة: {s.get('quality', 0)}\n"
            f"💾 محفوظ: {s.get('stored', 0)}\n"
            f"⏱ {s.get('elapsed', 0)}s",
            parse_mode=ParseMode.HTML, reply_markup=kb_admin_proxies())

    if d == "adm_px_quality":
        return await q.edit_message_text(
            txt_admin_px_quality(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_proxies())

    if d == "adm_px_fetch":
        try:
            await q.edit_message_text(
                "⏳ <b>جاري الجلب...</b>\n\n"
                "سيتم إعلامك عند الانتهاء.",
                reply_markup=kb_admin_proxies())
            result = await asyncio.to_thread(SCRAPER.run_cycle)
            text = (
                f"✅ <b>انتهت الدورة</b>\n\n"
                f"📦 خام: {result.get('raw', 0)}\n"
                f"✅ صالح: {result.get('valid', 0)}\n"
                f"🎯 جودة: {result.get('quality', 0)}\n"
                f"💾 محفوظ: {result.get('stored', 0)}\n"
                f"⏱ {result.get('elapsed', 0)}s"
            )
            if not result.get("ok"):
                text = f"❌ <b>فشلت الدورة</b>\n\n{result.get('reason', '?')}"
            return await q.edit_message_text(
                text, parse_mode=ParseMode.HTML,
                reply_markup=kb_admin_proxies())
        except Exception as e:
            return await q.edit_message_text(
                f"❌ خطأ: {type(e).__name__}",
                reply_markup=kb_admin_proxies())

    # باحث المتاجر
    if d == "adm_finder":
        return await q.edit_message_text(
            txt_admin_finder(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_finder())

    if d == "adm_finder_status":
        return await q.edit_message_text(
            txt_admin_finder(), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_finder())

    if d == "adm_finder_start":
        if _finder_running():
            return await q.answer("⚠️ يعمل بالفعل.", show_alert=True)
        await main.start_finder_from_panel(ctx.application)
        return await q.edit_message_text(
            "✅ بدأ باحث المتاجر.\nستصلك المتاجر الصالحة هنا.",
            reply_markup=kb_admin_finder())

    if d == "adm_finder_stop":
        if not _finder_running():
            return await q.answer("⚠️ متوقف بالفعل.", show_alert=True)
        main.stop_finder_from_panel()
        return await q.edit_message_text(
            "🛑 تم إيقاف باحث المتاجر.",
            reply_markup=kb_admin_finder())

    if d == "adm_finder_stores":
        try:
            lines = []
            if SF.OUTPUT_FILE.exists():
                urls = [l.strip() for l in SF.OUTPUT_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
                if urls:
                    for u in urls[-20:]:
                        lines.append(f"<code>{u}</code>")
                    body = "\n".join(lines)
                    if len(urls) > 20:
                        body += f"\n\n... و {len(urls) - 20} أخرى"
                    return await q.edit_message_text(
                        f"<b>📋 آخر 20 متجر</b>\n\n{body}",
                        parse_mode=ParseMode.HTML,
                        reply_markup=kb_admin_finder())
        except Exception:
            pass
        return await q.edit_message_text(
            "لا متاجر محفوظة بعد.",
            reply_markup=kb_admin_finder())

    # المشتريات
    if d == "adm_purchases":
        return await q.edit_message_text(
            txt_admin_purchases(limit=10), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_purchases())

    if d == "adm_purchases_list":
        return await q.edit_message_text(
            txt_admin_purchases(limit=20), parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_purchases())

    if d == "adm_purchases_paid":
        return await q.edit_message_text(
            txt_admin_purchases(limit=20, status_filter="paid"),
            parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_purchases())

    if d == "adm_purchases_pending":
        return await q.edit_message_text(
            txt_admin_purchases(limit=20, status_filter="pending"),
            parse_mode=ParseMode.HTML,
            reply_markup=kb_admin_purchases())

    # البث
    if d == "adm_broadcast":
        return await q.edit_message_text(
            "📢 <b>البث</b>\n\n"
            "أرسل النص عبر الأمر:\n"
            "<code>/broadcast نص</code>\n\n"
            "أو اختر الفئة:",
            parse_mode=ParseMode.HTML, reply_markup=kb_admin_broadcast())

    if d == "adm_bc_all":
        return await q.edit_message_text(
            "📢 <b>بث للجميع</b>\n\nأرسل:\n<code>/broadcast نص</code>",
            parse_mode=ParseMode.HTML, reply_markup=kb_admin_broadcast())

    if d == "adm_bc_pro":
        return await q.edit_message_text(
            "💎 <b>بث للمدفوعين</b>\n\nأرسل:\n<code>/broadcast_pro نص</code>",
            parse_mode=ParseMode.HTML, reply_markup=kb_admin_broadcast())

    if d == "adm_bc_free":
        return await q.edit_message_text(
            "🎁 <b>بث للمجانيين</b>\n\nأرسل:\n<code>/broadcast_free نص</code>",
            parse_mode=ParseMode.HTML, reply_markup=kb_admin_broadcast())


# ─────────────────────────── أمر /panel ───────────────────────────
async def panel_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    import main
    if update.effective_user.id not in main.ADMINS:
        return
    await update.message.reply_text(
        txt_admin_main(), parse_mode=ParseMode.HTML,
        reply_markup=kb_admin_main())
