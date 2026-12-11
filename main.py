import asyncio
asyncio.set_event_loop(asyncio.new_event_loop())

import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler,
    ContextTypes, MessageHandler, filters,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("elite_numbers")
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
try:
    ADMIN_ID = int(os.getenv("ADMIN_ID", "0").strip())
except ValueError:
    ADMIN_ID = 0
PORT = int(os.getenv("PORT", "10000"))
DB_PATH = os.getenv("DB_PATH", "orders.db")
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "").strip().lstrip("@")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            username TEXT, product TEXT NOT NULL, price REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending', created_at TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, username TEXT, points INTEGER NOT NULL DEFAULT 0,
            joined_at TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS services (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '', price REAL NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1)""")
        con.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute("""CREATE TABLE IF NOT EXISTS referrals (
            invited_id INTEGER PRIMARY KEY, referrer_id INTEGER NOT NULL,
            created_at TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS topups (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            amount REAL NOT NULL, method TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', created_at TEXT)""")
        cols = {r['name'] for r in con.execute('PRAGMA table_info(orders)')}
        if 'created_at' not in cols:
            con.execute('ALTER TABLE orders ADD COLUMN created_at TEXT')
        if 'status' not in cols:
            con.execute("ALTER TABLE orders ADD COLUMN status TEXT DEFAULT 'pending'")
        con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('force_channel','@cccvc300')")
        con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('referral_points','10')")
        if con.execute('SELECT COUNT(*) FROM services').fetchone()[0] == 0:
            con.executemany('INSERT INTO services(name,description,price) VALUES(?,?,?)', [
                ('تصميم صورة', 'تصميم صورة أو شعار حسب طلبك', 8.0),
                ('كتابة وصف', 'كتابة وصف أو منشور قصير', 3.0),
                ('خدمة رقمية عامة', 'خدمة رقمية مشروعة تُسلّم يدوياً', 5.0),
            ])


def get_setting(key, default=''):
    with db() as con:
        r = con.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return r['value'] if r else default


def set_setting(key, value):
    with db() as con:
        con.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, str(value)))


def admin(uid):
    return bool(ADMIN_ID) and uid == ADMIN_ID


def home_kb(uid):
    rows = [
        [InlineKeyboardButton('🛍 عرض الخدمات', callback_data='services')],
        [InlineKeyboardButton('📦 طلباتي', callback_data='myorders'), InlineKeyboardButton('⭐ نقاطي', callback_data='points')],
        [InlineKeyboardButton('👥 رابط الدعوة', callback_data='referral')],
        [InlineKeyboardButton('☎️ الدعم الفني', callback_data='support')],
    ]
    if admin(uid):
        rows.append([InlineKeyboardButton('⚙️ لوحة الإدارة', callback_data='admin')])
    return InlineKeyboardMarkup(rows)


def admin_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('📦 إدارة الطلبات', callback_data='admin_orders')],
        [InlineKeyboardButton('🛍 إدارة الخدمات', callback_data='admin_services')],
        [InlineKeyboardButton('📊 الإحصائيات', callback_data='admin_stats')],
        [InlineKeyboardButton('👥 إعدادات الإحالات', callback_data='admin_referrals')],
        [InlineKeyboardButton('📢 إعداد الاشتراك الإجباري', callback_data='admin_channel')],
        [InlineKeyboardButton('🏠 الرئيسية', callback_data='home')],
    ])


def register_user(user):
    with db() as con:
        con.execute('INSERT OR IGNORE INTO users(user_id,username,joined_at) VALUES(?,?,?)', (user.id, user.username or '', now()))
        con.execute('UPDATE users SET username=? WHERE user_id=?', (user.username or '', user.id))


async def is_subscribed(context, uid):
    channel = get_setting('force_channel', '@cccvc300').strip()
    if not channel:
        return True
    if not channel.startswith('@'):
        channel = '@' + channel
    try:
        member = await context.bot.get_chat_member(channel, uid)
        return member.status in ('member', 'administrator', 'creator')
    except Exception as e:
        log.warning('Membership check failed: %s', e)
        return False


async def gate(update, context):
    uid = update.effective_user.id
    if await is_subscribed(context, uid):
        return True
    channel = get_setting('force_channel', '@cccvc300').strip().lstrip('@')
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton('📢 الاشتراك بالقناة', url=f'https://t.me/{channel}')],
        [InlineKeyboardButton('✅ تحقّق من الاشتراك', callback_data='verify')],
    ])
    msg = '🔒 اشترك في قناة @' + channel + ' أولاً، ثم اضغط تحقق من الاشتراك.'
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(msg, reply_markup=markup)
    else:
        await update.effective_message.reply_text(msg, reply_markup=markup)
    return False


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await gate(update, context):
        return
    user = update.effective_user
    with db() as con:
        new_user = con.execute('SELECT 1 FROM users WHERE user_id=?', (user.id,)).fetchone() is None
    register_user(user)
    if new_user and context.args and context.args[0].startswith('ref_'):
        try:
            referrer = int(context.args[0][4:])
            if referrer != user.id:
                with db() as con:
                    exists = con.execute('SELECT 1 FROM users WHERE user_id=?', (referrer,)).fetchone()
                    cur = con.execute('INSERT OR IGNORE INTO referrals(invited_id,referrer_id,created_at) VALUES(?,?,?)', (user.id, referrer, now()))
                    if exists and cur.rowcount:
                        pts = max(0, int(get_setting('referral_points', '10')))
                        con.execute('UPDATE users SET points=points+? WHERE user_id=?', (pts, referrer))
                        try:
                            await context.bot.send_message(referrer, f'🎉 إحالة جديدة! حصلت على {pts} نقطة.')
                        except Exception:
                            pass
        except ValueError:
            pass
    await update.effective_message.reply_text('أهلاً بك في متجر أرقام النخبة ✨\nاختر من القائمة:', reply_markup=home_kb(user.id))


async def show_services(message):
    with db() as con:
        rows = con.execute('SELECT * FROM services WHERE active=1 ORDER BY id').fetchall()
    if not rows:
        await message.reply_text('لا توجد خدمات متاحة حالياً.')
        return
    for s in rows:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"🛒 اطلب — ${s['price']:.2f}", callback_data=f"buy_{s['id']}")]])
        await message.reply_text(f"🛍 {s['name']}\n{s['description']}\nالسعر: ${s['price']:.2f}", reply_markup=kb)


async def admin_orders(message):
    with db() as con:
        rows = con.execute("SELECT * FROM orders WHERE status IN ('pending','approved') ORDER BY id DESC LIMIT 20").fetchall()
    if not rows:
        await message.reply_text('لا توجد طلبات معلّقة حالياً.')
        return
    for r in rows:
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton('✅ قبول', callback_data=f"order_approved_{r['id']}"), InlineKeyboardButton('❌ رفض', callback_data=f"order_rejected_{r['id']}")],
            [InlineKeyboardButton('🏁 إكمال الطلب', callback_data=f"order_completed_{r['id']}")],
        ])
        await message.reply_text(f"طلب #{r['id']}\nالمستخدم: {r['user_id']}\nالخدمة: {r['product']}\nالسعر: ${float(r['price']):.2f}\nالحالة: {r['status']}", reply_markup=kb)


async def admin_services(message):
    with db() as con:
        rows = con.execute('SELECT * FROM services ORDER BY id').fetchall()
    buttons = [[InlineKeyboardButton('➕ إضافة خدمة', callback_data='service_add')]]
    for s in rows:
        buttons.append([InlineKeyboardButton(f"#{s['id']} {s['name']} ({'مفعّلة' if s['active'] else 'متوقفة'})", callback_data=f"service_toggle_{s['id']}"), InlineKeyboardButton('🗑 حذف', callback_data=f"service_delete_{s['id']}")])
    buttons.append([InlineKeyboardButton('⬅️ لوحة الإدارة', callback_data='admin')])
    await message.reply_text('🛠 إدارة الخدمات: اضغط على الخدمة لتفعيلها أو إيقافها.', reply_markup=InlineKeyboardMarkup(buttons))


async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data or ''
    uid = q.from_user.id
    if data == 'verify':
        if await is_subscribed(context, uid):
            register_user(q.from_user)
            await q.answer('تم التحقق بنجاح ✅', show_alert=True)
            await q.message.reply_text('أهلاً بك!', reply_markup=home_kb(uid))
        else:
            await q.answer('لم يظهر اشتراكك بعد.', show_alert=True)
        return
    if not await gate(update, context):
        return
    if data.startswith(('admin', 'order_', 'service_')) and not admin(uid):
        await q.answer('هذا القسم للمالك فقط.', show_alert=True)
        return
    await q.answer()
    if data == 'home':
        await q.message.reply_text('القائمة الرئيسية:', reply_markup=home_kb(uid))
    elif data == 'services':
        await show_services(q.message)
    elif data == 'myorders':
        with db() as con:
            rows = con.execute('SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 15', (uid,)).fetchall()
        text = '\n'.join(f"#{r['id']} — {r['product']} — ${float(r['price']):.2f} — {r['status']}" for r in rows) or 'ليس لديك طلبات حتى الآن.'
        await q.message.reply_text('📦 طلباتك:\n' + text)
    elif data == 'points':
        with db() as con:
            r = con.execute('SELECT points FROM users WHERE user_id=?', (uid,)).fetchone()
        await q.message.reply_text(f"⭐ نقاطك: {r['points'] if r else 0}")
    elif data == 'referral':
        me = await context.bot.get_me()
        await q.message.reply_text(f"👥 رابط دعوتك:\nhttps://t.me/{me.username}?start=ref_{uid}\nمكافأة الإحالة: {get_setting('referral_points','10')} نقطة.")
    elif data == 'support':
        await q.message.reply_text(f"الدعم الفني: @{SUPPORT_USERNAME}" if SUPPORT_USERNAME else 'يرجى مراسلة إدارة المتجر.')
    elif data == 'admin':
        await q.message.reply_text('⚙️ لوحة الإدارة:', reply_markup=admin_kb())
    elif data == 'admin_orders':
        await admin_orders(q.message)
    elif data == 'admin_services':
        await admin_services(q.message)
    elif data == 'admin_stats':
        with db() as con:
            users = con.execute('SELECT COUNT(*) FROM users').fetchone()[0]
            orders = con.execute('SELECT COUNT(*) FROM orders').fetchone()[0]
            pending = con.execute("SELECT COUNT(*) FROM orders WHERE status='pending'").fetchone()[0]
            completed = con.execute("SELECT COUNT(*) FROM orders WHERE status='completed'").fetchone()[0]
        await q.message.reply_text(f'📊 الإحصائيات\nالمستخدمون: {users}\nالطلبات: {orders}\nالمعلقة: {pending}\nالمكتملة: {completed}')
    elif data == 'admin_referrals':
        context.user_data['admin_action'] = 'points'
        await q.message.reply_text(f"عدد نقاط الإحالة الحالي {get_setting('referral_points','10')}\nأرسل العدد الجديد.")
    elif data == 'admin_channel':
        context.user_data['admin_action'] = 'channel'
        await q.message.reply_text('أرسل معرف القناة مثل @cccvc300.')
    elif data.startswith('buy_'):
        try:
            sid = int(data.split('_', 1)[1])
        except ValueError:
            return
        with db() as con:
            s = con.execute('SELECT * FROM services WHERE id=? AND active=1', (sid,)).fetchone()
            if not s:
                await q.message.reply_text('الخدمة غير متاحة.')
                return
            cur = con.execute('INSERT INTO orders(user_id,username,product,price,status,created_at) VALUES(?,?,?,?,?,?)', (uid, q.from_user.username or '', s['name'], float(s['price']), 'pending', now()))
            oid = cur.lastrowid
        await q.message.reply_text(f'تم تسجيل طلبك #{oid} وهو قيد المراجعة.')
        if ADMIN_ID:
            try:
                await context.bot.send_message(ADMIN_ID, f"طلب جديد #{oid}\nالمستخدم: {uid}\nالخدمة: {s['name']}\nالسعر: ${float(s['price']):.2f}")
            except Exception as e:
                log.warning('Admin notification failed: %s', e)
    elif data.startswith('order_'):
        _, status, raw_id = data.split('_', 2)
        oid = int(raw_id)
        with db() as con:
            r = con.execute('SELECT user_id FROM orders WHERE id=?', (oid,)).fetchone()
            if r:
                con.execute('UPDATE orders SET status=? WHERE id=?', (status, oid))
        if r:
            notice = {'approved':'تم قبول طلبك وهو قيد التنفيذ.', 'rejected':'تم رفض الطلب، تواصل مع الدعم.', 'completed':'🎉 تم إكمال طلبك.'}.get(status, 'تم تحديث طلبك.')
            try:
                await context.bot.send_message(r['user_id'], f'تحديث الطلب #{oid}: {notice}')
            except Exception:
                pass
            await q.message.reply_text(f'تم تحديث الطلب #{oid}.')
    elif data == 'service_add':
        context.user_data['admin_action'] = 'add_service'
        await q.message.reply_text('أرسل: اسم الخدمة | الوصف | السعر\nمثال: تصميم شعار | شعار حسب الطلب | 5')
    elif data.startswith('service_toggle_'):
        sid = int(data.rsplit('_', 1)[1])
        with db() as con:
            con.execute('UPDATE services SET active=1-active WHERE id=?', (sid,))
        await admin_services(q.message)
    elif data.startswith('service_delete_'):
        sid = int(data.rsplit('_', 1)[1])
        with db() as con:
            con.execute('DELETE FROM services WHERE id=?', (sid,))
        await q.message.reply_text('تم حذف الخدمة.')
        await admin_services(q.message)


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    action = context.user_data.get('admin_action')
    if not action:
        return
    if not admin(update.effective_user.id):
        context.user_data.pop('admin_action', None)
        return
    text = (update.effective_message.text or '').strip()
    if action == 'points':
        try:
            value = int(text)
            if not 0 <= value <= 100000:
                raise ValueError
        except ValueError:
            await update.effective_message.reply_text('أرسل عدداً صحيحاً بين 0 و100000.')
            return
        set_setting('referral_points', value)
        await update.effective_message.reply_text(f'تم ضبط نقاط الإحالة إلى {value}.')
    elif action == 'channel':
        if not text.startswith('@'):
            await update.effective_message.reply_text('يجب أن يبدأ معرف القناة بعلامة @.')
            return
        set_setting('force_channel', text)
        await update.effective_message.reply_text(f'تم ضبط قناة الاشتراك إلى {text}.')
    elif action == 'add_service':
        parts = [p.strip() for p in text.split('|')]
        if len(parts) != 3 or not parts[0] or not parts[1]:
            await update.effective_message.reply_text('الصيغة: اسم الخدمة | الوصف | السعر')
            return
        try:
            price = float(parts[2])
            if price < 0:
                raise ValueError
        except ValueError:
            await update.effective_message.reply_text('السعر يجب أن يكون رقماً موجباً.')
            return
        with db() as con:
            con.execute('INSERT INTO services(name,description,price) VALUES(?,?,?)', (parts[0], parts[1], price))
        await update.effective_message.reply_text('تمت إضافة الخدمة بنجاح.')
    context.user_data.pop('admin_action', None)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'Elite Numbers bot is running'
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, fmt, *args):
        return


def main():
    if not BOT_TOKEN:
        raise RuntimeError('BOT_TOKEN غير مضبوط في Environment Variables على Render.')
    if not ADMIN_ID:
        raise RuntimeError('ADMIN_ID غير مضبوط أو ليس رقماً صحيحاً في Render.')
    init_db()
    threading.Thread(target=lambda: ThreadingHTTPServer(('0.0.0.0', PORT), HealthHandler).serve_forever(), daemon=True).start()
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler('start', start))
    app.add_handler(CommandHandler('admin', lambda u, c: admin_command(u, c)))
    app.add_handler(CallbackQueryHandler(callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    log.info('Elite Numbers bot started')
    app.run_polling(drop_pending_updates=True)


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin(update.effective_user.id):
        await update.effective_message.reply_text('هذا الأمر للمالك فقط.')
        return
    if await gate(update, context):
        await update.effective_message.reply_text('⚙️ لوحة الإدارة:', reply_markup=admin_kb())


if __name__ == '__main__':
    main()
