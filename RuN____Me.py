# web.py
import asyncio, json, os, re, sys, threading, time, hashlib, signal, traceback
from pathlib import Path
from flask import Flask, request, jsonify, session, redirect, render_template, url_for
from runner import AccountBot

BASE          = Path(__file__).parent
TEMPLATES     = BASE / "templates"
USERS_FILE    = BASE / "users.json"
ACCOUNTS_FILE = BASE / "accounts.json"
STATE_FILE    = BASE / "state.json"

_USERS_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "ffbot-" + hashlib.sha256(str(BASE).encode()).hexdigest()[:32])

@app.errorhandler(404)
def not_found(e):
    return "", 404


@app.errorhandler(Exception)
def _err(e):
    from werkzeug.exceptions import HTTPException

    if isinstance(e, HTTPException):
        return e

    tb = traceback.format_exc()
    print("\n[500]", tb, file=sys.stderr, flush=True)
    return f"<pre style='color:red'>{tb}</pre>", 500

_loop = None
def get_loop():
    global _loop
    if _loop is None:
        _loop = asyncio.new_event_loop()
        threading.Thread(target=_loop.run_forever, daemon=True).start()
    return _loop

def load_users():
    with _USERS_LOCK:
        if not USERS_FILE.exists(): return {}
        try: return json.loads(USERS_FILE.read_text())
        except Exception: return {}

def save_users(u):
    with _USERS_LOCK: USERS_FILE.write_text(json.dumps(u, indent=2))

def hash_pw(p): return hashlib.sha256(p.encode()).hexdigest()

def load_accounts():
    if not ACCOUNTS_FILE.exists(): return []
    try: data = json.loads(ACCOUNTS_FILE.read_text())
    except Exception: return []
    if isinstance(data, dict):
        return [{"uid": str(k), "password": str(v)} for k, v in data.items()]
    if isinstance(data, list):
        return [{"uid": str(a["uid"]), "password": str(a["password"])} for a in data if isinstance(a, dict) and "uid" in a and "password" in a]
    return []

def load_state():
    with _STATE_LOCK:
        if not STATE_FILE.exists(): return {}
        try: return json.loads(STATE_FILE.read_text())
        except Exception: return {}

def save_state(s):
    with _STATE_LOCK: STATE_FILE.write_text(json.dumps(s, indent=2))

class SharedCounter:
    def __init__(self, manager, lock):
        self.manager = manager
        self.lock = lock
        self.total = manager.total_matches
        self.target = manager.target

    async def increment(self):
        async with self.lock:
            self.total += 1
            self.manager.total_matches = self.total
            self.manager._on_join()

class BotManager:
    def __init__(self):
        self.bots = {}
        self.tasks = []
        self.map_code = ""
        self.target = 1000
        self.total_matches = 0
        self.running = False
        self.logs = []
        self.lock = threading.Lock()

    def log(self, msg):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        with self.lock:
            self.logs.append(line)
            if len(self.logs) > 400: self.logs = self.logs[-400:]
        print(line, flush=True)

    def _on_join(self):
        with self.lock:
            st = load_state()
            st["total_matches"] = self.total_matches
            save_state(st)
            done = self.total_matches >= self.target
        if done and self.running:
            self.running = False
            self.log("🎉 ALL MATCHES COMPLETED!")

    def status(self):
        with self.lock:
            accounts = [{"uid": b.uid, "status": b.status, "live_sessions": b.live_sessions} for b in self.bots.values()]
            return {
                "running": self.running,
                "map_code": self.map_code,
                "target": self.target,
                "total_done": self.total_matches,
                "accounts": accounts,
                "logs": self.logs[-80:],
            }

    def start(self, map_code, target=1000):
        with self.lock:
            if self.running: return {"ok": False, "error": "Already running"}
            accounts = load_accounts()
            if not accounts: return {"ok": False, "error": "accounts.json is empty"}
            if len(map_code) != 36: return {"ok": False, "error": "Map code must be 36 chars"}

            self.map_code = map_code
            self.target = target
            self.running = True
            self.bots = {}
            
            st = load_state()
            self.total_matches = st.get("total_matches", 0)
            if self.total_matches >= target:
                return {"ok": False, "error": "Target already reached. Reset first."}

        loop = get_loop()
        asyncio.run_coroutine_threadsafe(self._start_async(accounts, map_code, target), loop)
        self.log(f"START · {len(accounts)} account(s) · GLOBAL target={target}")
        return {"ok": True}

    async def _start_async(self, accounts, map_code, target):
        self.shared = SharedCounter(self, asyncio.Lock())
        for acc in accounts:
            uid, pw = str(acc["uid"]), acc["password"]
            bot = AccountBot(uid, pw, map_code, target=target, on_log=self.log)
            self.bots[uid] = bot
            self.tasks.append(asyncio.create_task(bot.run(self.shared)))

    def stop(self):
        with self.lock:
            if not self.running: return {"ok": False, "error": "Not running"}
            for bot in self.bots.values(): bot.stop()
            self.running = False
        self.log("STOP requested")
        return {"ok": True}

    def reset(self):
        with self.lock:
            if self.running: return {"ok": False, "error": "Stop first"}
            self.bots = {}
            self.tasks = []
            self.total_matches = 0
        save_state({})
        self.log("state reset")
        return {"ok": True}

manager = BotManager()

@app.route("/")
def index():
    if "user" in session: return redirect(url_for("dashboard"))
    return render_template("landing.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if "user" in session: return redirect(url_for("dashboard"))
    if request.method == "POST":
        u = (request.form.get("username") or "").strip()
        p = request.form.get("password") or ""
        users = load_users()
        if u in users and users[u] == hash_pw(p):
            session["user"] = u
            return redirect(url_for("dashboard"))
        return render_template("login.html", error="Invalid username or password")
    return render_template("login.html")

@app.route("/register", methods=["GET", "POST"])
def register():
    if "user" in session: return redirect(url_for("dashboard"))
    if request.method == "POST":
        u = (request.form.get("username") or "").strip()
        p = request.form.get("password") or ""
        if not u or not p: return render_template("register.html", error="Both fields required")
        if len(p) < 4: return render_template("register.html", error="Password too short")
        users = load_users()
        if u in users: return render_template("register.html", error="Username taken")
        users[u] = hash_pw(p)
        save_users(users)
        session["user"] = u
        return redirect(url_for("dashboard"))
    return render_template("register.html")
@app.route("/favicon.ico")
def favicon():
    return "", 204
@app.route("/logout")
def logout():
    session.pop("user", None)
    return redirect(url_for("index"))

@app.route("/dashboard")
def dashboard():
    if "user" not in session: return redirect(url_for("login"))
    return render_template("dashboard.html", username=session["user"])

@app.route("/api/status")
def api_status():
    if "user" not in session: return jsonify({"error": "unauthorized"}), 401
    return jsonify(manager.status())

@app.route("/api/start", methods=["POST"])
def api_start():
    if "user" not in session: return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    map_code = re.sub(r"(?i)^#?FREEFIRE", "", (data.get("map_code") or "").strip()).split("/")[0].strip()
    try: target = int(data.get("target", 1000))
    except: target = 1000
    return jsonify(manager.start(map_code, target))

@app.route("/api/stop", methods=["POST"])
def api_stop():
    if "user" not in session: return jsonify({"error": "unauthorized"}), 401
    return jsonify(manager.stop())

@app.route("/api/reset", methods=["POST"])
def api_reset():
    if "user" not in session: return jsonify({"error": "unauthorized"}), 401
    return jsonify(manager.reset())

if __name__ == "__main__":
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
    app.run(host="0.0.0.0", port=5000, threaded=True)