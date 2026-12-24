import os, re, json, uuid, hmac, hashlib, sqlite3, secrets, subprocess, shutil
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

import stripe
from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import URLSafeSerializer, BadSignature

BASE = Path(__file__).parent
DATA = Path(os.getenv("DATA_DIR", BASE / "data"))
UPLOADS = DATA / "uploads"
OUTPUTS = DATA / "outputs"
for p in (DATA, UPLOADS, OUTPUTS): p.mkdir(parents=True, exist_ok=True)

DB = DATA / "app.db"
SECRET = os.getenv("APP_SECRET", "dev-only-change-me")
COOKIE = URLSafeSerializer(SECRET, salt="vexx-session")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@example.com").strip().lower()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "change-this-now")
BASE_URL = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "500"))
stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")

app = FastAPI(title="Vexx AI Upscaler")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 240000).hex()
    return salt + "$" + digest

def verify_password(password, stored):
    try:
        salt, expected = stored.split("$", 1)
        return hmac.compare_digest(hash_password(password, salt).split("$",1)[1], expected)
    except Exception:
        return False

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
          is_admin INTEGER DEFAULT 0, used INTEGER DEFAULT 0, premium_until TEXT,
          stripe_customer TEXT, created_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS jobs(
          id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, filename TEXT NOT NULL,
          status TEXT NOT NULL, output TEXT, created_at TEXT NOT NULL, error TEXT)""")
        row = c.execute("SELECT id FROM users WHERE email=?", (ADMIN_EMAIL,)).fetchone()
        if not row:
            c.execute("INSERT INTO users(email,password_hash,is_admin,created_at) VALUES(?,?,1,?)",
                      (ADMIN_EMAIL, hash_password(ADMIN_PASSWORD), datetime.now(timezone.utc).isoformat()))
init_db()

def current_user(request):
    token = request.cookies.get("vexx_session")
    if not token: return None
    try:
        uid = COOKIE.loads(token).get("uid")
    except BadSignature:
        return None
    with db() as c:
        return c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

def is_premium(user):
    if user["is_admin"]: return True
    until = user["premium_until"]
    if not until: return False
    try: return datetime.fromisoformat(until) > datetime.now(timezone.utc)
    except Exception: return False

def page(request, message=""):
    user = current_user(request)
    if user:
        admin = bool(user["is_admin"])
        premium = is_premium(user)
        remaining = "Unbegrenzt" if admin or premium else str(max(0, 5-user["used"]))
        email = user["email"]
        status = "Admin" if admin else ("Premium" if premium else "Kostenlos")
    else:
        admin = premium = False
        remaining, email, status = "5", "", "Gast"
    html = (BASE / "static" / "index.html").read_text(encoding="utf-8")
    html = html.replace("__EMAIL__", email).replace("__STATUS__", status).replace("__REMAINING__", remaining)
    html = html.replace("__MESSAGE__", message.replace("<","&lt;").replace(">","&gt;"))
    html = html.replace("__MSG_DISPLAY__", "block" if message else "none")
    html = html.replace("__AUTH_TEXT__", "Angemeldet: " + email if user else "Melde dich an oder erstelle ein Konto.")
    html = html.replace("__LOGGED_IN__", "true" if user else "false")
    html = html.replace("__ADMIN__", "true" if admin else "false")
    html = html.replace("__PREMIUM__", "true" if premium else "false")
    return HTMLResponse(html)

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return page(request)

@app.post("/register")
def register(request: Request, email: str=Form(...), password: str=Form(...)):
    email=email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email): return page(request,"Bitte eine gültige E-Mail-Adresse eingeben.")
    if len(password)<10: return page(request,"Das Passwort muss mindestens 10 Zeichen haben.")
    try:
        with db() as c:
            c.execute("INSERT INTO users(email,password_hash,created_at) VALUES(?,?,?)",
                      (email,hash_password(password),datetime.now(timezone.utc).isoformat()))
            uid=c.execute("SELECT id FROM users WHERE email=?",(email,)).fetchone()["id"]
    except sqlite3.IntegrityError:
        return page(request,"Für diese E-Mail gibt es bereits ein Konto.")
    response=RedirectResponse("/",303)
    response.set_cookie("vexx_session",COOKIE.dumps({"uid":uid}),httponly=True,samesite="lax",secure=BASE_URL.startswith("https"))
    return response

@app.post("/login")
def login(request: Request, email: str=Form(...), password: str=Form(...)):
    with db() as c: user=c.execute("SELECT * FROM users WHERE email=?",(email.strip().lower(),)).fetchone()
    if not user or not verify_password(password,user["password_hash"]): return page(request,"E-Mail oder Passwort ist falsch.")
    response=RedirectResponse("/",303)
    response.set_cookie("vexx_session",COOKIE.dumps({"uid":user["id"]}),httponly=True,samesite="lax",secure=BASE_URL.startswith("https"))
    return response

@app.post("/logout")
def logout():
    response=RedirectResponse("/",303); response.delete_cookie("vexx_session"); return response

@app.post("/upload")
async def upload(request: Request, video: UploadFile=File(...), resolution: str=Form("4K")):
    user=current_user(request)
    if not user: return page(request,"Bitte zuerst ein Konto erstellen oder anmelden.")
    if not (user["is_admin"] or is_premium(user)) and user["used"]>=5:
        return page(request,"Deine fünf kostenlosen Videos sind aufgebraucht. Bitte Premium freischalten.")
    if resolution not in ("1080p","2K","4K"): resolution="4K"
    allowed={".mp4",".mov",".m4v",".webm"}
    ext=Path(video.filename or "").suffix.lower()
    if ext not in allowed: return page(request,"Bitte eine MP4-, MOV-, M4V- oder WebM-Datei auswählen.")
    jobid=uuid.uuid4().hex
    source=UPLOADS/f"{jobid}{ext}"
    size=0
    with source.open("wb") as f:
        while chunk:=await video.read(1024*1024):
            size+=len(chunk)
            if size>MAX_UPLOAD_MB*1024*1024:
                f.close(); source.unlink(missing_ok=True)
                return page(request,f"Datei zu groß. Maximum: {MAX_UPLOAD_MB} MB.")
            f.write(chunk)
    # Vorgang zählen, sobald ein gültiger Upload angenommen wurde.
    if not (user["is_admin"] or is_premium(user)):
        with db() as c: c.execute("UPDATE users SET used=used+1 WHERE id=?",(user["id"],))
    out=OUTPUTS/f"{jobid}.mp4"
    dims={"1080p":"1920:1080","2K":"2560:1440","4K":"3840:2160"}[resolution]
    # Prototyp: klassisches Lanczos-Upscaling, kein KI-Super-Resolution.
    try:
        cmd=["ffmpeg","-y","-i",str(source),"-vf",f"scale={dims}:force_original_aspect_ratio=decrease:flags=lanczos,pad={dims}:(ow-iw)/2:(oh-ih)/2","-c:v","libx264","-preset","veryfast","-crf","20","-c:a","aac","-movflags","+faststart",str(out)]
        subprocess.run(cmd,check=True,capture_output=True,timeout=60*60)
        with db() as c:
            c.execute("INSERT INTO jobs(id,user_id,filename,status,output,created_at) VALUES(?,?,?,?,?,?)",
                      (jobid,user["id"],video.filename,"done",str(out),datetime.now(timezone.utc).isoformat()))
        return HTMLResponse(f"""<html><meta name='viewport' content='width=device-width,initial-scale=1'><body style='font-family:system-ui;background:#0b1020;color:white;padding:28px'><h2>Verarbeitung abgeschlossen</h2><p>{resolution}-Demo-Ausgabe erstellt.</p><p><a style='color:#c4b5fd' href='/download/{jobid}'>MP4 herunterladen</a></p><p><a style='color:#c4b5fd' href='/'>Zurück zur App</a></p><small>Hinweis: Dies ist Lanczos-Skalierung, keine KI-Detailrekonstruktion.</small></body></html>""")
    except FileNotFoundError:
        return page(request,"FFmpeg ist auf dem Server nicht installiert.")
    except subprocess.TimeoutExpired:
        return page(request,"Die Verarbeitung hat das Zeitlimit überschritten.")
    except subprocess.CalledProcessError:
        return page(request,"Die Videodatei konnte nicht verarbeitet werden. Bitte eine andere Datei testen.")

@app.get("/download/{jobid}")
def download(request: Request, jobid: str):
    user=current_user(request)
    if not user: raise HTTPException(401)
    with db() as c: job=c.execute("SELECT * FROM jobs WHERE id=? AND user_id=?",(jobid,user["id"])).fetchone()
    if not job or not job["output"] or not Path(job["output"]).exists(): raise HTTPException(404)
    return FileResponse(job["output"],filename="vexx-upscaled.mp4",media_type="video/mp4")

@app.post("/create-checkout")
def create_checkout(request: Request):
    user=current_user(request)
    if not user: return RedirectResponse("/",303)
    price=os.getenv("STRIPE_PRICE_ID","")
    if not stripe.api_key or not price: return page(request,"Stripe ist noch nicht konfiguriert. Es wurde nichts abgebucht.")
    try:
        session=stripe.checkout.Session.create(mode="subscription",line_items=[{"price":price,"quantity":1}],
          success_url=BASE_URL+"/?payment=success",cancel_url=BASE_URL+"/?payment=cancel",
          customer_email=user["email"],metadata={"user_id":str(user["id"])})
        return RedirectResponse(session.url,303)
    except Exception:
        return page(request,"Stripe konnte nicht gestartet werden. Bitte Konfiguration prüfen.")

@app.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    payload=await request.body()
    secret=os.getenv("STRIPE_WEBHOOK_SECRET","")
    sig=request.headers.get("stripe-signature","")
    if not secret: raise HTTPException(400,"Webhook not configured")
    try: event=stripe.Webhook.construct_event(payload,sig,secret)
    except Exception: raise HTTPException(400,"Invalid webhook")
    obj=event["data"]["object"]
    if event["type"]=="checkout.session.completed":
        uid=obj.get("metadata",{}).get("user_id")
        if uid:
            customer=obj.get("customer")
            # Das Abo wird nach Checkout zunächst aktiviert; Statusänderungen kommen per Webhook.
            with db() as c:
                c.execute("UPDATE users SET premium_until=?,stripe_customer=? WHERE id=?",
                          (datetime.now(timezone.utc).replace(year=datetime.now(timezone.utc).year+1).isoformat(),customer,uid))
    elif event["type"]=="customer.subscription.deleted":
        customer=obj.get("customer")
        with db() as c: c.execute("UPDATE users SET premium_until=NULL WHERE stripe_customer=?",(customer,))
    elif event["type"]=="customer.subscription.updated":
        customer=obj.get("customer")
        active=obj.get("status") in ("active","trialing")
        until=datetime.fromtimestamp(obj.get("current_period_end",0),timezone.utc).isoformat() if active else None
        with db() as c: c.execute("UPDATE users SET premium_until=? WHERE stripe_customer=?",(until,customer))
    return JSONResponse({"received":True})

@app.get("/admin")
def admin(request: Request):
    user=current_user(request)
    if not user or not user["is_admin"]: raise HTTPException(403,"Admin only")
    with db() as c:
        users=c.execute("SELECT email,used,premium_until,created_at FROM users ORDER BY id DESC").fetchall()
    rows="".join(f"<tr><td>{r['email']}</td><td>{r['used']}</td><td>{r['premium_until'] or '—'}</td></tr>" for r in users)
    return HTMLResponse(f"""<html><meta name='viewport' content='width=device-width,initial-scale=1'><body style='font-family:system-ui;background:#0b1020;color:white;padding:24px'><h1>Vexx AI · Admin</h1><p>Kontenübersicht</p><table border='1' cellpadding='8'><tr><th>E-Mail</th><th>Gratisvorgänge</th><th>Premium bis</th></tr>{rows}</table><p><a href='/' style='color:#c4b5fd'>Zur App</a></p></body></html>""")
