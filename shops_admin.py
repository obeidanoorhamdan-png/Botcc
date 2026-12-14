"""إدارة المتاجر — صلاحيات كاملة للأدمن."""
import html
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode

import db as DB
import shop_checker as SC

PER_PAGE = 8
WAIT = set()
REASON_MAX = 10


def _kb(rows):
    return InlineKeyboardMarkup(rows)


def kb_home():
    return _kb([
        [InlineKeyboardButton("➕ إضافة متجر", callback_data="sh_add"),
         InlineKeyboardButton("📥 استيراد ملف", callback_data="sh_add_file")],
        [InlineKeyboardButton("✅ معتمدة", callback_data="sh_list:approved:0"),
         InlineKeyboardButton("⏳ معلقة", callback_data="sh_list:pending:0")],
        [InlineKeyboardButton("❌ مرفوضة", callback_data="sh_list:rejected:0"),
         InlineKeyboardButton("🔄 إعادة فحص الكل", callback_data="sh_recheck_all")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="adm_home")],
    ])


def txt_home():
    a = DB.count_shops("approved")
    p = DB.count_shops("pending")
    r = DB.count_shops("rejected")
    tot = DB.count_shops()
    return (
        "🏪 <b>إدارة المتاجر</b>\n\n"
        f"📦 الإجمالي: <b>{tot}</b>\n"
        f"✅ معتمدة: <b>{a}</b>\n"
        f"⏳ معلقة: <b>{p}</b>\n"
        f"❌ مرفوضة: <b>{r}</b>\n\n"
        "الأدمن يتحكم كاملاً: إضافة، فحص، اعتماد، رفض، حذف، إعادة فحص."
    )


def txt_item(s):
    icon = {"approved": "✅", "pending": "⏳", "rejected": "❌"}.get(s["status"], "❔")
    return (
        f"{icon} <b>{html.escape(s['domain'])}</b>\n\n"
        f"🆔 <code>{s['id']}</code>\n"
        f"📦 المنتجات: {s['product_count']}\n"
        f"💳 دفع مباشر: {'✅' if s['has_direct_payment'] else '❌'}\n"
        f"💰 السعر: ${s['price_min']:.0f}-${s['price_max']:.0f} {html.escape(s['currency'] or '')}\n"
        f"📝 {html.escape((s['sample_product'] or '')[:80])}\n"
        f"📋 السبب: {html.escape((s['reason'] or '-')[:120])}\n"
        f"🔁 الاستخدام: {s['use_count'] or 0}"
    )


def kb_item(sid):
    return _kb([
        [InlineKeyboardButton("✅ اعتماد", callback_data=f"sh_ok:{sid}"),
         InlineKeyboardButton("❌ رفض", callback_data=f"sh_no:{sid}")],
        [InlineKeyboardButton("🔄 إعادة فحص", callback_data=f"sh_re:{sid}"),
         InlineKeyboardButton("🗑 حذف", callback_data=f"sh_del:{sid}")],
        [InlineKeyboardButton("🔙 القائمة", callback_data="sh_list:pending:0")],
    ])


def _report(good, bad, total):
    out = [f"<b>📊 نتيجة الفحص</b>\n",
           f"📦 المجموع: {total}", f"✅ صالح: {len(good)}", f"❌ فاشل: {len(bad)}\n"]
    if good:
        out.append("<b>✅ صالح:</b>")
        for u in good[:15]:
            out.append(f"• <code>{html.escape(u)}</code>")
        if len(good) > 15:
            out.append(f"... و {len(good) - 15}")
    if bad:
        out.append("\n<b>❌ فاشل:</b>")
        for u, rsn in bad[:REASON_MAX]:
            out.append(f"• <code>{html.escape(u)}</code> — {html.escape(rsn)}")
        if len(bad) > REASON_MAX:
            out.append(f"... و {len(bad) - REASON_MAX}")
    return "\n".join(out)[:4000]


async def process_urls(update, ctx, urls, admin_id):
    seen, clean = set(), []
    for u in urls:
        u = str(u).strip()
        if not u:
            continue
        if not u.startswith(("http://", "https://")):
            u = "https://" + u
        u = u.rstrip("/")
        if u not in seen:
            seen.add(u)
            clean.append(u)
    if not clean:
        return await update.message.reply_text("❌ لا روابط صالحة.")

    msg = await update.message.reply_text(
        f"🔍 <b>فحص {len(clean)} متجر...</b>", parse_mode=ParseMode.HTML)

    good, bad = [], []
    for i, url in enumerate(clean, 1):
        try:
            shop = DB.add_shop(url, admin_id)
        except Exception:
            continue
        try:
            res = await SC.check_shop(url)
        except Exception as e:
            res = {"ok": False, "reason": type(e).__name__, "product_count": 0,
                   "has_direct_payment": False, "price_min": 0, "price_max": 0,
                   "currency": "USD", "sample_product": ""}
        try:
            DB.update_shop_check(shop["id"], res["ok"], res["product_count"],
                                 res["has_direct_payment"], res["price_min"],
                                 res["price_max"], res["currency"],
                                 res["sample_product"], res["reason"])
        except Exception:
            pass
        (good if res["ok"] else bad).append(url if res["ok"] else (url, res["reason"]))
        if i % 3 == 0 or i == len(clean):
            try:
                await msg.edit_text(
                    f"🔍 <b>فحص {i}/{len(clean)}</b>\n\n"
                    f"✅ صالح: {len(good)}\n❌ فاشل: {len(bad)}",
                    parse_mode=ParseMode.HTML)
            except Exception:
                pass

    return await msg.edit_text(_report(good, bad, len(clean)),
                               parse_mode=ParseMode.HTML, reply_markup=kb_home())


async def handle(update, ctx):
    q = update.callback_query
    d = q.data
    await q.answer()

    if d == "sh_home":
        return await q.edit_message_text(txt_home(), parse_mode=ParseMode.HTML,
                                         reply_markup=kb_home())

    if d == "sh_add":
        WAIT.add(q.from_user.id)
        return await q.edit_message_text(
            "📥 أرسل رابط المتجر (أو عدة روابط، رابط في كل سطر).",
            reply_markup=_kb([[InlineKeyboardButton("❌ إلغاء", callback_data="sh_home")]]))

    if d == "sh_add_file":
        WAIT.add(q.from_user.id)
        return await q.edit_message_text(
            "📄 أرسل ملف .txt فيه رابط في كل سطر.",
            reply_markup=_kb([[InlineKeyboardButton("❌ إلغاء", callback_data="sh_home")]]))

    if d.startswith("sh_list:"):
        _, status, page = d.split(":")
        page = int(page)
        rows = DB.list_shops(status=status, limit=1000)
        if not rows:
            return await q.edit_message_text("لا متاجر.", reply_markup=kb_home())
        chunk = rows[page * PER_PAGE:(page + 1) * PER_PAGE]
        btns = []
        for s in chunk:
            icon = {"approved": "✅", "pending": "⏳", "rejected": "❌"}.get(s["status"], "❔")
            btns.append([InlineKeyboardButton(f"{icon} {s['domain'][:34]}",
                                              callback_data=f"sh_view:{s['id']}")])
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("◀️", callback_data=f"sh_list:{status}:{page - 1}"))
        if (page + 1) * PER_PAGE < len(rows):
            nav.append(InlineKeyboardButton("▶️", callback_data=f"sh_list:{status}:{page + 1}"))
        if nav:
            btns.append(nav)
        btns.append([InlineKeyboardButton("🔙 رجوع", callback_data="sh_home")])
        return await q.edit_message_text(
            f"<b>📋 {status}</b> — {len(rows)} · صفحة {page + 1}",
            parse_mode=ParseMode.HTML, reply_markup=_kb(btns))

    if d.startswith("sh_view:"):
        s = DB.get_shop(int(d.split(":")[1]))
        if not s:
            return await q.edit_message_text("غير موجود.", reply_markup=kb_home())
        return await q.edit_message_text(txt_item(s), parse_mode=ParseMode.HTML,
                                         reply_markup=kb_item(s["id"]))

    if d.startswith("sh_ok:"):
        sid = int(d.split(":")[1])
        DB.approve_shop(sid)
        s = DB.get_shop(sid)
        return await q.edit_message_text("✅ تم الاعتماد\n\n" + txt_item(s),
                                         parse_mode=ParseMode.HTML, reply_markup=kb_item(sid))

    if d.startswith("sh_no:"):
        sid = int(d.split(":")[1])
        DB.reject_shop(sid)
        s = DB.get_shop(sid)
        return await q.edit_message_text("❌ تم الرفض\n\n" + txt_item(s),
                                         parse_mode=ParseMode.HTML, reply_markup=kb_item(sid))

    if d.startswith("sh_del:"):
        sid = int(d.split(":")[1])
        DB.delete_shop(sid)
        return await q.edit_message_text("🗑 تم الحذف.", reply_markup=kb_home())

    if d.startswith("sh_re:"):
        sid = int(d.split(":")[1])
        s = DB.get_shop(sid)
        if not s:
            return await q.edit_message_text("غير موجود.", reply_markup=kb_home())
        await q.edit_message_text("🔄 جاري الفحص...")
        res = await SC.check_shop(s["url"])
        DB.update_shop_check(sid, res["ok"], res["product_count"],
                             res["has_direct_payment"], res["price_min"],
                             res["price_max"], res["currency"],
                             res["sample_product"], res["reason"])
        s = DB.get_shop(sid)
        head = "✅ صالح" if res["ok"] else "❌ غير صالح"
        return await q.edit_message_text(head + "\n\n" + txt_item(s),
                                         parse_mode=ParseMode.HTML, reply_markup=kb_item(sid))

    if d == "sh_recheck_all":
        shops = DB.list_shops(limit=1000)
        if not shops:
            return await q.edit_message_text("لا متاجر.", reply_markup=kb_home())
        await q.edit_message_text(f"🔄 إعادة فحص {len(shops)} متجر...")
        ok = 0
        for i, s in enumerate(shops, 1):
            try:
                res = await SC.check_shop(s["url"])
            except Exception as e:
                res = {"ok": False, "reason": type(e).__name__, "product_count": 0,
                       "has_direct_payment": False, "price_min": 0, "price_max": 0,
                       "currency": "USD", "sample_product": ""}
            DB.update_shop_check(s["id"], res["ok"], res["product_count"],
                                 res["has_direct_payment"], res["price_min"],
                                 res["price_max"], res["currency"],
                                 res["sample_product"], res["reason"])
            ok += 1 if res["ok"] else 0
            if i % 5 == 0:
                try:
                    await q.edit_message_text(f"🔄 {i}/{len(shops)} · صالح {ok}")
                except Exception:
                    pass
        return await q.edit_message_text(
            f"✅ انتهى\n\n📊 صالح: {ok}/{len(shops)}",
            parse_mode=ParseMode.HTML, reply_markup=kb_home())
