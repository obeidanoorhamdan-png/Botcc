"""لوحة الأدمن."""
import html
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode

import db as DB
import shops_admin as SADM

STARTED = time.time()


def set_started(t):
    global STARTED
    STARTED = t


def _kb(rows):
    return InlineKeyboardMarkup(rows)


def kb_admin_main():
    return _kb([
        [InlineKeyboardButton("📊 إحصائيات", callback_data="adm_stats"),
         InlineKeyboardButton("🏪 المتاجر", callback_data="adm_shops")],
        [InlineKeyboardButton("🔑 المفاتيح", callback_data="adm_keys"),
         InlineKeyboardButton("👥 المستخدمون", callback_data="adm_users")],
        [InlineKeyboardButton("🌐 البروكسي", callback_data="adm_proxy"),
         InlineKeyboardButton("📖 الأوامر", callback_data="adm_help")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="home")],
    ])


def txt_admin_main():
    s = DB.stats()
    return (
        "🛠 <b>لوحة الأدمن</b>\n\n"
        f"👥 المستخدمون: <b>{s['users']}</b>\n"
        f"💎 برو: <b>{s['pro']}</b>\n"
        f"🏪 متاجر معتمدة: <b>{DB.count_shops('approved')}</b>\n"
        f"⏳ معلقة: <b>{DB.count_shops('pending')}</b>\n"
        f"🔑 مفاتيح نشطة: <b>{s['keys']}</b>\n"
        f"🌐 بروكسي: <b>{s['proxies']}</b>\n"
        f"📈 فحوصات اليوم: <b>{s['today']}</b>\n"
        f"⏱ التشغيل: {round(time.time() - STARTED)}s\n"
    )


def _txt_stats():
    s = DB.stats()
    return (
        "📊 <b>إحصائيات مباشرة</b>\n\n"
        f"👥 المستخدمون: <b>{s['users']}</b>\n"
        f"💎 برو: <b>{s['pro']}</b>\n"
        f"🔑 مفاتيح: <b>{s['keys']}</b>\n"
        f"🌐 بروكسي: <b>{s['proxies']}</b>\n"
        f"📈 اليوم: <b>{s['today']}</b>\n\n"
        f"🏪 ✅ {DB.count_shops('approved')} · ⏳ {DB.count_shops('pending')} · "
        f"❌ {DB.count_shops('rejected')}\n\n"
        f"⚙️ بروكسي الفحص: {'✅' if DB.get_bool_setting('proxy_enabled', False) else '❌'}\n"
        f"⏱ {round(time.time() - STARTED)}s"
    )


def _kb_stats():
    return _kb([[InlineKeyboardButton("🔄 تحديث", callback_data="adm_stats")],
                [InlineKeyboardButton("🔙 رجوع", callback_data="adm_home")]])


def _txt_keys():
    rows = DB.list_keys(20)
    out = ["<b>🔑 آخر المفاتيح</b>\n"]
    if not rows:
        out.append("لا مفاتيح.")
    for r in rows:
        st = "🚫" if r["revoked"] else ("⌛️" if (r["expires_at"] or 0) < time.time() else "✅")
        out.append(f"{st} <code>{r['code']}</code> · {r['label']} · "
                   f"{len(DB.devices_of(r['code']))}/{r.get('slots') or 1}")
    out.append("\n<code>/genkey 30d 5 10 1</code>")
    out.append("<code>/revoke CODE</code> · <code>/resetdev CODE</code>")
    return "\n".join(out)[:4000]


def _txt_users():
    rows = DB.all_users()[-15:]
    out = ["<b>👥 آخر المستخدمين</b>\n"]
    for r in rows:
        u = DB.get_user(r["tg_id"])
        if not u:
            continue
        eff = DB.effective(u)
        out.append(f"• <code>{u['tg_id']}</code> · {eff['plan']} · "
                   f"{html.escape(u.get('first_name') or '—')}")
    return "\n".join(out)[:4000] or "لا مستخدمين."


def _txt_help():
    return (
        "<b>📖 أوامر الأدمن</b>\n\n"
        "<code>/genkey 30d 5 10 1</code> — مفتاح\n"
        "<code>/keys</code> · <code>/revoke CODE</code> · <code>/resetdev CODE</code>\n"
        "<code>/broadcast</code> · <code>/broadcast_pro</code> · <code>/broadcast_free</code>\n"
        "<code>/proxytoggle</code> — بروكسي الفحص\n"
        "<code>/stats</code> — إحصائيات مباشرة\n\n"
        "🏪 إدارة المتاجر من زر «المتاجر»:\n"
        "إضافة فردية · استيراد ملف · اعتماد · رفض · حذف · إعادة فحص · فحص الكل"
    )


async def handle_admin_callback(update, ctx):
    q = update.callback_query
    d = q.data
    await q.answer()

    if d == "adm_home":
        return await q.edit_message_text(txt_admin_main(), parse_mode=ParseMode.HTML,
                                         reply_markup=kb_admin_main())
    if d == "adm_stats":
        return await q.edit_message_text(_txt_stats(), parse_mode=ParseMode.HTML,
                                         reply_markup=_kb_stats())
    if d == "adm_shops":
        return await q.edit_message_text(SADM.txt_home(), parse_mode=ParseMode.HTML,
                                         reply_markup=SADM.kb_home())
    if d == "adm_keys":
        return await q.edit_message_text(_txt_keys(), parse_mode=ParseMode.HTML,
                                         reply_markup=_kb([
                                             [InlineKeyboardButton("🔙 رجوع",
                                                                   callback_data="adm_home")]]))
    if d == "adm_users":
        return await q.edit_message_text(_txt_users(), parse_mode=ParseMode.HTML,
                                         reply_markup=_kb([
                                             [InlineKeyboardButton("🔙 رجوع",
                                                                   callback_data="adm_home")]]))
    if d == "adm_proxy":
        cur = DB.get_bool_setting("proxy_enabled", False)
        DB.set_bool_setting("proxy_enabled", not cur)
        return await q.edit_message_text(
            f"🌐 بروكسي الفحص: {'❌ معطّل' if cur else '✅ مفعّل'}",
            reply_markup=_kb([[InlineKeyboardButton("🔙 رجوع", callback_data="adm_home")]]))
    if d == "adm_help":
        return await q.edit_message_text(_txt_help(), parse_mode=ParseMode.HTML,
                                         reply_markup=_kb([
                                             [InlineKeyboardButton("🔙 رجوع",
                                                                   callback_data="adm_home")]]))
