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
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("elite_numbers")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "").strip().lstrip("@")
DB_PATH = os.getenv("DB_PATH", "orders.db")
PORT = int(os.getenv("PORT", "10000"))

# خدمات رقمية مشروعة فقط؛ عدّل الأسماء والأسعار حسب خدمات متجرك.
PRODUCTS = [
    ("تصميم صورة", "تصميم صورة أو شعار حسب طلبك", 8.00),
    ("كتابة وصف", "كتابة وصف أو منشور قصير", 3.00),
    ("خدمة رقمية عامة", "خدمة رقمية مشروعة تُسلّم يدوياً", 5.00),
]


def connect_db():
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with connect_db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                product TEXT NOT NULL,
                price REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
        """)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/health"):
            body = b"Elite Numbers bot is running"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def do_HEAD(self):
        if self.path in ("/", "/health"):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send_error(404)

    def log_message(self, fmt, *args):
        log.info("Health check: " + fmt, *args)


def start_health_server():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("Health server listening on port %s", PORT)


def home_keyboard(is_admin=False):
    rows = [
        [InlineKeyboardButton("🛍️ عرض الخدمات", callback_data="products")],
        [InlineKeyboardButton("📦 طلباتي", callback_data="myorders")],
        [InlineKeyboardButton("☎️ الدعم الفني", callback_data="support")],
    ]
    if is_admin:
        rows.append([InlineKeyboardButton("⚙️ لوحة الإدارة", callback_data="admin:home")])
    return InlineKeyboardMarkup(rows)


def admin_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 إدارة الطلبات", callback_data="admin:orders")],
        [InlineKeyboardButton("🛍️ عرض الخدمات", callback_data="admin:services")],
        [InlineKeyboardButton("📊 الإحصائيات", callback_data="admin:stats")],
        [InlineKeyboardButton("🏠 القائمة الرئيسية", callback_data="home")],
    ])


def is_admin(user_id):
    return bool(ADMIN_ID) and user_id == ADMIN_ID


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بك في متجر أرقام النخبة ✨\n"
        "متجر للخدمات الرقمية المشروعة.\n"
        "تُراجع الطلبات يدوياً من الإدارة قبل التأكيد والتسليم.",
        reply_markup=home_keyboard(is_admin(update.effective_user.id)),
    )


async def show_products(query):
    buttons = []
    descriptions = []
    for index, (name, description, price) in enumerate(PRODUCTS):
        buttons.append([
            InlineKeyboardButton(
                f"{name} — ${price:.2f}", callback_data=f"buy:{index}"
            )
        ])
        descriptions.append(f"• {name}: {description}")
    buttons.append([InlineKeyboardButton("⬅️ الرئيسية", callback_data="home")])
    await query.edit_message_text(
        "اختر الخدمة المطلوبة:\n\n" + "\n".join(descriptions),
        reply_markup=InlineKeyboardMarkup(buttons),
    )


async def show_admin_section(query, context, section):
    if section == "home":
        await query.edit_message_text(
            "⚙️ لوحة إدارة أرقام النخبة\nاختر القسم المطلوب:",
            reply_markup=admin_keyboard(),
        )
        return

    if section == "services":
        service_text = "\n\n".join(
            f"• {name} — ${price:.2f}\n{description}"
            for name, description, price in PRODUCTS
        )
        await query.edit_message_text(
            "🛍️ الخدمات الحالية:\n\n" + service_text,
            reply_markup=admin_keyboard(),
        )
        return

    if section == "orders":
        with connect_db() as con:
            rows = con.execute(
                """SELECT id, user_id, product, price, status
                   FROM orders ORDER BY id DESC LIMIT 15"""
            ).fetchall()

        if not rows:
            await query.edit_message_text(
                "لا توجد طلبات حتى الآن.", reply_markup=admin_keyboard()
            )
            return

        lines = []
        buttons = []
        for row in rows:
            lines.append(
                f"#{row['id']} | {row['product']} | ${row['price']:.2f}\n"
                f"الحالة: {row['status']} | المستخدم: {row['user_id']}"
            )
            if row["status"] == "pending":
                buttons.append([
                    InlineKeyboardButton(
                        f"✅ قبول #{row['id']}",
                        callback_data=f"approve:{row['id']}",
                    ),
                    InlineKeyboardButton(
                        f"❌ رفض #{row['id']}",
                        callback_data=f"reject:{row['id']}",
                    ),
                ])
        buttons.append([InlineKeyboardButton("↻ تحديث الطلبات", callback_data="admin:orders")])
        buttons.append([InlineKeyboardButton("⬅️ لوحة الإدارة", callback_data="admin:home")])
        await query.edit_message_text(
            "📦 آخر الطلبات:\n\n" + "\n\n".join(lines),
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if section == "stats":
        with connect_db() as con:
            total = con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            pending = con.execute(
                "SELECT COUNT(*) FROM orders WHERE status='pending'"
            ).fetchone()[0]
            approved = con.execute(
                "SELECT COUNT(*) FROM orders WHERE status='approved'"
            ).fetchone()[0]
            rejected = con.execute(
                "SELECT COUNT(*) FROM orders WHERE status='rejected'"
            ).fetchone()[0]
        await query.edit_message_text(
            "📊 إحصائيات المتجر\n\n"
            f"إجمالي الطلبات: {total}\n"
            f"قيد المراجعة: {pending}\n"
            f"المقبولة: {approved}\n"
            f"المرفوضة: {rejected}",
            reply_markup=admin_keyboard(),
        )
        return

    await query.edit_message_text(
        "القسم غير معروف.", reply_markup=admin_keyboard()
    )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    user = query.from_user

    if data.startswith("admin:"):
        if not is_admin(user.id):
            await query.edit_message_text("هذا القسم مخصص للإدارة.")
            return
        await show_admin_section(query, context, data.split(":", 1)[1])
        return

    if data == "home":
        await query.edit_message_text(
            "القائمة الرئيسية:",
            reply_markup=home_keyboard(is_admin(user.id)),
        )
        return

    if data == "products":
        await show_products(query)
        return

    if data.startswith("buy:"):
        try:
            index = int(data.split(":", 1)[1])
            name, description, price = PRODUCTS[index]
        except (ValueError, IndexError):
            await query.edit_message_text("الخدمة غير متاحة حالياً.")
            return

        with connect_db() as con:
            cur = con.execute(
                """INSERT INTO orders
                   (user_id, username, product, price, status, created_at)
                   VALUES (?, ?, ?, ?, 'pending', ?)""",
                (
                    user.id,
                    user.username or "",
                    name,
                    price,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            order_id = cur.lastrowid

        await query.edit_message_text(
            f"تم تسجيل طلبك رقم #{order_id} وهو قيد مراجعة الإدارة.\n"
            f"الخدمة: {name}\nالسعر: ${price:.2f}\n\n"
            "لا ترسل كلمات مرور أو رموز تحقق أو بيانات دخول."
        )

        if ADMIN_ID:
            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ موافقة", callback_data=f"approve:{order_id}"),
                InlineKeyboardButton("❌ رفض", callback_data=f"reject:{order_id}"),
            ]])
            await context.bot.send_message(
                ADMIN_ID,
                f"طلب جديد #{order_id}\n"
                f"المستخدم: {user.full_name} (@{user.username or 'بدون'})\n"
                f"معرّف المستخدم: {user.id}\n"
                f"الخدمة: {name}\nالسعر: ${price:.2f}",
                reply_markup=keyboard,
            )
        return

    if data == "myorders":
        with connect_db() as con:
            rows = con.execute(
                """SELECT id, product, price, status FROM orders
                   WHERE user_id=? ORDER BY id DESC LIMIT 10""",
                (user.id,),
            ).fetchall()
        if not rows:
            message = "ليس لديك طلبات حتى الآن."
        else:
            message = "آخر طلباتك:\n" + "\n".join(
                f"#{r['id']} — {r['product']} — ${r['price']:.2f} — {r['status']}"
                for r in rows
            )
        await query.edit_message_text(
            message, reply_markup=home_keyboard(is_admin(user.id))
        )
        return

    if data == "support":
        contact = (
            f"@{SUPPORT_USERNAME}"
            if SUPPORT_USERNAME
            else "يرجى مراسلة إدارة المتجر."
        )
        await query.edit_message_text(
            f"الدعم الفني: {contact}",
            reply_markup=home_keyboard(is_admin(user.id)),
        )
        return

    if data.startswith(("approve:", "reject:")):
        if not is_admin(user.id):
            await query.edit_message_text("هذا الخيار مخصص للإدارة.")
            return

        action, raw_id = data.split(":", 1)
        try:
            order_id = int(raw_id)
        except ValueError:
            await query.edit_message_text("رقم الطلب غير صحيح.")
            return

        status = "approved" if action == "approve" else "rejected"
        with connect_db() as con:
            row = con.execute(
                "SELECT user_id FROM orders WHERE id=?", (order_id,)
            ).fetchone()
            if row:
                con.execute(
                    "UPDATE orders SET status=? WHERE id=?",
                    (status, order_id),
                )

        if not row:
            await query.edit_message_text("لم يتم العثور على الطلب.")
            return

        customer_message = (
            "وافقت الإدارة على طلبك. ستتواصل معك للتنسيق بشأن التسليم."
            if status == "approved"
            else "تم رفض الطلب. يمكنك التواصل مع الدعم للاستفسار."
        )
        await context.bot.send_message(
            row["user_id"],
            f"تحديث الطلب #{order_id}: {customer_message}",
        )
        await query.edit_message_text(
            f"تم تحديث الطلب #{order_id}: {status}"
        )


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("هذا الأمر مخصص للإدارة.")
        return
    await update.message.reply_text(
        "⚙️ لوحة إدارة أرقام النخبة\nاختر القسم المطلوب:",
        reply_markup=admin_keyboard(),
    )


def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN  8933239791:AAE8Y58-yTJH-lpeb9u3NZYJTglNknUdwQ8 Environment Variables على Render."
        )
    if not ADMIN_ID:
        raise RuntimeError(
            "ADMIN_ID 8800455228 .    Environment Variables."
        )

    init_db()
    start_health_server()

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CallbackQueryHandler(callback_handler))

    log.info("أرقام النخبة: بدء تشغيل البوت")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
