import os, sqlite3, logging, asyncio, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone
from telegram import Update, InlineKeyboardButton as B, InlineKeyboardMarkup as K, LabeledPrice
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, PreCheckoutQueryHandler, ContextTypes, filters

logging.basicConfig(level=logging.INFO)
log=logging.getLogger('elite')
TOKEN=os.getenv('BOT_TOKEN','').strip()
try: OWNER=int(os.getenv('ADMIN_ID','0'))
except ValueError: OWNER=0
DB=os.getenv('DB_PATH','orders.db')
SUPPORT=os.getenv('SUPPORT_USERNAME','').strip().lstrip('@')

# All financial transfers except Telegram Stars are recorded for manual verification.
PAYMENTS=['نجوم تيليجرام','آسيا حوالة العراقية','كريمي اليمن','ماستر كارد','بنك الشمول','دفع سوريا','دفع مصر','تحويل بنكي عربي آخر']

def conn():
 c=sqlite3.connect(DB,timeout=30); c.row_factory=sqlite3.Row; return c
def now(): return datetime.now(timezone.utc).isoformat()
def init():
 with conn() as c:
  c.executescript('''
  CREATE TABLE IF NOT EXISTS users(uid INTEGER PRIMARY KEY, username TEXT, balance REAL DEFAULT 0, points INTEGER DEFAULT 0, banned INTEGER DEFAULT 0, frozen INTEGER DEFAULT 0, joined TEXT, currency TEXT DEFAULT 'USD');
  CREATE TABLE IF NOT EXISTS services(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT,description TEXT,price REAL,active INTEGER DEFAULT 1);
  CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT,uid INTEGER,service TEXT,price REAL,status TEXT DEFAULT 'pending',created TEXT);
  CREATE TABLE IF NOT EXISTS topups(id INTEGER PRIMARY KEY AUTOINCREMENT,uid INTEGER,amount REAL,method TEXT,status TEXT DEFAULT 'pending',proof TEXT,created TEXT);
  CREATE TABLE IF NOT EXISTS admins(uid INTEGER PRIMARY KEY);
  CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
  CREATE TABLE IF NOT EXISTS referrals(invited INTEGER PRIMARY KEY,referrer INTEGER,created TEXT);
  CREATE TABLE IF NOT EXISTS fraud(id INTEGER PRIMARY KEY AUTOINCREMENT,uid INTEGER,reason TEXT,status TEXT DEFAULT 'pending',created TEXT);
  CREATE TABLE IF NOT EXISTS suppliers(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT,contact TEXT,notes TEXT);
  CREATE TABLE IF NOT EXISTS promo_codes(code TEXT PRIMARY KEY,amount REAL,uses INTEGER DEFAULT 1,active INTEGER DEFAULT 1);
  CREATE TABLE IF NOT EXISTS promo_uses(code TEXT,uid INTEGER,PRIMARY KEY(code,uid));
  CREATE TABLE IF NOT EXISTS proofs(id INTEGER PRIMARY KEY AUTOINCREMENT,url TEXT);
  CREATE TABLE IF NOT EXISTS banned_words(uid INTEGER PRIMARY KEY,reason TEXT);
  ''')
  c.execute('INSERT OR IGNORE INTO admins(uid) VALUES(?)',(OWNER,))
  defaults={'welcome':'أهلاً بك في متجر أرقام النخبة ✨','channel':'','maintenance':'0','ref_points':'10','currency':'USD','completed_count':'0','emoji':'⭐','profit':'0','proof_channel':'','prices_note':'الأسعار بالدولار الأمريكي'}
  for k,v in defaults.items(): c.execute('INSERT OR IGNORE INTO settings VALUES(?,?)',(k,v))
  if c.execute('SELECT COUNT(*) FROM services').fetchone()[0]==0:
   c.executemany('INSERT INTO services(name,description,price) VALUES(?,?,?)',[('تصميم صورة','تصميم صورة أو شعار حسب الطلب',8),('كتابة وصف','كتابة وصف قصير',3),('خدمة رقمية مشروعة','تسليم يدوي بعد الاتفاق',5)])
def setting(k):
 with conn() as c:
  r=c.execute('SELECT value FROM settings WHERE key=?',(k,)).fetchone(); return r['value'] if r else ''
def setv(k,v):
 with conn() as c: c.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(k,str(v)))
def isadmin(uid):
 if uid==OWNER:return True
 with conn() as c:return c.execute('SELECT 1 FROM admins WHERE uid=?',(uid,)).fetchone() is not None
def ensure(u):
 with conn() as c:c.execute('INSERT OR IGNORE INTO users(uid,username,joined) VALUES(?,?,?)',(u.id,u.username or '',now()))
def ik(rows):
    return K([
        [B(t, callback_data=d) for t, d in rows[i:i+2]]
        for i in range(0, len(rows), 2)
    ])
def admin_kb():
 return ik([('🛍 الخدمات','a_services'),('💰 أرصدة الزبائن','a_balance'),('💳 طرق الشحن والطلبات','a_topups'),('📊 الإحصائيات والأرباح','a_stats'),('📣 إذاعة','a_broadcast'),('🤝 المزوّدون والتجار','a_suppliers'),('👮 الأدمن والصلاحيات','a_admins'),('🎨 الأزرار والإيموجي','a_emoji'),('🧾 إثباتات الشراء','a_proofs'),('🚫 الحظر','a_bans'),('👋 الترحيب والإشعارات','a_welcome'),('🎟 أكواد الشحن','a_codes'),('⚙️ التسعير والإعدادات','a_settings'),('🛡 مكافحة الاحتيال','a_fraud'),('🔧 وضع الصيانة','a_maintenance'),('🏠 الرئيسية','home')])
def user_kb(uid):
 rows=[('🛒 شراء الخدمات','services'),('⭐ تجميع النقاط / الإحالات','points'),('📦 طلباتي','orders'),('💳 شحن الرصيد','topup'),('💱 تغيير العملة','currency'),('👤 حسابي','account'),('☎️ الدعم','support')]
 if isadmin(uid):rows.insert(0,('⚙️ لوحة الإدارة','admin'))
 return ik(rows)
async def start(u:Update,ctx:ContextTypes.DEFAULT_TYPE):
 x=u.effective_user; ensure(x)
 if setting('maintenance')=='1' and not isadmin(x.id): return await u.effective_message.reply_text('🛠 البوت في وضع الصيانة حالياً. حاول لاحقاً.')
 with conn() as c: r=c.execute('SELECT banned FROM users WHERE uid=?',(x.id,)).fetchone()
 if r and r['banned']:return await u.effective_message.reply_text('حسابك موقوف. تواصل مع الدعم.')
 if ctx.args and ctx.args[0].startswith('ref_'):
  try:
   ref=int(ctx.args[0][4:])
   if ref!=x.id:
    with conn() as c:
     c.execute('INSERT OR IGNORE INTO referrals VALUES(?,?,?)',(x.id,ref,now()))
     if c.execute('SELECT changes()').fetchone()[0]:
      recent=c.execute("SELECT COUNT(*) FROM referrals WHERE referrer=? AND created >= datetime('now','-10 minutes')",(ref,)).fetchone()[0]
      if recent >= 4:
       # Multiple referrals in a short window are a review signal, not proof of abuse.
       c.execute('UPDATE users SET frozen=1 WHERE uid=?',(ref,))
       c.execute('INSERT INTO fraud(uid,reason,created) VALUES(?,?,?)',(ref,f'نشاط إحالات مرتفع خلال فترة قصيرة؛ آخر مستخدم: {x.id}',now()))
       if OWNER: await ctx.bot.send_message(OWNER,f'🛡 إحالات تحتاج مراجعة\nصاحب الدعوة: {ref}\nآخر مستخدم: {x.id}\nتم تجميد النقاط مؤقتاً.')
      else:
       pts=max(0,int(setting('ref_points') or 10))
       c.execute('UPDATE users SET points=points+? WHERE uid=? AND frozen=0',(pts,ref))
  except Exception: pass
 ch=setting('channel').strip()
 if ch:
  try:
   m=await ctx.bot.get_chat_member(ch,x.id)
   if m.status not in ('member','administrator','creator'):
    return await u.effective_message.reply_text(f'اشترك أولاً في {ch} ثم أرسل /start')
  except Exception:return await u.effective_message.reply_text('تعذر التحقق من الاشتراك. تواصل مع الإدارة.')
 await u.effective_message.reply_text(setting('welcome') or 'أهلاً بك!',reply_markup=user_kb(x.id))
async def admin_cmd(u,ctx):
 if not isadmin(u.effective_user.id):return await u.effective_message.reply_text('هذا الأمر للإدارة فقط.')
 await u.effective_message.reply_text('⚙️ لوحة إدارة أرقام النخبة',reply_markup=admin_kb())
async def text_input(u,ctx):
 action=ctx.user_data.get('action'); uid=u.effective_user.id; text=u.effective_message.text or ''
 if not action:return
 if not isadmin(uid):ctx.user_data.clear();return
 try:
  if action=='service':
   p=[z.strip() for z in text.split('|')]; assert len(p)==3 and float(p[2])>=0
   with conn() as c:c.execute('INSERT INTO services(name,description,price) VALUES(?,?,?)',(p[0],p[1],float(p[2])))
   msg='تمت إضافة الخدمة.'
  elif action=='balance':
   p=text.split(); target=int(p[0]); amount=float(p[1]); assert len(p)==2
   with conn() as c:c.execute('UPDATE users SET balance=balance+? WHERE uid=?',(amount,target))
   msg='تم تعديل الرصيد.'
  elif action=='broadcast':
   with conn() as c: ids=[r[0] for r in c.execute('SELECT uid FROM users WHERE banned=0')]
   ok=0
   for x in ids:
    try:await ctx.bot.send_message(x,text);ok+=1
    except Exception:pass
   msg=f'اكتملت الإذاعة: وصلت إلى {ok} من {len(ids)} مستخدم.'
  elif action=='supplier':
   p=[z.strip() for z in text.split('|')];assert len(p)>=2
   with conn() as c:c.execute('INSERT INTO suppliers(name,contact,notes) VALUES(?,?,?)',(p[0],p[1],p[2] if len(p)>2 else ''))
   msg='تمت إضافة المزوّد.'
  elif action=='admin_add':
   target=int(text)
   with conn() as c:c.execute('INSERT OR IGNORE INTO admins(uid) VALUES(?)',(target,))
   msg='تمت إضافة الأدمن.'
  elif action=='ban':
   p=text.split(maxsplit=1);target=int(p[0]);reason=p[1] if len(p)>1 else 'مخالفة'
   with conn() as c:c.execute('UPDATE users SET banned=1 WHERE uid=?',(target,));c.execute('INSERT OR REPLACE INTO banned_words VALUES(?,?)',(target,reason))
   msg='تم حظر المستخدم.'
  elif action=='welcome':setv('welcome',text);msg='تم تحديث الترحيب.'
  elif action=='channel':setv('channel',text);msg='تم تحديث قناة الاشتراك. تأكد أن البوت مشرف فيها.'
  elif action=='proof':setv('proof_channel',text);msg='تم حفظ قناة الإثباتات.'
  elif action=='emoji':setv('emoji',text);msg='تم تغيير الإيموجي.'
  elif action=='maintenance':setv('maintenance','1' if text.lower() in ('1','on','تشغيل','نعم') else '0');msg='تم تحديث وضع الصيانة.'
  elif action=='code':
   p=[z.strip() for z in text.split('|')];assert len(p)==3
   with conn() as c:c.execute('INSERT OR REPLACE INTO promo_codes(code,amount,uses) VALUES(?,?,?)',(p[0],float(p[1]),int(p[2])))
   msg='تم إنشاء كود الشحن.'
  elif action=='fraud':
   p=text.split(maxsplit=1);target=int(p[0]);decision=p[1].strip().lower() if len(p)>1 else 'approve'
   with conn() as c:
    if decision in ('approve','موافقة'):c.execute('UPDATE users SET frozen=0 WHERE uid=?',(target,));c.execute("UPDATE fraud SET status='reviewed' WHERE uid=? AND status='pending'",(target,));msg='تم رفع التجميد بعد المراجعة.'
    else:c.execute('UPDATE fraud SET status="rejected" WHERE uid=? AND status="pending"',(target,));msg='تم تسجيل قرار المراجعة. لم تُضف نقاط.'
  elif action=='price_note':setv('prices_note',text);msg='تم حفظ ملاحظة التسعير.'
  else:msg='إجراء غير معروف.'
 except Exception:msg='تعذر تنفيذ الطلب. تحقق من الصيغة وأعد المحاولة.'
 ctx.user_data.pop('action',None);await u.effective_message.reply_text(msg,reply_markup=admin_kb())
async def cb(u,ctx):
 q=u.callback_query;await q.answer();d=q.data;uid=q.from_user.id;ensure(q.from_user)
 if d.startswith('a_') and not isadmin(uid):return await q.message.reply_text('للإدارة فقط.')
 if d=='home':return await q.message.reply_text('القائمة الرئيسية',reply_markup=user_kb(uid))
 if d=='admin':return await q.message.reply_text('لوحة الإدارة',reply_markup=admin_kb())
 if d=='services':
  with conn() as c:rs=c.execute('SELECT * FROM services WHERE active=1').fetchall()
  if not rs:return await q.message.reply_text('لا توجد خدمات متاحة.')
  for s in rs:await q.message.reply_text(f"{s['name']}\n{s['description']}\nالسعر: ${s['price']:.2f}",reply_markup=ik([('اطلب الخدمة',f"buy_{s['id']}")]))
 if d.startswith('buy_'):
  sid=int(d[4:])
  with conn() as c:
   s=c.execute('SELECT * FROM services WHERE id=? AND active=1',(sid,)).fetchone()
   if not s:return await q.message.reply_text('الخدمة غير متاحة.')
   c.execute('INSERT INTO orders(uid,service,price,created) VALUES(?,?,?,?)',(uid,s['name'],s['price'],now()));oid=c.execute('SELECT last_insert_rowid()').fetchone()[0]
  await q.message.reply_text(f'تم تسجيل طلب #{oid}. سيتم مراجعته من الإدارة.')
  if OWNER:await ctx.bot.send_message(OWNER,f'طلب جديد #{oid}\nالمستخدم {uid}\n{s["name"]} — ${s["price"]:.2f}')
 if d=='orders':
  with conn() as c:rs=c.execute('SELECT * FROM orders WHERE uid=? ORDER BY id DESC LIMIT 10',(uid,)).fetchall()
  await q.message.reply_text('\n'.join(f"#{r['id']} {r['service']} ${r['price']:.2f} — {r['status']}" for r in rs) or 'لا توجد طلبات.')
 if d=='account':
  with conn() as c:r=c.execute('SELECT * FROM users WHERE uid=?',(uid,)).fetchone()
  await q.message.reply_text(f"حسابك: {uid}\nالرصيد: ${r['balance']:.2f}\nالنقاط: {r['points']}\nالعملة: {r['currency']}")
 if d=='points':
  with conn() as c:r=c.execute('SELECT points,frozen FROM users WHERE uid=?',(uid,)).fetchone()
  await q.message.reply_text(f"نقاطك: {r['points']}\nحالة النقاط: {'مجمّدة مؤقتاً للمراجعة' if r['frozen'] else 'متاحة'}\nرابط الدعوة: https://t.me/{(await ctx.bot.get_me()).username}?start=ref_{uid}")
 if d=='currency':
  with conn() as c:c.execute("UPDATE users SET currency=CASE WHEN currency='USD' THEN 'YER' ELSE 'USD' END WHERE uid=?",(uid,))
  await q.message.reply_text('تم تبديل العملة المعروضة. لا يتم تحويل قيمة الرصيد الفعلية تلقائياً.')
 if d=='support':await q.message.reply_text('@'+SUPPORT if SUPPORT else 'راسل إدارة المتجر.')
 if d=='topup':return await q.message.reply_text('اختر طريقة الشحن:',reply_markup=ik([(p,f'pay_{i}') for i,p in enumerate(PAYMENTS)]))
 if d.startswith('pay_'):
  method=PAYMENTS[int(d[4:])];ctx.user_data['topup_method']=method
  return await q.message.reply_text(f'طريقة الشحن: {method}\nأرسل المبلغ بالدولار. بعد ذلك سترسل الإدارة تعليمات الدفع وتراجع الإيصال يدوياً.')
 if d.startswith('a_'):
  panels={
   'a_services':('إدارة الخدمات', [('➕ إضافة خدمة','service')]),
   'a_balance':('أرسل: user_id amount لزيادة/إنقاص الرصيد', [('تعديل الرصيد','balance')]),
   'a_topups':('طرق الشحن: '+', '.join(PAYMENTS),[]),
   'a_broadcast':('أرسل نص الإذاعة الآن.', [('بدء إذاعة','broadcast')]),
   'a_suppliers':('أرسل: الاسم | وسيلة التواصل | ملاحظات', [('إضافة مزوّد','supplier')]),
   'a_admins':('أرسل Telegram user ID للأدمن الجديد.', [('إضافة أدمن','admin_add')]),
   'a_emoji':('أرسل الإيموجي الجديد.', [('تغيير الإيموجي','emoji')]),
   'a_proofs':('أرسل معرف قناة الإثباتات مثل @channel.', [('تعيين القناة','proof')]),
   'a_bans':('أرسل: user_id سبب الحظر.', [('حظر مستخدم','ban')]),
   'a_welcome':('أرسل رسالة الترحيب الجديدة.', [('تعديل الترحيب','welcome')]),
   'a_codes':('أرسل: CODE | amount | number_of_uses', [('إنشاء كود','code')]),
   'a_settings':('أرسل ملاحظة التسعير أو الإعداد.', [('ملاحظة التسعير','price_note'),('قناة الاشتراك الإجباري','channel')]),
   'a_fraud':('مراجعة الاشتباه: أرسل user_id approve لرفع التجميد أو user_id reject لتسجيل الرفض.', [('مراجعة حالة','fraud')]),
   'a_maintenance':('أرسل تشغيل أو إيقاف.', [('تغيير الصيانة','maintenance')]),
  }
  if d=='a_stats':
   with conn() as c:
    users=c.execute('SELECT COUNT(*) FROM users').fetchone()[0];orders=c.execute('SELECT COUNT(*) FROM orders').fetchone()[0];done=c.execute("SELECT COUNT(*) FROM orders WHERE status='completed'").fetchone()[0];sales=c.execute("SELECT COALESCE(SUM(price),0) FROM orders WHERE status='completed'").fetchone()[0];fraud=c.execute("SELECT COUNT(*) FROM fraud WHERE status='pending'").fetchone()[0]
   return await q.message.reply_text(f'المستخدمون: {users}\nالطلبات: {orders}\nالمكتملة: {done}\nقيمة الطلبات المكتملة: ${sales:.2f}\nحالات احتيال للمراجعة: {fraud}')
  title,acts=panels[d];buttons=[]
  for label,act in acts:buttons.append((label,'noop_'+act))
  if buttons:await q.message.reply_text(title,reply_markup=ik(buttons))
  else:await q.message.reply_text(title)
 if d.startswith('noop_'):
  ctx.user_data['action']=d[5:];await q.message.reply_text('أرسل البيانات المطلوبة في رسالة واحدة.')
async def incoming_text(u,ctx):
 if ctx.user_data.get('topup_method'):
  try:amount=float(u.effective_message.text);assert amount>0
  except Exception:return await u.effective_message.reply_text('أرسل مبلغاً صحيحاً.')
  method=ctx.user_data.pop('topup_method')
  with conn() as c:c.execute('INSERT INTO topups(uid,amount,method,created) VALUES(?,?,?,?)',(u.effective_user.id,amount,method,now()));tid=c.execute('SELECT last_insert_rowid()').fetchone()[0]
  await u.effective_message.reply_text(f'سجلنا طلب شحن #{tid}. لا ترسل بيانات البطاقة أو كلمات المرور. انتظر تعليمات الإدارة.')
  if OWNER:await ctx.bot.send_message(OWNER,f'طلب شحن #{tid}\nالمستخدم: {u.effective_user.id}\nالمبلغ: ${amount:.2f}\nالطريقة: {method}\nتحقق من الدفع قبل إضافة الرصيد.')
  return
 await text_input(u,ctx)
async def order_admin(u,ctx):
 if not isadmin(u.effective_user.id):return
 # /complete ORDER_ID or /reject ORDER_ID
 try:oid=int(ctx.args[0])
 except Exception:return await u.effective_message.reply_text('استخدم /complete رقم_الطلب أو /reject رقم_الطلب')
 status='completed' if u.message.text.startswith('/complete') else 'rejected'
 with conn() as c:
  r=c.execute('SELECT uid FROM orders WHERE id=?',(oid,)).fetchone()
  if r:c.execute('UPDATE orders SET status=? WHERE id=?',(status,oid))
  if status=='completed':c.execute("UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='completed_count'")
 if r:
  await ctx.bot.send_message(r['uid'],f'تم تحديث طلبك #{oid}: {status}')
  await u.effective_message.reply_text('تم تحديث الطلب.')
 else:await u.effective_message.reply_text('الطلب غير موجود.')
async def precheckout(u,ctx):await u.pre_checkout_query.answer(ok=True)
class HealthHandler(BaseHTTPRequestHandler):
 def do_GET(self):
  body=b'Elite Numbers bot is running'
  self.send_response(200);self.send_header('Content-Type','text/plain');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def log_message(self,*args): pass

async def main():
 if not TOKEN or not OWNER:raise RuntimeError('اضبط BOT_TOKEN و ADMIN_ID (رقم تيليجرام فقط) في Render Environment Variables.')
 init();port=int(os.getenv('PORT','10000'));threading.Thread(target=lambda:ThreadingHTTPServer(('0.0.0.0',port),HealthHandler).serve_forever(),daemon=True).start();app=Application.builder().token(TOKEN).build()
 app.add_handler(CommandHandler('start',start));app.add_handler(CommandHandler('admin',admin_cmd));app.add_handler(CommandHandler('complete',order_admin));app.add_handler(CommandHandler('reject',order_admin));app.add_handler(CallbackQueryHandler(cb));app.add_handler(PreCheckoutQueryHandler(precheckout));app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,incoming_text))
 log.info('Elite Numbers started');await app.initialize();await app.start();await app.updater.start_polling();await asyncio.Event().wait()
if __name__=='__main__':asyncio.run(main())
