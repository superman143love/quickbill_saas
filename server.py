import hashlib, hmac, io, os, sqlite3, urllib.parse
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

IST = ZoneInfo("Asia/Kolkata")
def now_ist():
    return datetime.now(IST)

DATABASE_URL = (os.environ.get("DATABASE_URL") or "").strip()
if DATABASE_URL:
    import psycopg2

SECRET_KEY = os.environ.get("SECRET_KEY", "quickbill_secret_2026_secure_key")
ADMIN_PHONE = os.environ.get("ADMIN_PHONE", "918801105491")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "admin123")

app = FastAPI()
UPLOAD_DIR = "uploaded_qrs"
os.makedirs(UPLOAD_DIR, exist_ok=True)

MSG_PLANS = {
    "FREE": {"label": "Free", "msgs_per_day": 0},
    "SILVER": {"label": "Silver (₹299)", "msgs_per_day": 1},
    "GOLD": {"label": "Gold (₹599)", "msgs_per_day": 2},
    "DIAMOND": {"label": "Diamond (₹999)", "msgs_per_day": 4},
}

CALL_PLANS = {
    "NONE": {"label": "No Call Plan", "calls": 0},
    "STARTER": {"label": "Voice Starter (₹999)", "calls": 400},
    "PRO": {"label": "Voice Pro (₹1,999)", "calls": 900},
    "BUSINESS": {"label": "Voice Business (₹2,999)", "calls": 1500},
    "ENTERPRISE": {"label": "Enterprise (₹4,999)", "calls": 2800},
}


@app.get("/manifest.json")
def get_manifest():
    if os.path.exists("manifest.json"):
        return FileResponse("manifest.json", media_type="application/manifest+json")
    return HTMLResponse("{}", 404)


@app.get("/icon.png")
def get_icon():
    if os.path.exists("icon.png"):
        return FileResponse("icon.png", media_type="image/png")
    return HTMLResponse("Not found", 404)


def hash_pw(pw: str) -> str:
    return hashlib.sha256((pw + SECRET_KEY).encode()).hexdigest()


def sign_token(user_id: int) -> str:
    sig = hmac.new(SECRET_KEY.encode(), str(user_id).encode(), hashlib.sha256).hexdigest()
    return f"{user_id}.{sig}"


def verify_token(token: str):
    if not token or "." not in token:
        return None
    try:
        uid_str, sig = token.split(".", 1)
        expected = hmac.new(SECRET_KEY.encode(), uid_str.encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, expected):
            return int(uid_str)
    except Exception:
        return None
    return None


def norm_phone(p: str) -> str:
    clean = "".join(c for c in str(p) if c.isdigit())
    if len(clean) == 10:
        return "91" + clean
    return clean


def days_until_expiry(expiry_str: str):
    if not expiry_str:
        return None
    try:
        exp_date = datetime.strptime(str(expiry_str)[:10], "%Y-%m-%d").date()
        return (exp_date - now_ist().date()).days
    except Exception:
        return None


class DB:
    @staticmethod
    def get_conn():
        if DATABASE_URL:
            url = DATABASE_URL
            if url.startswith("postgres://"):
                url = url.replace("postgres://", "postgresql://", 1)
            return psycopg2.connect(url)
        return sqlite3.connect("udhaar_system.db")

    @staticmethod
    def ph():
        return "%s" if DATABASE_URL else "?"


def init_db():
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()

    if DATABASE_URL:
        cur.execute("""CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            phone TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            dukaan_name TEXT DEFAULT 'My Dukaan',
            role TEXT DEFAULT 'USER',
            is_active INTEGER DEFAULT 1,
            created_at TEXT,
            last_login TEXT,
            plan_name TEXT DEFAULT 'FREE',
            msgs_per_day INTEGER DEFAULT 0,
            plan_expiry TEXT DEFAULT '',
            call_plan TEXT DEFAULT 'NONE',
            calls_remaining INTEGER DEFAULT 0,
            call_expiry TEXT DEFAULT ''
        )""")
        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS plan_name TEXT DEFAULT 'FREE'")
        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS msgs_per_day INTEGER DEFAULT 0")
        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS plan_expiry TEXT DEFAULT ''")
        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS call_plan TEXT DEFAULT 'NONE'")
        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS calls_remaining INTEGER DEFAULT 0")
        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS call_expiry TEXT DEFAULT ''")
        cur.execute("""CREATE TABLE IF NOT EXISTS receivables (
            id SERIAL PRIMARY KEY,
            user_id INTEGER DEFAULT 1,
            customer_name TEXT, phone TEXT, invoice_no TEXT UNIQUE,
            pending_amount NUMERIC(12,2), due_date TEXT, status TEXT DEFAULT 'PENDING',
            custom_qr_path TEXT DEFAULT ''
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS payment_logs (
            id SERIAL PRIMARY KEY,
            user_id INTEGER DEFAULT 1,
            invoice_no TEXT, customer_name TEXT, amount_paid NUMERIC(12,2),
            remaining_balance NUMERIC(12,2), payment_mode TEXT, paid_at TEXT
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY,
            user_id INTEGER DEFAULT 1,
            wholesaler_name TEXT DEFAULT 'My Dukaan',
            upi_id TEXT DEFAULT 'mydukaan@upi',
            bank_name TEXT DEFAULT 'HDFC Bank',
            account_number TEXT DEFAULT '',
            ifsc_code TEXT DEFAULT '',
            settlement_mode TEXT DEFAULT 'INSTANT',
            gstin TEXT DEFAULT '',
            store_address TEXT DEFAULT ''
        )""")
        for tbl in ("receivables", "payment_logs", "settings"):
            cur.execute(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS user_id INTEGER DEFAULT 1")
    else:
        cur.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            dukaan_name TEXT DEFAULT 'My Dukaan',
            role TEXT DEFAULT 'USER',
            is_active INTEGER DEFAULT 1,
            created_at TEXT,
            last_login TEXT,
            plan_name TEXT DEFAULT 'FREE',
            msgs_per_day INTEGER DEFAULT 0,
            plan_expiry TEXT DEFAULT '',
            call_plan TEXT DEFAULT 'NONE',
            calls_remaining INTEGER DEFAULT 0,
            call_expiry TEXT DEFAULT ''
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS receivables (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            customer_name TEXT, phone TEXT, invoice_no TEXT UNIQUE,
            pending_amount REAL, due_date TEXT, status TEXT DEFAULT 'PENDING',
            custom_qr_path TEXT DEFAULT ''
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS payment_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            invoice_no TEXT, customer_name TEXT, amount_paid REAL,
            remaining_balance REAL, payment_mode TEXT, paid_at TEXT
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY,
            user_id INTEGER DEFAULT 1,
            wholesaler_name TEXT DEFAULT 'My Dukaan',
            upi_id TEXT DEFAULT 'mydukaan@upi',
            bank_name TEXT DEFAULT 'HDFC Bank',
            account_number TEXT DEFAULT '',
            ifsc_code TEXT DEFAULT '',
            settlement_mode TEXT DEFAULT 'INSTANT',
            gstin TEXT DEFAULT '',
            store_address TEXT DEFAULT ''
        )""")

    now_str = now_ist().strftime("%d %b %Y, %I:%M %p")
    cur.execute(f"SELECT id FROM users WHERE phone = {ph}", (ADMIN_PHONE,))
    row = cur.fetchone()
    if not row:
        cur.execute(
            f"INSERT INTO users (phone, password_hash, dukaan_name, role, is_active, created_at, last_login, plan_name, msgs_per_day, plan_expiry, call_plan, calls_remaining, call_expiry) VALUES ({ph}, {ph}, {ph}, 'ADMIN', 1, {ph}, {ph}, 'DIAMOND', 4, '2099-12-31', 'ENTERPRISE', 2800, '2099-12-31')",
            (ADMIN_PHONE, hash_pw(ADMIN_PASS), "Apex Wholesale Distributors", now_str, now_str),
        )
        cur.execute(f"SELECT id FROM users WHERE phone = {ph}", (ADMIN_PHONE,))
        admin_id = cur.fetchone()[0]
    else:
        admin_id = row[0]

    cur.execute(f"SELECT user_id FROM settings WHERE user_id = {ph}", (admin_id,))
    if not cur.fetchone():
        cur.execute(
            f"INSERT INTO settings (id, user_id, wholesaler_name, upi_id, bank_name, account_number, ifsc_code, settlement_mode, gstin, store_address) VALUES ({ph}, {ph}, 'Apex Wholesale Distributors', 'apexdistributors@upi', 'HDFC Bank', '5010045892145', 'HDFC0000123', 'INSTANT', '', '')",
            (admin_id, admin_id),
        )
    conn.commit()
    conn.close()


init_db()


def get_current_user(request: Request):
    uid = verify_token(request.cookies.get("qb_session", ""))
    if not uid:
        return None
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(
        f"SELECT id, phone, dukaan_name, role, is_active, COALESCE(plan_name, 'FREE'), COALESCE(msgs_per_day, 0), COALESCE(plan_expiry, ''), COALESCE(call_plan, 'NONE'), COALESCE(calls_remaining, 0), COALESCE(call_expiry, '') FROM users WHERE id = {ph}",
        (uid,),
    )
    row = cur.fetchone()
    conn.close()
    if not row or row[4] != 1:
        return None
    return {
        "id": row[0], "phone": row[1], "dukaan_name": row[2], "role": row[3],
        "plan_name": row[5], "msgs_per_day": row[6], "plan_expiry": row[7],
        "call_plan": row[8], "calls_remaining": row[9], "call_expiry": row[10]
    }


def get_settings(user_id: int):
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(
        f"SELECT wholesaler_name, upi_id, COALESCE(bank_name, 'HDFC Bank'), COALESCE(account_number, ''), COALESCE(ifsc_code, ''), COALESCE(settlement_mode, 'INSTANT'), COALESCE(gstin, ''), COALESCE(store_address, '') FROM settings WHERE user_id = {ph}",
        (user_id,),
    )
    row = cur.fetchone()
    conn.close()
    return row if row else ("My Dukaan", "mydukaan@upi", "HDFC Bank", "", "", "INSTANT", "", "")


@app.get("/qr-img/{filename}")
def get_qr_image(filename: str):
    p = os.path.join(UPLOAD_DIR, filename)
    return FileResponse(p) if os.path.exists(p) else HTMLResponse("Not found", 404)


@app.get("/login", response_class=HTMLResponse)
def login_page(error: str = ""):
    err_html = f'<div style="background:#fee2e2;color:#991b1b;padding:10px;border-radius:6px;font-size:13px;margin-bottom:12px;">{error}</div>' if error else ""
    return f"""<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1.0"><meta name="theme-color" content="#0f172a"><link rel="manifest" href="/manifest.json"><link rel="apple-touch-icon" href="/icon.png"><title>BakayaPay - Login</title>
    <style>body{{font-family:sans-serif;background:#0f172a;display:flex;justify-content:center;align-items:center;min-height:100vh;margin:0;padding:15px;}}
    .card{{background:white;padding:28px;border-radius:12px;width:100%;max-width:380px;box-shadow:0 10px 25px rgba(0,0,0,0.3);}}
    .inp{{width:100%;padding:10px;margin:6px 0 14px 0;border:1px solid #cbd5e1;border-radius:6px;box-sizing:border-box;font-size:14px;}}
    .btn{{width:100%;background:#2563eb;color:white;border:none;padding:12px;border-radius:6px;font-weight:bold;font-size:15px;cursor:pointer;}}</style></head>
    <body><div class="card">
        <h2 style="margin:0;color:#0f172a;text-align:center;">BakayaPay</h2>
        <p style="text-align:center;color:#64748b;font-size:13px;margin:4px 0 18px 0;">Apne mobile number aur password se login karein</p>
        {err_html}
        <form action="/login" method="post">
            <label style="font-size:12px;font-weight:bold;color:#334155;">Mobile Number</label>
            <input type="text" name="phone" placeholder="e.g. 9876543210" required class="inp">
            <label style="font-size:12px;font-weight:bold;color:#334155;">Password</label>
            <input type="password" name="password" placeholder="Apna password dalein" required class="inp">
            <button type="submit" class="btn">Login Karein</button>
        </form>
        <div style="text-align:center;margin-top:16px;font-size:13px;color:#475569;">
            Nayi dukaan hai? <a href="/register" style="color:#2563eb;font-weight:bold;text-decoration:none;">Register Karein</a>
        </div>
    </div></body></html>"""


@app.post("/login")
def login_submit(phone: str = Form(...), password: str = Form(...)):
    p = norm_phone(phone)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(f"SELECT id, password_hash, is_active FROM users WHERE phone = {ph}", (p,))
    row = cur.fetchone()
    if not row or row[1] != hash_pw(password):
        conn.close()
        return RedirectResponse(url="/login?error=Galat+mobile+number+ya+password!", status_code=303)
    if row[2] != 1:
        conn.close()
        return RedirectResponse(url="/login?error=Aapka+account+blocked+hai.+Admin+se+sampark+karein.", status_code=303)
    now_str = now_ist().strftime("%d %b %Y, %I:%M %p")
    cur.execute(f"UPDATE users SET last_login = {ph} WHERE id = {ph}", (now_str, row[0]))
    conn.commit()
    conn.close()
    resp = RedirectResponse(url="/", status_code=303)
    resp.set_cookie("qb_session", sign_token(row[0]), httponly=True, max_age=60 * 60 * 24 * 30)
    return resp


@app.get("/register", response_class=HTMLResponse)
def register_page(error: str = ""):
    err_html = f'<div style="background:#fee2e2;color:#991b1b;padding:10px;border-radius:6px;font-size:13px;margin-bottom:12px;">{error}</div>' if error else ""
    return f"""<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1.0"><meta name="theme-color" content="#0f172a"><link rel="manifest" href="/manifest.json"><link rel="apple-touch-icon" href="/icon.png"><title>BakayaPay - Register Dukaan</title>
    <style>body{{font-family:sans-serif;background:#0f172a;display:flex;justify-content:center;align-items:center;min-height:100vh;margin:0;padding:15px;}}
    .card{{background:white;padding:28px;border-radius:12px;width:100%;max-width:380px;box-shadow:0 10px 25px rgba(0,0,0,0.3);}}
    .inp{{width:100%;padding:10px;margin:6px 0 14px 0;border:1px solid #cbd5e1;border-radius:6px;box-sizing:border-box;font-size:14px;}}
    .btn{{width:100%;background:#16a34a;color:white;border:none;padding:12px;border-radius:6px;font-weight:bold;font-size:15px;cursor:pointer;}}</style></head>
    <body><div class="card">
        <h2 style="margin:0;color:#0f172a;text-align:center;">BakayaPay Register</h2>
        <p style="text-align:center;color:#64748b;font-size:13px;margin:4px 0 18px 0;">Apna alag BakayaPay account banayein</p>
        {err_html}
        <form action="/register" method="post">
            <label style="font-size:12px;font-weight:bold;color:#334155;">Dukaan / Firm Ka Naam</label>
            <input type="text" name="dukaan_name" placeholder="e.g. Sharma Traders" required class="inp">
            <label style="font-size:12px;font-weight:bold;color:#334155;">Mobile Number (WhatsApp)</label>
            <input type="text" name="phone" placeholder="e.g. 9876543210" required class="inp">
            <label style="font-size:12px;font-weight:bold;color:#334155;">Password Set Karein</label>
            <input type="password" name="password" placeholder="Kam se kam 4 letters" minlength="4" required class="inp">
            <button type="submit" class="btn">Account Banayein</button>
        </form>
        <div style="text-align:center;margin-top:16px;font-size:13px;color:#475569;">
            Pehle se account hai? <a href="/login" style="color:#2563eb;font-weight:bold;text-decoration:none;">Login Karein</a>
        </div>
    </div></body></html>"""


@app.post("/register")
def register_submit(dukaan_name: str = Form(...), phone: str = Form(...), password: str = Form(...)):
    p = norm_phone(phone)
    if len(p) < 10:
        return RedirectResponse(url="/register?error=Sahi+mobile+number+dalein!", status_code=303)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(f"SELECT id FROM users WHERE phone = {ph}", (p,))
    if cur.fetchone():
        conn.close()
        return RedirectResponse(url="/register?error=Yeh+mobile+number+pehle+se+registered+hai!", status_code=303)
    now_str = now_ist().strftime("%d %b %Y, %I:%M %p")
    cur.execute(
        f"INSERT INTO users (phone, password_hash, dukaan_name, role, is_active, created_at, last_login, plan_name, msgs_per_day, plan_expiry, call_plan, calls_remaining, call_expiry) VALUES ({ph}, {ph}, {ph}, 'USER', 1, {ph}, {ph}, 'FREE', 0, '', 'NONE', 0, '')",
        (p, hash_pw(password), dukaan_name.strip(), now_str, now_str),
    )
    cur.execute(f"SELECT id FROM users WHERE phone = {ph}", (p,))
    new_uid = cur.fetchone()[0]
    cur.execute(
        f"INSERT INTO settings (id, user_id, wholesaler_name, upi_id, bank_name, account_number, ifsc_code, settlement_mode, gstin, store_address) VALUES ({ph}, {ph}, {ph}, 'mydukaan@upi', 'HDFC Bank', '', '', 'INSTANT', '', '')",
        (new_uid, new_uid, dukaan_name.strip()),
    )
    conn.commit()
    conn.close()
    resp = RedirectResponse(url="/", status_code=303)
    resp.set_cookie("qb_session", sign_token(new_uid), httponly=True, max_age=60 * 60 * 24 * 30)
    return resp


@app.get("/logout")
def logout():
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie("qb_session")
    return resp


@app.get("/admin", response_class=HTMLResponse)
def admin_panel(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if user["role"] != "ADMIN":
        return HTMLResponse("<h3>Sirf Admin is page ko dekh sakta hai.</h3><a href='/'>Wapas jayein</a>", 403)

    conn = DB.get_conn()
    cur = conn.cursor()
    cur.execute("""SELECT u.id, u.phone, u.dukaan_name, u.role, u.is_active, u.last_login,
                          COALESCE(u.plan_name, 'FREE'), COALESCE(u.msgs_per_day, 0), COALESCE(u.plan_expiry, ''),
                          COALESCE(u.call_plan, 'NONE'), COALESCE(u.calls_remaining, 0), COALESCE(u.call_expiry, ''),
                          (SELECT COUNT(*) FROM receivables r WHERE r.user_id = u.id) as bill_cnt
                   FROM users u ORDER BY u.id DESC""")
    users_list = cur.fetchall()
    conn.close()

    rows_html = ""
    for uid, phone, d_name, role, is_active, last_login, plan_name, msgs_day, expiry, c_plan, c_rem, c_exp, bill_cnt in users_list:
        status_badge = '<span style="background:#dcfce7;color:#166534;padding:3px 8px;border-radius:10px;font-size:11px;font-weight:bold;">Active</span>' if is_active == 1 else '<span style="background:#fee2e2;color:#991b1b;padding:3px 8px;border-radius:10px;font-size:11px;font-weight:bold;">Blocked</span>'
        d_left = days_until_expiry(expiry)
        exp_badge = f'<span style="color:#64748b;font-size:11px;">{expiry or "No Expiry"}</span>'
        if plan_name != "FREE" and d_left is not None:
            if d_left < 0:
                exp_badge = f'<span style="background:#fee2e2;color:#991b1b;padding:2px 6px;border-radius:6px;font-size:11px;font-weight:bold;">Expired</span>'
            elif d_left <= 3:
                exp_badge = f'<span style="background:#fef08a;color:#854d0e;padding:2px 6px;border-radius:6px;font-size:11px;font-weight:bold;">{d_left}d left</span>'

        plan_form = ""
        call_form = ""
        if role != "ADMIN":
            sel_f = "selected" if plan_name == "FREE" else ""
            sel_s = "selected" if plan_name == "SILVER" else ""
            sel_g = "selected" if plan_name == "GOLD" else ""
            sel_d = "selected" if plan_name == "DIAMOND" else ""
            plan_form = f"""<form action="/admin/set-plan/{uid}" method="post" style="display:flex;gap:3px;align-items:center;flex-wrap:wrap;">
                <select name="plan_name" style="padding:3px;border-radius:4px;border:1px solid #cbd5e1;font-size:11px;">
                    <option value="FREE" {sel_f}>FREE</option>
                    <option value="SILVER" {sel_s}>₹299 (1/d)</option>
                    <option value="GOLD" {sel_g}>₹599 (2/d)</option>
                    <option value="DIAMOND" {sel_d}>₹999 (4/d)</option>
                </select>
                <select name="duration_days" style="padding:3px;border-radius:4px;border:1px solid #cbd5e1;font-size:11px;">
                    <option value="30">1m</option><option value="90">3m</option><option value="180">6m</option><option value="365">1y</option>
                </select>
                <button type="submit" style="background:#2563eb;color:white;border:none;padding:3px 6px;border-radius:4px;font-size:11px;cursor:pointer;font-weight:bold;">Set</button>
            </form>"""

            cs_n = "selected" if c_plan == "NONE" else ""
            cs_s = "selected" if c_plan == "STARTER" else ""
            cs_p = "selected" if c_plan == "PRO" else ""
            cs_b = "selected" if c_plan == "BUSINESS" else ""
            cs_e = "selected" if c_plan == "ENTERPRISE" else ""
            call_form = f"""<form action="/admin/set-call-plan/{uid}" method="post" style="display:flex;gap:3px;align-items:center;flex-wrap:wrap;">
                <select name="call_plan" style="padding:3px;border-radius:4px;border:1px solid #cbd5e1;font-size:11px;">
                    <option value="NONE" {cs_n}>None</option>
                    <option value="STARTER" {cs_s}>₹999 (400)</option>
                    <option value="PRO" {cs_p}>₹1999 (900)</option>
                    <option value="BUSINESS" {cs_b}>₹2999 (1500)</option>
                    <option value="ENTERPRISE" {cs_e}>₹4999 (2800)</option>
                </select>
                <button type="submit" style="background:#7c3aed;color:white;border:none;padding:3px 6px;border-radius:4px;font-size:11px;cursor:pointer;font-weight:bold;">Set</button>
            </form><small style="color:#64748b;">Left: <b>{c_rem}</b> calls</small>"""
        else:
            plan_form = f'<b>{plan_name}</b>'
            call_form = f'<b>{c_plan}</b> ({c_rem})'

        toggle_btn = ""
        reset_form = ""
        if role != "ADMIN":
            btn_text = "Block" if is_active == 1 else "Unblock"
            btn_col = "#dc2626" if is_active == 1 else "#16a34a"
            toggle_btn = f'<form action="/admin/toggle-user/{uid}" method="post" style="display:inline;"><button type="submit" style="background:{btn_col};color:white;border:none;padding:5px 9px;border-radius:5px;font-size:11px;cursor:pointer;font-weight:bold;">{btn_text}</button></form>'
            reset_form = f'<form action="/admin/reset-password/{uid}" method="post" style="display:flex;gap:3px;margin-top:5px;"><input type="text" name="new_password" placeholder="New pass" minlength="4" required style="width:68px;padding:3px;font-size:11px;border:1px solid #cbd5e1;border-radius:4px;"><button type="submit" style="background:#0ea5e9;color:white;border:none;padding:3px 6px;border-radius:4px;font-size:11px;cursor:pointer;font-weight:bold;">Reset</button></form>'

        rows_html += f"""<tr>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;"><b>{d_name}</b><br><small style="color:#64748b;">ID: {uid} ({phone})</small></td>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{plan_form}<br>{exp_badge}</td>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{call_form}</td>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;font-weight:bold;">{bill_cnt}</td>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{status_badge}</td>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{toggle_btn}{reset_form}</td>
        </tr>"""

    return f"""<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1.0"><meta name="theme-color" content="#0f172a"><link rel="manifest" href="/manifest.json"><title>BakayaPay Admin Panel</title>
    <style>body{{font-family:sans-serif;background:#f8fafc;padding:20px;margin:0;display:flex;justify-content:center;}}.c{{max-width:1150px;width:100%;}}.box{{background:white;padding:18px;border-radius:10px;box-shadow:0 1px 4px rgba(0,0,0,0.06);margin-bottom:18px;}}table{{width:100%;border-collapse:collapse;font-size:13px;text-align:left;}}th{{background:#f1f5f9;padding:8px;color:#475569;}}</style></head>
    <body><div class="c">
        <div class="box" style="background:#0f172a;color:white;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
            <div><h2 style="margin:0;color:#38bdf8;">BakayaPay Admin Control</h2><small style="color:#94a3b8;">Total Dukaandar: <b>{len(users_list)}</b> | Separate WhatsApp & Voice Call Plans</small></div>
            <a href="/" style="background:#2563eb;color:white;text-decoration:none;padding:8px 14px;border-radius:6px;font-weight:bold;font-size:13px;">← Dashboard</a>
        </div>
        <div class="box" style="overflow-x:auto;">
            <table><thead><tr><th>Dukaan</th><th>WhatsApp Plan</th><th>Voice Call Plan</th><th>Bills</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>{rows_html}</tbody></table>
        </div>
    </div></body></html>"""


@app.post("/admin/set-plan/{uid}")
def set_user_plan(uid: int, request: Request, plan_name: str = Form(...), duration_days: int = Form(30)):
    user = get_current_user(request)
    if not user or user["role"] != "ADMIN":
        return RedirectResponse(url="/login", status_code=303)
    plan_key = plan_name.upper()
    info = MSG_PLANS.get(plan_key, MSG_PLANS["FREE"])
    msgs = info["msgs_per_day"]
    expiry = "" if plan_key == "FREE" else str(now_ist().date() + timedelta(days=int(duration_days)))
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(
        f"UPDATE users SET plan_name = {ph}, msgs_per_day = {ph}, plan_expiry = {ph} WHERE id = {ph}",
        (plan_key, msgs, expiry, uid),
    )
    conn.commit()
    conn.close()
    return RedirectResponse(url="/admin", status_code=303)


@app.post("/admin/set-call-plan/{uid}")
def set_user_call_plan(uid: int, request: Request, call_plan: str = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] != "ADMIN":
        return RedirectResponse(url="/login", status_code=303)
    key = call_plan.upper()
    info = CALL_PLANS.get(key, CALL_PLANS["NONE"])
    expiry = "" if key == "NONE" else str(now_ist().date() + timedelta(days=30))
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(
        f"UPDATE users SET call_plan = {ph}, calls_remaining = {ph}, call_expiry = {ph} WHERE id = {ph}",
        (key, info["calls"], expiry, uid),
    )
    conn.commit()
    conn.close()
    return RedirectResponse(url="/admin", status_code=303)


@app.post("/admin/toggle-user/{uid}")
def toggle_user(uid: int, request: Request):
    user = get_current_user(request)
    if not user or user["role"] != "ADMIN":
        return RedirectResponse(url="/login", status_code=303)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(f"SELECT is_active, role FROM users WHERE id = {ph}", (uid,))
    row = cur.fetchone()
    if row and row[1] != "ADMIN":
        new_val = 0 if row[0] == 1 else 1
        cur.execute(f"UPDATE users SET is_active = {ph} WHERE id = {ph}", (new_val, uid))
        conn.commit()
    conn.close()
    return RedirectResponse(url="/admin", status_code=303)


@app.post("/admin/reset-password/{uid}")
def reset_user_password(uid: int, request: Request, new_password: str = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] != "ADMIN":
        return RedirectResponse(url="/login", status_code=303)
    if len(new_password.strip()) < 4:
        return RedirectResponse(url="/admin", status_code=303)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(
        f"UPDATE users SET password_hash = {ph} WHERE id = {ph}",
        (hash_pw(new_password.strip()), uid),
    )
    conn.commit()
    conn.close()
    return RedirectResponse(url="/admin", status_code=303)


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    uid = user["id"]
    w_name, def_upi, b_name, acc_no, ifsc, sett_mode, gstin_no, address = get_settings(uid)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(f"SELECT COUNT(*), COALESCE(SUM(pending_amount), 0) FROM receivables WHERE status = 'PENDING' AND user_id = {ph}", (uid,))
    total_bills, total_amount = cur.fetchone()
    today_val = str(now_ist().date())

    cur.execute(f"SELECT COUNT(*) FROM receivables WHERE status = 'PENDING' AND due_date <= {ph} AND user_id = {ph}", (today_val, uid))
    due_today = cur.fetchone()[0]

    cur.execute(f"SELECT customer_name, phone, invoice_no, pending_amount, due_date, custom_qr_path FROM receivables WHERE status = 'PENDING' AND user_id = {ph} ORDER BY due_date ASC", (uid,))
    pending = cur.fetchall()

    cur.execute(f"SELECT l.customer_name, l.invoice_no, l.amount_paid, l.remaining_balance, l.payment_mode, l.paid_at, COALESCE(r.phone, '') FROM payment_logs l LEFT JOIN receivables r ON l.invoice_no = r.invoice_no WHERE l.user_id = {ph} ORDER BY l.id DESC LIMIT 20", (uid,))
    logs = cur.fetchall()
    conn.close()

    expiry_banner = ""
    p_name = user["plan_name"]
    d_left = days_until_expiry(user["plan_expiry"])
    if p_name != "FREE" and d_left is not None and d_left <= 3:
        admin_wa_msg = f"Namaste BakayaPay Admin, mujhe apna {p_name} WhatsApp plan recharge karwana hai. Dukaan: {w_name} ({user['phone']})."
        admin_wa_link = "https://wa.me/" + ADMIN_PHONE + "?text=" + urllib.parse.quote(admin_wa_msg)
        if d_left < 0:
            expiry_banner = f'<div style="background:#fee2e2;border:1px solid #f87171;color:#991b1b;padding:12px 16px;border-radius:8px;margin-bottom:15px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;font-size:13px;"><span><b>Plan Expired:</b> Aapka <b>{p_name}</b> plan khatam ho chuka hai.</span><a href="{admin_wa_link}" target="_blank" style="background:#dc2626;color:white;padding:6px 12px;border-radius:6px;text-decoration:none;font-weight:bold;">Recharge Now</a></div>'
        else:
            expiry_banner = f'<div style="background:#fef9c3;border:1px solid #facc15;color:#854d0e;padding:12px 16px;border-radius:8px;margin-bottom:15px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;font-size:13px;"><span><b>Recharge Reminder:</b> Aapka <b>{p_name}</b> plan <b>{d_left} din</b> mein khatam hone wala hai!</span><a href="{admin_wa_link}" target="_blank" style="background:#ca8a04;color:white;padding:6px 12px;border-radius:6px;text-decoration:none;font-weight:bold;">Recharge Now</a></div>'

    p_rows = ""
    for name, phone, inv, amt, due, qr in pending:
        clean_p = norm_phone(phone)
        pay_url = "https://quickbill-saas.onrender.com/pay/" + str(inv)
        amt_str = f"{float(amt):,.2f}"
        msg = f"Namaste {name},\n{w_name} bill #{inv} (Rs {amt_str}) pending hai. Due: {due}.\nPay: {pay_url}"
        wa = "https://wa.me/" + str(clean_p) + "?text=" + urllib.parse.quote(msg)
        qr_tag = '<span style="background:#dcfce7;color:#166534;padding:2px 6px;border-radius:4px;font-size:11px;">Custom QR</span>' if qr else '<span style="color:#64748b;font-size:11px;">Default Setup</span>'
        p_rows += f"""<tr class="bill-row">
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;"><b>{name}</b><br><small style="color:#64748b;">{clean_p}</small></td>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;"><b>{inv}</b><br>{qr_tag}</td>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;color:#dc2626;font-weight:bold;">Rs {amt_str}</td>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{due}</td>
            <td style="padding:10px;border-bottom:1px solid #e2e8f0;">
                <div style="display:flex;gap:5px;flex-wrap:wrap;margin-bottom:6px;">
                    <a href="{wa}" target="_blank" style="background:#25D366;color:white;padding:5px 8px;border-radius:5px;text-decoration:none;font-size:12px;font-weight:bold;">WhatsApp</a>
                    <a href="tel:+{clean_p}" style="background:#0ea5e9;color:white;padding:5px 8px;border-radius:5px;text-decoration:none;font-size:12px;font-weight:bold;">Call</a>
                    <button onclick="openCash('{inv}', '{name}', {amt})" style="background:#059669;color:white;border:none;padding:5px 8px;border-radius:5px;font-size:12px;font-weight:bold;cursor:pointer;">Paid</button>
                    <a href="{pay_url}" target="_blank" style="background:#6366f1;color:white;padding:5px 8px;border-radius:5px;text-decoration:none;font-size:12px;font-weight:bold;">Bill</a>
                    <form action="/delete-bill/{inv}" method="post" onsubmit="return confirm('Pakka yeh bill delete karna hai?')" style="display:inline;"><button type="submit" style="background:#ef4444;color:white;border:none;padding:5px 8px;border-radius:5px;font-size:12px;font-weight:bold;cursor:pointer;">Del</button></form>
                </div>
                <form action="/upload-qr/{inv}" method="post" enctype="multipart/form-data" style="display:flex;gap:4px;">
                    <input type="file" name="qr_file" accept="image/*" required style="font-size:11px;width:130px;">
                    <button type="submit" style="background:#334155;color:white;border:none;padding:3px 6px;border-radius:4px;font-size:11px;cursor:pointer;">Set QR</button>
                </form>
            </td>
        </tr>"""

    l_rows = ""
    for c_name, inv, p_amt, rem, mode, p_time, r_phone in logs:
        rem_str = f"{float(rem):,.2f}"
        badge = f"Partial (Bacha: Rs {rem_str})" if float(rem) > 0 else "Full Cleared"
        col = "#854d0e" if float(rem) > 0 else "#166534"
        bg = "#fef08a" if float(rem) > 0 else "#dcfce7"
        paid_str = f"{float(p_amt):,.2f}"
        parchi_url = f"/pay/{inv}"
        wa_btn = ""
        if r_phone:
            clean_c_phone = norm_phone(r_phone)
            receipt_full_url = f"https://quickbill-saas.onrender.com/pay/{inv}"
            rcpt_msg = f"Namaste {c_name},\nAapka payment Rs {paid_str} chukta prapt hua (#{inv}).\nParchi: {receipt_full_url}"
            wa_rcpt = "https://wa.me/" + str(clean_c_phone) + "?text=" + urllib.parse.quote(rcpt_msg)
            wa_btn = f'<a href="{wa_rcpt}" target="_blank" style="background:#25D366;color:white;padding:3px 7px;border-radius:4px;text-decoration:none;font-size:11px;font-weight:bold;margin-left:4px;">WA Parchi</a>'

        l_rows += f"""<tr>
            <td style="padding:8px;border-bottom:1px solid #e2e8f0;"><b>{c_name}</b></td>
            <td style="padding:8px;border-bottom:1px solid #e2e8f0;">{inv}</td>
            <td style="padding:8px;border-bottom:1px solid #e2e8f0;font-weight:bold;color:#059669;">Rs {paid_str}</td>
            <td style="padding:8px;border-bottom:1px solid #e2e8f0;"><span style="background:{bg};color:{col};padding:2px 8px;border-radius:10px;font-size:11px;font-weight:bold;">{badge} via {mode}</span></td>
            <td style="padding:8px;border-bottom:1px solid #e2e8f0;font-size:12px;color:#64748b;">{p_time}</td>
            <td style="padding:8px;border-bottom:1px solid #e2e8f0;">
                <a href="{parchi_url}" target="_blank" style="background:#2563eb;color:white;padding:4px 8px;border-radius:4px;text-decoration:none;font-size:11px;font-weight:bold;">Print</a>
                {wa_btn}
            </td>
        </tr>"""

    plan_badge_txt = f"WA: {p_name}" if p_name != "FREE" else "WA: FREE"
    call_badge_txt = f"Calls: {user['calls_remaining']}" if user["call_plan"] != "NONE" else "Calls: OFF"
    db_badge = f'<span style="background:#1e3a8a;color:#bfdbfe;padding:2px 8px;border-radius:12px;font-size:11px;font-weight:bold;">{plan_badge_txt}</span> <span style="background:#4c1d95;color:#e9d5ff;padding:2px 8px;border-radius:12px;font-size:11px;font-weight:bold;">{call_badge_txt}</span>'
    admin_btn = '<a href="/admin" style="background:#f59e0b;color:#0f172a;text-decoration:none;padding:9px 14px;border-radius:6px;font-weight:bold;font-size:13px;">Admin</a>' if user["role"] == "ADMIN" else ""
    p_body = p_rows if p_rows else '<tr><td colspan="5" style="padding:12px;text-align:center;color:#94a3b8;">Sabhi clear hain!</td></tr>'
    l_body = l_rows if l_rows else '<tr><td colspan="6" style="padding:12px;text-align:center;color:#94a3b8;">Koi history nahi hai abhi.</td></tr>'
    total_amt_str = f"{float(total_amount):,.2f}"

    def wa_plan_link(text):
        return "https://wa.me/" + ADMIN_PHONE + "?text=" + urllib.parse.quote(f"Namaste BakayaPay Admin, mujhe {text} lena hai. Dukaan: {w_name} ({user['phone']}).")

    out = '<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1.0"><meta name="theme-color" content="#0f172a"><link rel="manifest" href="/manifest.json"><link rel="apple-touch-icon" href="/icon.png"><title>BakayaPay</title>'
    out += '<script src="https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js"></script>'
    out += '<style>body{font-family:sans-serif;background:#f8fafc;padding:20px;margin:0;display:flex;justify-content:center;}.c{max-width:980px;width:100%;}.grid{display:grid;grid-template-columns:1fr 1fr;gap:15px;margin:15px 0;}.box{background:white;padding:18px;border-radius:10px;box-shadow:0 1px 4px rgba(0,0,0,0.06);margin-bottom:18px;}table{width:100%;border-collapse:collapse;font-size:13px;text-align:left;}th{background:#f1f5f9;padding:8px;color:#475569;}.modal{display:none;position:fixed;z-index:99;left:0;top:0;width:100%;height:100%;background:rgba(0,0,0,0.5);justify-content:center;align-items:center;overflow-y:auto;padding:15px;}.m-box{background:white;padding:20px;border-radius:10px;width:95%;max-width:460px;max-height:90vh;overflow-y:auto;}.inp{width:100%;padding:8px;margin:4px 0 10px 0;border:1px solid #cbd5e1;border-radius:6px;box-sizing:border-box;}</style></head><body>'
    out += '<div class="c">'
    out += expiry_banner
    out += '<div class="box" style="background:#0f172a;color:white;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">'
    out += f'<div><h2 style="margin:0;font-size:22px;color:#38bdf8;">BakayaPay</h2><div style="font-size:12px;color:#94a3b8;margin-top:4px;">Dukaan: <b>{w_name}</b> ({user["phone"]}) &nbsp;{db_badge}</div></div>'
    out += f'<div style="display:flex;gap:8px;flex-wrap:wrap;">{admin_btn}<button onclick="document.getElementById(\'planModal\').style.display=\'flex\'" style="background:#16a34a;color:white;border:none;padding:9px 14px;border-radius:6px;font-weight:bold;cursor:pointer;font-size:13px;">Plans / Recharge</button><button onclick="document.getElementById(\'settModal\').style.display=\'flex\'" style="background:#2563eb;color:white;border:none;padding:9px 14px;border-radius:6px;font-weight:bold;cursor:pointer;font-size:13px;">Settings</button><a href="/logout" style="background:#dc2626;color:white;text-decoration:none;padding:9px 14px;border-radius:6px;font-weight:bold;font-size:13px;">Logout</a></div></div>'
    out += f'<div class="grid"><div class="box"><small style="color:#64748b;font-weight:bold;">TOTAL PENDING UDHAAR</small><div style="font-size:24px;font-weight:bold;color:#dc2626;">Rs {total_amt_str}</div><small>{total_bills} active bills</small></div>'
    out += f'<div class="box"><small style="color:#64748b;font-weight:bold;">AAJ DUE</small><div style="font-size:24px;font-weight:bold;color:#2563eb;">{due_today}</div><small>Bills pending</small></div></div>'
    out += '<div class="box"><h3 style="margin-top:0;">Naya Bill Shamil Karein</h3><div style="display:grid;grid-template-columns:1fr 1fr;gap:15px;">'
    out += '<div style="border:1px dashed #cbd5e1;padding:12px;border-radius:8px;background:#f8fafc;"><b>1. Haath Se Type Karein</b>'
    out += f'<form action="/add-single" method="post" style="margin-top:8px;"><input type="text" name="customer_name" placeholder="Customer Name" required class="inp" style="margin-bottom:6px;"><input type="text" name="phone" placeholder="WhatsApp Number" required class="inp" style="margin-bottom:6px;"><div style="display:flex;gap:6px;"><input type="text" name="invoice_no" placeholder="Bill No" required class="inp"><input type="number" step="0.01" name="amount" placeholder="Amount (Rs)" required class="inp"></div><input type="date" name="due_date" value="{today_val}" required class="inp"><button type="submit" style="background:#2563eb;color:white;border:none;padding:8px 12px;border-radius:6px;font-weight:bold;width:100%;cursor:pointer;">+ Bill Add Karein</button></form></div>'
    out += '<div><div style="border:1px dashed #cbd5e1;padding:12px;border-radius:8px;background:#f8fafc;margin-bottom:10px;"><b>2. Parchi Scan (OCR)</b><p style="font-size:11px;color:#64748b;margin:4px 0 8px 0;">Bill ki saaf photo chunein:</p><input type="file" id="parchiInput" accept="image/*" onchange="scanParchi(event)" style="font-size:12px;"><div id="ocrStatus" style="font-size:11px;color:#2563eb;margin-top:6px;font-weight:bold;"></div></div>'
    out += '<div style="border:1px dashed #cbd5e1;padding:12px;border-radius:8px;background:#f8fafc;"><b>3. Bulk Excel Upload</b><form action="/upload" method="post" enctype="multipart/form-data" style="margin-top:6px;"><input type="file" name="file" accept=".xlsx,.xls" required style="font-size:11px;margin-bottom:6px;display:block;"><button type="submit" style="background:#334155;color:white;border:none;padding:6px 12px;border-radius:5px;font-size:12px;cursor:pointer;">Excel Upload</button></form></div></div></div></div>'
    out += f'<div class="box"><div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;"><h3 style="margin:0;">Pending Invoices</h3><input type="text" id="billSearch" onkeyup="filterBills()" placeholder="Search naam, phone, bill no..." style="padding:7px 10px;border:1px solid #cbd5e1;border-radius:6px;font-size:13px;width:230px;"></div><div style="overflow-x:auto;"><table><thead><tr><th>Customer</th><th>Invoice</th><th>Due Amount</th><th>Due Date</th><th>Actions</th></tr></thead><tbody>{p_body}</tbody></table></div></div>'
    out += f'<div class="box"><h3>Payment Logs History</h3><div style="overflow-x:auto;"><table><thead><tr><th>Customer</th><th>Invoice</th><th>Received</th><th>Status</th><th>Date (IST)</th><th>Parchi</th></tr></thead><tbody>{l_body}</tbody></table></div></div></div>'
    out += f'''<div id="planModal" class="modal"><div class="m-box">
        <h3 style="margin-top:0;color:#0f172a;text-align:center;">BakayaPay Plans & Recharge</h3>
        <div style="background:#f0fdf4;border:1px solid #86efac;padding:10px;border-radius:8px;margin-bottom:12px;">
            <b style="color:#166534;font-size:13px;">A. WhatsApp Auto-Message Plans</b>
            <div style="font-size:12px;margin-top:6px;">
                <b>Silver (1 msg/day):</b> ₹299/1m · ₹799/3m · ₹1,499/6m · ₹2,990/1yr
                <a href="{wa_plan_link('SILVER WhatsApp Plan')}" target="_blank" style="display:block;text-align:center;background:#16a34a;color:white;text-decoration:none;padding:5px;border-radius:5px;font-weight:bold;margin:4px 0 8px 0;">Select Silver</a>
                <b>Gold (2 msgs/day):</b> ₹599/1m · ₹1,599/3m · ₹2,999/6m · ₹5,990/1yr
                <a href="{wa_plan_link('GOLD WhatsApp Plan')}" target="_blank" style="display:block;text-align:center;background:#2563eb;color:white;text-decoration:none;padding:5px;border-radius:5px;font-weight:bold;margin:4px 0 8px 0;">Select Gold</a>
                <b>Diamond (4 msgs/day):</b> ₹999/1m · ₹2,699/3m · ₹4,999/6m · ₹9,990/1yr
                <a href="{wa_plan_link('DIAMOND WhatsApp Plan')}" target="_blank" style="display:block;text-align:center;background:#0f172a;color:white;text-decoration:none;padding:5px;border-radius:5px;font-weight:bold;margin-top:4px;">Select Diamond</a>
            </div>
        </div>
        <div style="background:#faf5ff;border:1px solid #d8b4fe;padding:10px;border-radius:8px;margin-bottom:12px;">
            <b style="color:#6b21a8;font-size:13px;">B. Automatic Voice Call Plans</b>
            <div style="font-size:12px;margin-top:6px;">
                <b>Starter:</b> ₹999/mo (400 calls)<br>
                <b>Pro:</b> ₹1,999/mo (900 calls)<br>
                <b>Business:</b> ₹2,999/mo (1,500 calls)<br>
                <b>Enterprise:</b> ₹4,999/mo (2,800 calls)
                <a href="{wa_plan_link('Voice Call Auto-Reminder Plan')}" target="_blank" style="display:block;text-align:center;background:#7c3aed;color:white;text-decoration:none;padding:6px;border-radius:5px;font-weight:bold;margin-top:8px;">Activate Voice Call Plan</a>
            </div>
        </div>
        <button type="button" onclick="document.getElementById('planModal').style.display='none'" style="width:100%;background:#94a3b8;color:white;border:none;padding:8px;border-radius:6px;font-weight:bold;cursor:pointer;">Close</button>
    </div></div>'''
    out += '<div id="settModal" class="modal"><div class="m-box"><h3 style="margin-top:0;color:#334155;">Dukaan & UPI Settings</h3>'
    out += f'<form action="/update-settings" method="post"><label style="font-size:12px;font-weight:bold;">Wholesaler / Firm Name:</label><input type="text" name="wholesaler_name" value="{w_name}" required class="inp">'
    out += f'<label style="font-size:12px;font-weight:bold;">Primary UPI ID:</label><input type="text" name="upi_id" value="{def_upi}" required class="inp">'
    out += f'<label style="font-size:12px;font-weight:bold;">GSTIN (Optional):</label><input type="text" name="gstin" value="{gstin_no}" class="inp">'
    out += f'<label style="font-size:12px;font-weight:bold;">Dukaan Address (Optional):</label><input type="text" name="store_address" value="{address}" class="inp">'
    out += f'<label style="font-size:12px;font-weight:bold;">Bank Name:</label><input type="text" name="bank_name" value="{b_name}" required class="inp">'
    out += f'<label style="font-size:12px;font-weight:bold;">Bank Account Number (Optional):</label><input type="text" name="account_number" value="{acc_no}" class="inp">'
    out += f'<label style="font-size:12px;font-weight:bold;">IFSC Code (Optional):</label><input type="text" name="ifsc_code" value="{ifsc}" class="inp">'
    out += f'<input type="hidden" name="settlement_mode" value="INSTANT">'
    out += '<div style="display:flex;justify-content:flex-end;gap:8px;margin-top:10px;"><button type="button" onclick="document.getElementById(\'settModal\').style.display=\'none\'" style="background:#94a3b8;color:white;border:none;padding:7px 12px;border-radius:5px;cursor:pointer;">Cancel</button><button type="submit" style="background:#2563eb;color:white;border:none;padding:7px 14px;border-radius:5px;font-weight:bold;cursor:pointer;">Save Settings</button></div></form></div></div>'
    out += '<div id="parchiModal" class="modal"><div class="m-box"><h3 style="margin-top:0;color:#2563eb;">Parchi Data Verify Karein</h3>'
    out += f'<form action="/add-single" method="post"><label style="font-size:12px;font-weight:bold;">Customer Name:</label><input type="text" id="p_name" name="customer_name" required class="inp"><label style="font-size:12px;font-weight:bold;">WhatsApp Mobile:</label><input type="text" id="p_phone" name="phone" required class="inp"><div style="display:flex;gap:6px;"><div style="flex:1;"><label style="font-size:12px;font-weight:bold;">Bill No:</label><input type="text" id="p_inv" name="invoice_no" required class="inp"></div><div style="flex:1;"><label style="font-size:12px;font-weight:bold;">Amount (Rs):</label><input type="number" step="0.01" id="p_amt" name="amount" required class="inp"></div></div><label style="font-size:12px;font-weight:bold;">Due Date:</label><input type="date" id="p_due" name="due_date" value="{today_val}" required class="inp"><div style="display:flex;justify-content:flex-end;gap:8px;"><button type="button" onclick="document.getElementById(\'parchiModal\').style.display=\'none\'" style="background:#94a3b8;color:white;border:none;padding:7px 12px;border-radius:5px;cursor:pointer;">Cancel</button><button type="submit" style="background:#16a34a;color:white;border:none;padding:7px 14px;border-radius:5px;font-weight:bold;cursor:pointer;">Haan, Save Karein</button></div></form></div></div>'
    out += '<div id="m" class="modal"><div class="m-box"><h3 style="margin-top:0;color:#059669;">Cash Entry</h3><p id="m-info" style="font-size:13px;"></p><div style="background:#fee2e2;color:#991b1b;padding:8px;border-radius:6px;font-weight:bold;margin-bottom:10px;">Due: Rs <span id="m-due">0</span></div><form id="m-form" method="post"><label style="font-size:12px;font-weight:bold;">Cash Received:</label><input type="number" step="0.01" id="m-inp" name="paid_amount" required oninput="calc()" class="inp"><div style="background:#f1f5f9;padding:8px;border-radius:6px;margin-bottom:12px;font-size:13px;">Bacha Balance: <b id="m-rem" style="color:#dc2626;">Rs 0</b></div><input type="hidden" name="payment_mode" value="Cash"><div style="display:flex;justify-content:flex-end;gap:8px;"><button type="button" onclick="document.getElementById(\'m\').style.display=\'none\'" style="background:#94a3b8;color:white;border:none;padding:6px 12px;border-radius:4px;cursor:pointer;">Cancel</button><button type="submit" style="background:#059669;color:white;border:none;padding:6px 14px;border-radius:4px;font-weight:bold;cursor:pointer;">Save Cash</button></div></form></div></div>'
    out += '<script>var curDue=0;function filterBills(){var q=document.getElementById("billSearch").value.toLowerCase();document.querySelectorAll(".bill-row").forEach(function(r){r.style.display=r.innerText.toLowerCase().includes(q)?"":"none";});}function openCash(inv,name,due){curDue=due;document.getElementById("m-info").innerText=name+" ("+inv+")";document.getElementById("m-due").innerText=due.toLocaleString("en-IN");document.getElementById("m-inp").value=due;document.getElementById("m-form").action="/record-payment/"+inv;calc();document.getElementById("m").style.display="flex";}function calc(){var v=parseFloat(document.getElementById("m-inp").value)||0;var r=Math.max(0,curDue-v);document.getElementById("m-rem").innerText="Rs "+r.toLocaleString("en-IN");}'
    out += 'async function scanParchi(e){var file=e.target.files[0];if(!file)return;var st=document.getElementById("ocrStatus");st.innerText="Photo scan ho rahi hai, 3-5 sec rukein...";try{var res=await Tesseract.recognize(file,"eng");var txt=res.data.text||"";st.innerText="Scan complete! Verify karein.";var phoneMatch=txt.match(/(?:\\+?91[-\\s]?)?([6-9]\\d{9})/);var phone=phoneMatch?phoneMatch[1]:"";var invMatch=txt.match(/(?:inv|bill|no)[\\s.:#-]*([A-Za-z0-9-]{2,15})/i);var inv=invMatch?invMatch[1]:"BILL-"+Math.floor(100+Math.random()*900);var amtMatches=txt.match(/(?:total|amount|rs\\.?|inr)[\\s.:]*([0-9,]+(?:\\.[0-9]{1,2})?)/i);var amt="";if(amtMatches){amt=amtMatches[1].replace(/,/g,"");}else{var nums=txt.match(/\\b\\d{2,7}(?:\\.\\d{1,2})?\\b/g);if(nums){var mx=0;nums.forEach(function(n){var v=parseFloat(n);if(v>mx&&v<5000000&&String(n).length<10)mx=v;});if(mx>0)amt=String(mx);}}document.getElementById("p_inv").value=inv;document.getElementById("p_name").value="";document.getElementById("p_phone").value=phone;document.getElementById("p_amt").value=amt;document.getElementById("parchiModal").style.display="flex";}catch(err){st.innerText="Scan fail hua, saaf photo dalein.";}}</script></body></html>'
    return out


@app.post("/update-settings")
def update_settings(request: Request, wholesaler_name: str = Form(...), gstin: str = Form(""), store_address: str = Form(""), upi_id: str = Form(...), bank_name: str = Form(...), account_number: str = Form(""), ifsc_code: str = Form(""), settlement_mode: str = Form("INSTANT")):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(
        f"UPDATE settings SET wholesaler_name={ph}, gstin={ph}, store_address={ph}, upi_id={ph}, bank_name={ph}, account_number={ph}, ifsc_code={ph}, settlement_mode={ph} WHERE user_id={ph}",
        (wholesaler_name.strip(), gstin.strip(), store_address.strip(), upi_id.strip(), bank_name.strip(), account_number.strip(), ifsc_code.strip(), settlement_mode.strip(), user["id"]),
    )
    conn.commit()
    conn.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/add-single")
def add_single_invoice(request: Request, customer_name: str = Form(...), phone: str = Form(...), invoice_no: str = Form(...), amount: float = Form(...), due_date: str = Form(...)):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(f"SELECT id FROM receivables WHERE invoice_no = {ph}", (invoice_no.strip(),))
    if not cur.fetchone():
        cur.execute(
            f"INSERT INTO receivables (user_id, customer_name, phone, invoice_no, pending_amount, due_date) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph})",
            (user["id"], customer_name.strip(), norm_phone(phone), invoice_no.strip(), float(amount), due_date.strip()),
        )
        conn.commit()
    conn.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/delete-bill/{invoice_no}")
def delete_bill(request: Request, invoice_no: str):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(f"DELETE FROM receivables WHERE invoice_no = {ph} AND user_id = {ph}", (invoice_no, user["id"]))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/upload-qr/{invoice_no}")
async def upload_custom_qr(request: Request, invoice_no: str, qr_file: UploadFile = File(...)):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    ext = os.path.splitext(qr_file.filename)[1]
    name = f"qr_{invoice_no}_{int(now_ist().timestamp())}{ext}"
    contents = await qr_file.read()
    with open(os.path.join(UPLOAD_DIR, name), "wb") as f:
        f.write(contents)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(f"UPDATE receivables SET custom_qr_path = {ph} WHERE invoice_no = {ph} AND user_id = {ph}", (name, invoice_no, user["id"]))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/record-payment/{invoice_no}")
def record_payment(request: Request, invoice_no: str, paid_amount: float = Form(...), payment_mode: str = Form("Cash")):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(f"SELECT customer_name, pending_amount FROM receivables WHERE invoice_no = {ph} AND user_id = {ph}", (invoice_no, user["id"]))
    row = cur.fetchone()
    if row:
        c_name, due = row
        due_val = float(due)
        paid = min(float(paid_amount), due_val)
        rem = max(0.0, due_val - paid)
        now = now_ist().strftime("%d %b %Y, %I:%M %p")
        cur.execute(
            f"INSERT INTO payment_logs (user_id, invoice_no, customer_name, amount_paid, remaining_balance, payment_mode, paid_at) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})",
            (user["id"], invoice_no, c_name, paid, rem, payment_mode, now),
        )
        if rem <= 0.01:
            cur.execute(f"UPDATE receivables SET pending_amount = 0, status = 'PAID' WHERE invoice_no = {ph} AND user_id = {ph}", (invoice_no, user["id"]))
        else:
            cur.execute(f"UPDATE receivables SET pending_amount = {ph} WHERE invoice_no = {ph} AND user_id = {ph}", (rem, invoice_no, user["id"]))
        conn.commit()
    conn.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/upload")
async def upload_excel(request: Request, file: UploadFile = File(...)):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    contents = await file.read()
    df = pd.read_excel(io.BytesIO(contents))
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    for _, row in df.iterrows():
        inv = str(row["Invoice_No"]).strip()
        cur.execute(f"SELECT id FROM receivables WHERE invoice_no = {ph}", (inv,))
        if not cur.fetchone():
            cur.execute(
                f"INSERT INTO receivables (user_id, customer_name, phone, invoice_no, pending_amount, due_date) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph})",
                (user["id"], str(row["Customer_Name"]), norm_phone(row["Phone"]), inv, float(row["Amount"]), str(row["Due_Date"])),
            )
    conn.commit()
    conn.close()
    return HTMLResponse("<script>alert('Excel load ho gayi!'); window.location.href='/';</script>")


@app.get("/pay/{invoice_no}")
def show_payment_page(invoice_no: str):
    conn = DB.get_conn()
    cur = conn.cursor()
    ph = DB.ph()
    cur.execute(f"SELECT user_id, customer_name, pending_amount, due_date, status, custom_qr_path FROM receivables WHERE invoice_no = {ph}", (invoice_no,))
    rec = cur.fetchone()
    if not rec:
        conn.close()
        return HTMLResponse("<h3>Invoice nahi mila!</h3>", 404)
    owner_id, name, amt, due, status, qr = rec
    cur.execute(f"SELECT amount_paid, payment_mode, paid_at FROM payment_logs WHERE invoice_no = {ph} ORDER BY id DESC LIMIT 1", (invoice_no,))
    last_log = cur.fetchone()
    conn.close()

    w_name, def_upi, b_name, acc_no, ifsc, sett_mode, gstin_no, address = get_settings(owner_id)
    amt_val = float(amt)
    pay_amt_str = f"{amt_val:,.2f}"

    if status == "PAID" or amt_val <= 0.01:
        cleared_amt = f"{float(last_log[0]):,.2f}" if last_log else "0.00"
        pay_mode = last_log[1] if last_log else "Cash"
        pay_time = last_log[2] if last_log else now_ist().strftime("%d %b %Y, %I:%M %p")
        receipt_title = "TAX INVOICE RECEIPT" if gstin_no else "PAYMENT CHUKTA PARCHI"
        gst_row = f'<div style="font-size:12px;color:#475569;">GSTIN: <b>{gstin_no}</b></div>' if gstin_no else ""
        addr_row = f'<div style="font-size:12px;color:#64748b;margin-top:2px;">{address}</div>' if address else ""
        out = f"""<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1.0"><title>Parchi - #{invoice_no}</title>
        <style>body{{font-family:sans-serif;background:#f1f5f9;margin:0;padding:20px;display:flex;justify-content:center;align-items:center;min-height:90vh;}}.card{{background:white;width:100%;max-width:380px;padding:22px;border-radius:12px;box-shadow:0 4px 15px rgba(0,0,0,0.08);border:1px solid #e2e8f0;}}.badge{{background:#dcfce7;color:#15803d;padding:4px 10px;border-radius:15px;font-size:11px;font-weight:bold;display:inline-block;}}.hr{{border-top:1px dashed #cbd5e1;margin:12px 0;}}.row{{display:flex;justify-content:space-between;margin:5px 0;font-size:13px;color:#334155;}}.btn{{background:#2563eb;color:white;border:none;padding:12px;width:100%;border-radius:8px;font-weight:bold;cursor:pointer;font-size:13px;margin-top:15px;}}@media print{{body{{background:white;padding:0;}}.card{{box-shadow:none;border:1px solid #000;max-width:100%;}}.no-print{{display:none;}}}}</style></head>
        <body><div class="card"><div style="text-align:center;"><div style="font-size:19px;font-weight:bold;color:#0f172a;">{w_name}</div>{addr_row}{gst_row}<div style="margin-top:6px;"><span class="badge">✓ {receipt_title}</span></div></div>
        <div class="hr"></div><div class="row"><span>Bill No:</span><b>#{invoice_no}</b></div><div class="row"><span>Customer:</span><b>{name}</b></div><div class="row"><span>Chukta Date:</span><span>{pay_time}</span></div><div class="row"><span>Payment Mode:</span><b>{pay_mode}</b></div>
        <div class="hr"></div><div style="background:#f8fafc;padding:10px;border-radius:6px;border:1px solid #e2e8f0;"><div class="row" style="margin:0;"><span style="font-weight:bold;">Total Cleared:</span><span style="font-weight:bold;color:#16a34a;font-size:17px;">Rs {cleared_amt}</span></div></div>
        <button onclick="window.print()" class="btn no-print">Download / Print Parchi</button></div></body></html>"""
        return HTMLResponse(out)

    gst_in_bank = f"<div>GSTIN: <b>{gstin_no}</b></div>" if gstin_no else ""
    if qr and os.path.exists(os.path.join(UPLOAD_DIR, qr)):
        body_content = f'<img src="/qr-img/{qr}" width="230" style="margin:10px auto;border-radius:8px;display:block;"><p style="font-size:12px;color:#475569;">Scan with PhonePe, GPay ya Paytm</p>'
    else:
        upi = f"upi://pay?pa={def_upi}&pn={urllib.parse.quote(str(w_name))}&am={amt_val}&cu=INR&tn=Invoice_{invoice_no}"
        qr_api = f"https://api.qrserver.com/v1/create-qr-code/?size=220x220&data={urllib.parse.quote(upi)}"
        body_content = f'<img src="{qr_api}" width="200" style="margin:10px auto;border-radius:8px;display:block;"><a href="{upi}" style="display:block;background:#2563eb;color:white;text-decoration:none;padding:10px;border-radius:8px;font-weight:bold;margin:10px 0;">Pay via UPI App</a><div style="background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;padding:10px;text-align:left;font-size:12px;margin-top:12px;"><div><b>Direct Bank Transfer</b></div><div>Bank: <b>{b_name}</b></div><div>A/C: <b>{acc_no}</b></div><div>IFSC: <b>{ifsc}</b></div>{gst_in_bank}</div>'

    return HTMLResponse(f"""<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1.0"><title>Pay - {invoice_no}</title></head>
    <body style="font-family:sans-serif;background:#f3f4f6;display:flex;justify-content:center;align-items:center;min-height:100vh;margin:0;padding:15px;">
    <div style="background:white;padding:25px;border-radius:12px;text-align:center;max-width:360px;width:100%;box-shadow:0 2px 10px rgba(0,0,0,0.1);">
    <h2 style="margin:0;">{w_name}</h2><p style="color:#64748b;margin:4px 0 12px 0;">Billed to: <b>{name}</b></p>
    <div style="font-size:28px;font-weight:bold;color:#16a34a;margin-bottom:8px;">Rs {pay_amt_str}</div>
    <p style="font-size:13px;color:#475569;margin-bottom:12px;">Bill No: {invoice_no} | Due: {due}</p>{body_content}</div></body></html>""")
