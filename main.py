import asyncio
asyncio.set_event_loop(asyncio.new_event_loop())
import os
import sqlite3
import logging
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, ContextTypes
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

# أمثلة لخدمات رقمية مشروعة. غيّر الاسم والوصف والسعر حسب خدماتك.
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

    def log_message(self, format, *args):
        log.info("Health check: " + format, *args)


def start_health_server():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    log.info("Health server listening on port %s", PORT)


def home_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🛍️ عرض الخدمات", callback_data="products")],
        [InlineKeyboardButton("📦 طلباتي", callback_data="myorders")],
        [InlineKeyboardButton("☎️ الدعم الفني", callback_data="support")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بك في متجر أرقام النخبة ✨\n"
        "متجر للخدمات الرقمية المشروعة.\n"
        "تُراجع الطلبات يدوياً من الإدارة قبل التأكيد والتسليم.",
        reply_markup=home_keyboard(),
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


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    user = query.from_user

    if data == "home":
        await query.edit_message_text("القائمة الرئيسية:", reply_markup=home_keyboard())

    elif data == "products":
        await show_products(query)

    elif data.startswith("buy:"):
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

    elif data == "myorders":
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
        await query.edit_message_text(message, reply_markup=home_keyboard())

    elif data == "support":
        contact = f"@{SUPPORT_USERNAME}" if SUPPORT_USERNAME else "يرجى مراسلة إدارة المتجر."
        await query.edit_message_text(
            f"الدعم الفني: {contact}", reply_markup=home_keyboard()
        )

    elif data.startswith(("approve:", "reject:")):
        if not ADMIN_ID or user.id != ADMIN_ID:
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
                    "UPDATE orders SET status=? WHERE id=?", (status, order_id)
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
            row["user_id"], f"تحديث الطلب #{order_id}: {customer_message}"
        )
        await query.edit_message_text(f"تم تحديث الطلب #{order_id}: {status}")


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not ADMIN_ID or update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("هذا الأمر مخصص للإدارة.")
        return

    with connect_db() as con:
        rows = con.execute(
            """SELECT id, user_id, product, price, status
               FROM orders ORDER BY id DESC LIMIT 20"""
        ).fetchall()

    if not rows:
        await update.message.reply_text("لا توجد طلبات حتى الآن.")
        return

    report = "\n".join(
        f"#{r['id']} | {r['product']} | ${r['price']:.2f} | "
        f"{r['status']} | user {r['user_id']}"
        for r in rows
    )
    await update.message.reply_text("آخر الطلبات:\n" + report)


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN غير موجود. أضفه في Environment Variables على Render.")
    if not ADMIN_ID:
        raise RuntimeError("ADMIN_ID غير موجود. أضف رقم حساب المدير في Environment Variables.")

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
