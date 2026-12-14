"""طبقة التخزين — PostgreSQL (Aiven) أو SQLite احتياطياً."""
import os
import secrets
import sys
import threading
import time

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
USE_PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))

if USE_PG:
    try:
        import psycopg2
        import psycopg2.pool
        from psycopg2.extras import RealDictCursor
    except ImportError:
        USE_PG = False

if not USE_PG:
    import sqlite3

DB_PATH = os.getenv("DB_PATH", "data.db")
DB_POOL_MIN = int(os.getenv("DB_POOL_MIN", "1"))
DB_POOL_MAX = int(os.getenv("DB_POOL_MAX", "20"))
LOCK = threading.RLock()
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DURATIONS = {"1d": 1, "3d": 3, "7d": 7, "14d": 14, "30d": 30,
             "90d": 90, "365d": 365, "LTD": 36500}
FREE_DAILY = int(os.getenv("FREE_DAILY", "1000"))
PRO_DAILY = int(os.getenv("PRO_DAILY", "200000"))

PROXY_PACKS = {
    "pack_50":  {"name": "50 بروكسي",  "count": 50,  "price": 5.0,  "days": 30},
    "pack_100": {"name": "100 بروكسي", "count": 100, "price": 9.0,  "days": 30},
    "pack_250": {"name": "250 بروكسي", "count": 250, "price": 18.0, "days": 30},
    "pack_500": {"name": "500 بروكسي", "count": 500, "price": 30.0, "days": 30},
}

SUBSCRIPTION_PLANS = {
    "1d":   {"name": "يومي",    "price": 2.0,   "days": 1},
    "3d":   {"name": "3 أيام",  "price": 5.0,   "days": 3},
    "7d":   {"name": "أسبوع",   "price": 10.0,  "days": 7},
    "14d":  {"name": "14 يوم",  "price": 18.0,  "days": 14},
    "30d":  {"name": "شهر",     "price": 30.0,  "days": 30},
    "90d":  {"name": "3 أشهر",  "price": 75.0,  "days": 90},
    "365d": {"name": "سنة",     "price": 250.0, "days": 365},
}

SCHEMA_PG = """
CREATE TABLE IF NOT EXISTS users(
  tg_id BIGINT PRIMARY KEY,
  username TEXT, first_name TEXT, lang TEXT, premium INTEGER DEFAULT 0,
  plan TEXT DEFAULT 'free', key TEXT, max_devices INTEGER DEFAULT 1,
  quota_day TEXT, quota_used INTEGER DEFAULT 0,
  created_at DOUBLE PRECISION, last_seen DOUBLE PRECISION
);
CREATE TABLE IF NOT EXISTS keys(
  code TEXT PRIMARY KEY, days INTEGER, label TEXT, plan TEXT DEFAULT 'pro',
  max_devices INTEGER DEFAULT 1, slots INTEGER DEFAULT 1,
  created_by BIGINT, created_at DOUBLE PRECISION,
  expires_at DOUBLE PRECISION, revoked INTEGER DEFAULT 0, note TEXT
);
CREATE TABLE IF NOT EXISTS devices(
  key TEXT, tg_id BIGINT, label TEXT, added_at DOUBLE PRECISION,
  PRIMARY KEY(key, tg_id)
);
CREATE TABLE IF NOT EXISTS proxies(
  id SERIAL PRIMARY KEY, tg_id BIGINT, raw TEXT, url TEXT,
  host TEXT, port INTEGER, latency INTEGER,
  oks INTEGER DEFAULT 0, fails INTEGER DEFAULT 0, streak INTEGER DEFAULT 0,
  disabled INTEGER DEFAULT 0, added_at DOUBLE PRECISION, checked_at DOUBLE PRECISION,
  UNIQUE(tg_id, url)
);
CREATE INDEX IF NOT EXISTS ix_proxies_user ON proxies(tg_id, disabled);
CREATE TABLE IF NOT EXISTS purchases(
  id SERIAL PRIMARY KEY, tg_id BIGINT NOT NULL,
  item_type TEXT NOT NULL, item_id TEXT,
  amount DOUBLE PRECISION DEFAULT 0, status TEXT DEFAULT 'pending',
  created_at DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS ix_purchases_user ON purchases(tg_id);
CREATE TABLE IF NOT EXISTS shops(
  id SERIAL PRIMARY KEY,
  url TEXT UNIQUE NOT NULL,
  domain TEXT NOT NULL,
  status TEXT DEFAULT 'pending',
  product_count INTEGER DEFAULT 0,
  has_direct_payment INTEGER DEFAULT 0,
  price_min DOUBLE PRECISION DEFAULT 0,
  price_max DOUBLE PRECISION DEFAULT 0,
  currency TEXT DEFAULT 'USD',
  sample_product TEXT,
  reason TEXT,
  added_by BIGINT,
  added_at DOUBLE PRECISION,
  checked_at DOUBLE PRECISION,
  last_used_at DOUBLE PRECISION,
  use_count INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_shops_status ON shops(status);
CREATE TABLE IF NOT EXISTS settings(
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE INDEX IF NOT EXISTS ix_users_key ON users(key);
CREATE INDEX IF NOT EXISTS ix_keys_expires ON keys(expires_at);
CREATE INDEX IF NOT EXISTS ix_devices_tg ON devices(tg_id);
"""

SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS users(
  tg_id INTEGER PRIMARY KEY,
  username TEXT, first_name TEXT, lang TEXT, premium INTEGER DEFAULT 0,
  plan TEXT DEFAULT 'free', key TEXT, max_devices INTEGER DEFAULT 1,
  quota_day TEXT, quota_used INTEGER DEFAULT 0,
  created_at REAL, last_seen REAL
);
CREATE TABLE IF NOT EXISTS keys(
  code TEXT PRIMARY KEY, days INTEGER, label TEXT, plan TEXT DEFAULT 'pro',
  max_devices INTEGER DEFAULT 1, slots INTEGER DEFAULT 1,
  created_by INTEGER, created_at REAL, expires_at REAL,
  revoked INTEGER DEFAULT 0, note TEXT
);
CREATE TABLE IF NOT EXISTS devices(
  key TEXT, tg_id INTEGER, label TEXT, added_at REAL,
  PRIMARY KEY(key, tg_id)
);
CREATE TABLE IF NOT EXISTS proxies(
  id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER, raw TEXT, url TEXT,
  host TEXT, port INTEGER, latency INTEGER,
  oks INTEGER DEFAULT 0, fails INTEGER DEFAULT 0, streak INTEGER DEFAULT 0,
  disabled INTEGER DEFAULT 0, added_at REAL, checked_at REAL,
  UNIQUE(tg_id, url)
);
CREATE INDEX IF NOT EXISTS ix_proxies_user ON proxies(tg_id, disabled);
CREATE TABLE IF NOT EXISTS purchases(
  id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER NOT NULL,
  item_type TEXT NOT NULL, item_id TEXT,
  amount REAL DEFAULT 0, status TEXT DEFAULT 'pending',
  created_at REAL
);
CREATE INDEX IF NOT EXISTS ix_purchases_user ON purchases(tg_id);
CREATE TABLE IF NOT EXISTS shops(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  url TEXT UNIQUE NOT NULL,
  domain TEXT NOT NULL,
  status TEXT DEFAULT 'pending',
  product_count INTEGER DEFAULT 0,
  has_direct_payment INTEGER DEFAULT 0,
  price_min REAL DEFAULT 0,
  price_max REAL DEFAULT 0,
  currency TEXT DEFAULT 'USD',
  sample_product TEXT,
  reason TEXT,
  added_by INTEGER,
  added_at REAL,
  checked_at REAL,
  last_used_at REAL,
  use_count INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_shops_status ON shops(status);
CREATE TABLE IF NOT EXISTS settings(
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE INDEX IF NOT EXISTS ix_users_key ON users(key);
CREATE INDEX IF NOT EXISTS ix_keys_expires ON keys(expires_at);
CREATE INDEX IF NOT EXISTS ix_devices_tg ON devices(tg_id);
"""

_pg_pool = None


def _build_dsn():
    dsn = DATABASE_URL
    if "sslmode" not in dsn:
        dsn += "&sslmode=require" if "?" in dsn else "?sslmode=require"
    return dsn


def _con():
    global _pg_pool
    if USE_PG:
        if _pg_pool is None:
            with LOCK:
                if _pg_pool is None:
                    _pg_pool = psycopg2.pool.ThreadedConnectionPool(
                        DB_POOL_MIN, DB_POOL_MAX, _build_dsn(),
                        cursor_factory=RealDictCursor)
        last = None
        for _ in range(5):
            try:
                return _pg_pool.getconn()
            except psycopg2.pool.PoolError as e:
                last = e
                time.sleep(0.05)
        raise last
    c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=30000")
    return c


def _release(c, broken=False):
    if USE_PG:
        try:
            _pg_pool.putconn(c, close=broken)
        except Exception:
            pass
    else:
        try:
            c.close()
        except Exception:
            pass


def _conv(sql):
    """? -> %s مع تهريب % وتجاهل ما داخل النصوص."""
    if not USE_PG or not sql:
        return sql
    s = sql.replace("%", "%%")
    out, quote = [], None
    for ch in s:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            continue
        out.append("%s" if ch == "?" else ch)
    return "".join(out)


def _ensure_column(table, column, decl):
    if USE_PG:
        q(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {decl}")
        return
    cols = q(f"PRAGMA table_info({table})")
    if any(c["name"] == column for c in cols):
        return
    q(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def init():
    with LOCK:
        c = _con()
        try:
            cur = c.cursor()
            schema = SCHEMA_PG if USE_PG else SCHEMA_SQLITE
            for stmt in schema.split(";"):
                s = stmt.strip()
                if not s:
                    continue
                try:
                    cur.execute(s)
                except Exception as e:
                    print(f"[db init] {s.splitlines()[0][:60]} -> {e}", file=sys.stderr)
            c.commit()
        finally:
            _release(c)
    try:
        _ensure_column("keys", "slots", "INTEGER DEFAULT 1")
    except Exception as e:
        print(f"[db init] slots column -> {e}", file=sys.stderr)


def ping():
    try:
        return bool(q1("SELECT 1 AS ok"))
    except Exception:
        return False


def q(sql, args=()):
    with LOCK:
        c = _con()
        broken = False
        try:
            cur = c.cursor()
            if args:
                cur.execute(_conv(sql), tuple(args))
            else:
                cur.execute(sql)
            c.commit()
            return [dict(r) for r in cur.fetchall()] if cur.description else []
        except Exception:
            try:
                c.rollback()
            except Exception:
                broken = True
            raise
        finally:
            _release(c, broken)


def q1(sql, args=()):
    r = q(sql, args)
    return r[0] if r else None


def today():
    return time.strftime("%Y-%m-%d")


def _norm_code(code):
    if not code:
        return ""
    s = str(code).strip().upper()
    s = s.replace(" ", "").replace("_", "-").replace("—", "-")
    s = "".join(ch for ch in s if ch.isalnum() or ch == "-")
    while "--" in s:
        s = s.replace("--", "-")
    return s.strip("-")


# ---------------- users ----------------
def sync_user(u):
    q("""INSERT INTO users(tg_id,username,first_name,lang,premium,created_at,last_seen)
         VALUES(?,?,?,?,?,?,?)
         ON CONFLICT(tg_id) DO UPDATE SET
           username=excluded.username, first_name=excluded.first_name,
           lang=excluded.lang, premium=excluded.premium, last_seen=excluded.last_seen""",
      (u.id, u.username, u.first_name, u.language_code, int(bool(u.is_premium)),
       time.time(), time.time()))
    return get_user(u.id)


def get_user(tg_id):
    return q1("SELECT * FROM users WHERE tg_id=?", (tg_id,))


def effective(user):
    if not user:
        return {"plan": "free", "max_devices": 1, "key": None, "expires_at": None}
    if not user.get("key"):
        return {"plan": "free", "max_devices": 1, "key": None, "expires_at": None}
    k = q1("SELECT * FROM keys WHERE code=?", (user["key"],))
    if not k or k["revoked"] or (k["expires_at"] or 0) < time.time():
        q("UPDATE users SET key=NULL, plan='free', max_devices=1 WHERE tg_id=?",
          (user["tg_id"],))
        return {"plan": "free", "max_devices": 1, "key": None, "expires_at": None}
    return {"plan": "pro", "max_devices": k["max_devices"],
            "key": k["code"], "expires_at": k["expires_at"]}


def daily_limit(plan):
    return PRO_DAILY if plan == "pro" else FREE_DAILY


def used_today(tg_id):
    r = q1("SELECT quota_day, quota_used FROM users WHERE tg_id=?", (tg_id,))
    if not r or r["quota_day"] != today():
        return 0
    return r["quota_used"] or 0


def remaining(user):
    eff = effective(user)
    lim = daily_limit(eff["plan"])
    return max(0, lim - used_today(user["tg_id"]))


def add_usage(tg_id, n):
    with LOCK:
        r = q1("SELECT quota_day FROM users WHERE tg_id=?", (tg_id,))
        if not r or r["quota_day"] != today():
            q("UPDATE users SET quota_day=?, quota_used=? WHERE tg_id=?",
              (today(), n, tg_id))
        else:
            q("UPDATE users SET quota_used=quota_used+? WHERE tg_id=?", (n, tg_id))


# ---------------- keys ----------------
def _rand(n=6):
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def new_keys(label, count, admin_id, devices=None, slots=None):
    days = DURATIONS.get(label)
    if days is None:
        return []
    devices = devices if devices is not None else 1
    slots = slots if slots is not None else 1
    out = []
    with LOCK:
        for _ in range(count):
            code = f"VeNoM-{_rand(19)}"
            while q1("SELECT 1 FROM keys WHERE code=?", (code,)):
                code = f"VeNoM-{_rand(19)}"
            q("""INSERT INTO keys(code,days,label,plan,max_devices,slots,created_by,created_at,expires_at)
                 VALUES(?,?,?,?,?,?,?,?,?)""",
              (code, days, label, "pro", devices, slots, admin_id, time.time(),
               time.time() + days * 86400))
            out.append(code)
    return out


def get_key(code):
    return q1("SELECT * FROM keys WHERE code=?", (code,))


def find_key(code):
    code = _norm_code(code)
    if not code:
        return None
    k = q1("SELECT * FROM keys WHERE code=?", (code,))
    if k:
        return k
    target = code.replace("-", "")
    return q1("SELECT * FROM keys WHERE REPLACE(UPPER(code),'-','')=?", (target,))


def revoke_key(code):
    k = find_key(code)
    if not k:
        return False
    q("UPDATE keys SET revoked=1 WHERE code=?", (k["code"],))
    q("UPDATE users SET key=NULL, plan='free', max_devices=1 WHERE key=?", (k["code"],))
    return True


def devices_of(code):
    k = find_key(code)
    if not k:
        return []
    return q("SELECT * FROM devices WHERE key=? ORDER BY added_at", (k["code"],))


def redeem(tg_id, code):
    k = find_key(code)
    if not k:
        return False, "❌ المفتاح غير موجود."
    if k["revoked"]:
        return False, "🚫 المفتاح ملغى."
    if (k["expires_at"] or 0) < time.time():
        return False, "⌛️ المفتاح منتهي."
    key_code = k["code"]
    max_devices = k.get("max_devices") or 1
    slots = k.get("slots") or 1
    devs = q("SELECT * FROM devices WHERE key=?", (key_code,))
    if tg_id in [d["tg_id"] for d in devs]:
        q("UPDATE users SET key=?, plan='pro', max_devices=? WHERE tg_id=?",
          (key_code, max_devices, tg_id))
        return True, f"✅ <b>المفتاح مفعّل بالفعل</b>\n🔑 <code>{key_code}</code>"
    if len(devs) >= slots:
        return False, f"🔒 المفتاح مستهلك ({len(devs)}/{slots} مستخدم)."
    with LOCK:
        q("""INSERT INTO devices(key,tg_id,label,added_at) VALUES(?,?,?,?)
             ON CONFLICT(key,tg_id) DO UPDATE SET
               label=excluded.label, added_at=excluded.added_at""",
          (key_code, tg_id, str(tg_id), time.time()))
        q("UPDATE users SET key=?, plan='pro', max_devices=? WHERE tg_id=?",
          (key_code, max_devices, tg_id))
    return True, (f"✅ <b>تم التفعيل</b>\n"
                  f"🔑 <code>{key_code}</code>\n"
                  f"📦 {k['label']} · {len(devs) + 1}/{slots} مستخدم · {max_devices} جهاز")


def reset_devices(code):
    k = find_key(code)
    if not k:
        return False
    q("DELETE FROM devices WHERE key=?", (k["code"],))
    q("UPDATE users SET key=NULL, plan='free', max_devices=1 WHERE key=?", (k["code"],))
    return True


def list_keys(limit=30):
    return q("SELECT * FROM keys ORDER BY created_at DESC LIMIT ?", (limit,))


def stats():
    return {
        "users": (q1("SELECT COUNT(*) c FROM users") or {}).get("c", 0),
        "pro": (q1("SELECT COUNT(*) c FROM users WHERE plan='pro'") or {}).get("c", 0),
        "keys": (q1("SELECT COUNT(*) c FROM keys WHERE revoked=0") or {}).get("c", 0),
        "proxies": (q1("SELECT COUNT(*) c FROM proxies WHERE disabled=0") or {}).get("c", 0),
        "today": (q1("SELECT SUM(quota_used) s FROM users WHERE quota_day=?",
                     (today(),)) or {}).get("s", 0) or 0,
    }


def all_users():
    return q("SELECT tg_id FROM users")


# ---------------- proxies ----------------
def add_proxy(tg_id, raw, url, host, port, latency):
    q("""INSERT INTO proxies(tg_id,raw,url,host,port,latency,added_at,checked_at,streak,disabled)
         VALUES(?,?,?,?,?,?,?,?,0,0)
         ON CONFLICT(tg_id,url) DO UPDATE SET
           latency=excluded.latency, checked_at=excluded.checked_at,
           disabled=0, streak=0""",
      (tg_id, raw, url, host, int(port), int(latency or 0), time.time(), time.time()))


def proxies_of(tg_id, only_ok=True):
    sql = "SELECT * FROM proxies WHERE tg_id=?"
    if only_ok:
        sql += " AND disabled=0"
    return q(sql + " ORDER BY latency ASC", (tg_id,))


def count_proxies(tg_id):
    return (q1("SELECT COUNT(*) c FROM proxies WHERE tg_id=? AND disabled=0",
               (tg_id,)) or {}).get("c", 0)


def del_proxy(tg_id, pid):
    q("DELETE FROM proxies WHERE id=? AND tg_id=?", (pid, tg_id))


def clear_proxies(tg_id):
    q("DELETE FROM proxies WHERE tg_id=?", (tg_id,))


def report_proxy(pid, ok):
    with LOCK:
        if ok:
            q("UPDATE proxies SET oks=oks+1, streak=0, checked_at=? WHERE id=?",
              (time.time(), pid))
        else:
            q("UPDATE proxies SET fails=fails+1, streak=streak+1, checked_at=? WHERE id=?",
              (time.time(), pid))
            q("UPDATE proxies SET disabled=1 WHERE id=? AND streak>=?",
              (pid, int(os.getenv("PROXY_MAX_FAILS", "3"))))


def all_proxies():
    return q("SELECT * FROM proxies WHERE disabled=0")


# ---------------- purchases ----------------
def add_purchase(tg_id, item_type, item_id, amount):
    q("""INSERT INTO purchases(tg_id, item_type, item_id, amount, status, created_at)
         VALUES(?,?,?,?,?,?)""",
      (tg_id, item_type, item_id, float(amount or 0), "pending", time.time()))


def list_purchases(tg_id, limit=20):
    return q("SELECT * FROM purchases WHERE tg_id=? ORDER BY created_at DESC LIMIT ?",
             (tg_id, limit))


def all_purchases(limit=100):
    return q("SELECT * FROM purchases ORDER BY created_at DESC LIMIT ?", (limit,))


def mark_purchase_paid(purchase_id):
    q("UPDATE purchases SET status='paid' WHERE id=?", (purchase_id,))


# ---------------- shops ----------------
def add_shop(url, added_by):
    domain = url.replace("https://", "").replace("http://", "").strip("/").split("/")[0]
    full_url = f"https://{domain}"
    q("""INSERT INTO shops(url, domain, added_by, added_at, status)
         VALUES(?,?,?,?,?)
         ON CONFLICT(url) DO UPDATE SET
           added_by=excluded.added_by, added_at=excluded.added_at""",
      (full_url, domain, added_by, time.time(), "pending"))
    return get_shop_by_url(full_url)


def get_shop_by_url(url):
    return q1("SELECT * FROM shops WHERE url=?", (url,))


def get_shop(shop_id):
    return q1("SELECT * FROM shops WHERE id=?", (shop_id,))


def update_shop_check(shop_id, ok, product_count=0, has_direct_payment=False,
                      price_min=0, price_max=0, currency="USD",
                      sample_product="", reason=""):
    q("""UPDATE shops SET
           status=?, product_count=?, has_direct_payment=?,
           price_min=?, price_max=?, currency=?, sample_product=?,
           reason=?, checked_at=?
         WHERE id=?""",
      ("approved" if ok else "rejected", product_count, int(has_direct_payment),
       price_min, price_max, currency, sample_product, reason, time.time(), shop_id))


def approve_shop(shop_id):
    q("UPDATE shops SET status='approved' WHERE id=?", (shop_id,))


def reject_shop(shop_id):
    q("UPDATE shops SET status='rejected' WHERE id=?", (shop_id,))


def list_shops(status=None, limit=100):
    if status:
        return q("SELECT * FROM shops WHERE status=? ORDER BY added_at DESC LIMIT ?",
                 (status, limit))
    return q("SELECT * FROM shops ORDER BY added_at DESC LIMIT ?", (limit,))


def count_shops(status=None):
    if status:
        return (q1("SELECT COUNT(*) c FROM shops WHERE status=?", (status,)) or {}).get("c", 0)
    return (q1("SELECT COUNT(*) c FROM shops") or {}).get("c", 0)


def get_random_shop():
    return q1("SELECT * FROM shops WHERE status='approved' ORDER BY RANDOM() LIMIT 1")


def delete_shop(shop_id):
    q("DELETE FROM shops WHERE id=?", (shop_id,))


def mark_shop_used(shop_id):
    q("UPDATE shops SET last_used_at=?, use_count=use_count+1 WHERE id=?",
      (time.time(), shop_id))


# ---------------- settings ----------------
def get_setting(key, default=None):
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    return default if not r else r["value"]


def set_setting(key, value):
    q("""INSERT INTO settings(key, value) VALUES(?,?)
         ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
      (key, str(value)))


def get_bool_setting(key, default=False):
    v = get_setting(key)
    return default if v is None else str(v).lower() in ("1", "true", "yes", "on")


def set_bool_setting(key, value):
    set_setting(key, "1" if value else "0")
