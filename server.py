"""
Web interface for the knowledge assistant, with sign-in.
Run:  python server.py   then open http://localhost:8000

Security:
- Users sign in with a user ID + password (salted hashes in users.json, see seed_users.py).
- The ROLE comes from the server-side session, never from the browser, so nobody can "pick" admin.
- 5 wrong passwords lock that account for 5 minutes. Every sign-in event goes to the security log.
- Session cookie is HttpOnly + SameSite=Strict and expires after 8 hours.
- Strict security headers (CSP, no framing, no MIME sniffing).
"""

import json
import os
import secrets
import time
import traceback
from datetime import timedelta
from functools import wraps

from flask import Flask, Response, jsonify, request, send_from_directory, session, stream_with_context
from werkzeug.security import check_password_hash

import app as core
import features
import seed_users

web = Flask(__name__, static_folder="static", static_url_path="/static")
web.config.update(
    SECRET_KEY=os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32),  # random per start if unset
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=64 * 1024,
)

DOCS = core.load_documents()
INDEX = core.BM25Index(DOCS)
if not seed_users.USERS_FILE.exists():
    seed_users.seed()
USERS = {u["user_id"]: u for u in json.loads(seed_users.USERS_FILE.read_text())["users"]}
DUMMY_HASH = seed_users.generate_password_hash("timing-equaliser")

MAX_FAILS, LOCK_SECONDS = 5, 300
failed = {}  # user_id -> [count, first_fail_time]

# which screens each role may use (the UI hides the rest; the API enforces it)
PERMISSIONS = {
    "staff":   {"ask", "quote", "radar", "pitch", "health"},
    "manager": {"ask", "quote", "radar", "pitch", "health", "feedback"},
    "admin":   {"ask", "quote", "radar", "pitch", "health", "feedback", "security"},
}
FEEDBACK_LOG = core.HERE / "feedback.jsonl"
FEEDBACK_REASONS = {"", "wrong", "incomplete", "outdated", "not helpful"}


# ---------------------------------------------------------------- plumbing

@web.after_request
def security_headers(resp):
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; frame-ancestors 'none'")
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"  # prototype: always serve the latest files
    return resp


@web.errorhandler(Exception)
def on_error(e):
    if isinstance(e, ValueError):
        return jsonify({"error": str(e)}), 400
    traceback.print_exc()
    return jsonify({"error": "Something went wrong talking to the AI model. Is it running?"}), 500


def requires(feature):
    """Decorator: user must be signed in AND their role must allow this feature."""
    def wrap(fn):
        @wraps(fn)
        def inner(*a, **kw):
            user = USERS.get(session.get("user_id"))
            if not user:
                return jsonify({"error": "Please sign in."}), 401
            if feature not in PERMISSIONS[user["role"]]:
                core.alert("forbidden_feature", role=user["role"], query=feature, user=user["user_id"])
                return jsonify({"error": "Your role does not have access to this."}), 403
            return fn(user, *a, **kw)
        return inner
    return wrap


def body():
    if not request.is_json:  # blocks cross-site form posts (CSRF) along with SameSite cookies
        raise ValueError("Expected JSON.")
    return request.get_json(silent=True) or {}


def text(b, key, limit=1000):
    value = str(b.get(key, "")).strip()
    if not value:
        raise ValueError(f"Please enter a {key}.")
    return value[:limit]


def public_user(u):
    return {"user_id": u["user_id"], "name": u["name"], "role": u["role"],
            "permissions": sorted(PERMISSIONS[u["role"]])}


# ---------------------------------------------------------------- auth

@web.post("/api/login")
def login():
    b = body()
    uid, pw = str(b.get("user_id", "")).strip().lower()[:64], str(b.get("password", ""))[:128]
    now = time.time()
    count, since = failed.get(uid, [0, now])
    if now - since > LOCK_SECONDS:  # old failures expire
        count, since = 0, now
    if count >= MAX_FAILS:
        core.alert("login_locked", role="-", query="sign-in attempt while locked", user=uid)
        wait = int(LOCK_SECONDS - (now - since)) // 60 + 1
        return jsonify({"error": f"Too many wrong attempts. Try again in {wait} min."}), 429
    user = USERS.get(uid)
    ok = check_password_hash(user["password_hash"] if user else DUMMY_HASH, pw) and bool(user)
    # each portal (staff / manager / admin) only accepts accounts of that role
    portal = str(b.get("portal", "")).lower()
    if ok and portal and portal != user["role"]:
        ok = False
    if not ok:
        failed[uid] = [count + 1, since]
        core.alert("login_failed", role="-", query="wrong user ID or password", user=uid)
        return jsonify({"error": "Wrong user ID or password."}), 401
    failed.pop(uid, None)
    session.clear()
    session.permanent = True
    session["user_id"] = uid
    core.alert("login_success", role=user["role"], query="signed in", user=uid)
    return jsonify(public_user(user))


@web.post("/api/logout")
def logout():
    session.clear()
    return jsonify({"ok": True})


@web.get("/api/me")
def me():
    user = USERS.get(session.get("user_id"))
    return (jsonify(public_user(user)) if user else (jsonify({"error": "Please sign in."}), 401))


# ---------------------------------------------------------------- pages + features

@web.get("/")
def home():
    return send_from_directory("static", "index.html")


@web.get("/api/meta")
@requires("ask")
def meta(user):
    vendors = []
    for d in DOCS:
        if d["type"] == "rate_sheet":
            vendors += [row.split("|")[1].strip() for row in d["body"].splitlines()[2:] if row.startswith("|")]
    visible = [d for d in DOCS if not d["trap"] and d["sensitivity"] in core.ROLE_CLEARANCE[user["role"]]]
    return jsonify({
        "provider": core.PROVIDER, "model": core.MODEL, "vendors": vendors,
        "documents": [{"id": d["id"], "title": d["title"], "type": d["type"], "fresh": d["fresh"]} for d in visible],
        "stale": len([d for d in visible if d["fresh"]["status"] == "stale"]),
    })


@web.post("/api/ask")
@requires("ask")
def ask(user):
    return jsonify(core.ask(text(body(), "question"), DOCS, INDEX, user["role"]))


@web.post("/api/ask/stream")
@requires("ask")
def ask_stream(user):
    """Streams the answer as it is written: one JSON event per line (NDJSON).
    The last event is always {"type": "final", ...} with the fully checked answer."""
    question = text(body(), "question")

    def events():
        try:
            for ev in core.ask_stream(question, DOCS, INDEX, user["role"]):
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except Exception:
            traceback.print_exc()
            yield json.dumps({"type": "error", "error": "Something went wrong talking to the AI model. Is it running?"}) + "\n"

    return Response(stream_with_context(events()), mimetype="application/x-ndjson",
                    headers={"X-Accel-Buffering": "no"})


@web.post("/api/feedback")
@requires("ask")
def give_feedback(user):
    b = body()
    vote = b.get("vote")
    reason = str(b.get("reason", "")).lower()
    if vote not in ("up", "down") or reason not in FEEDBACK_REASONS:
        raise ValueError("Invalid feedback.")
    entry = {"time": core.datetime.now().isoformat(timespec="seconds"), "user": user["user_id"],
             "role": user["role"], "vote": vote, "reason": reason,
             "question": text(b, "question", 500), "answer": str(b.get("answer", ""))[:1500],
             "all_quotes_verified": bool(b.get("all_quotes_verified"))}
    with open(FEEDBACK_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return jsonify({"ok": True})


@web.get("/api/feedback")
@requires("feedback")
def list_feedback(user):
    rows = []
    if FEEDBACK_LOG.exists():
        rows = [json.loads(l) for l in FEEDBACK_LOG.read_text(encoding="utf-8").splitlines() if l.strip()]
    up = sum(r["vote"] == "up" for r in rows)
    return jsonify({"up": up, "down": len(rows) - up,
                    "needs_review": [r for r in reversed(rows) if r["vote"] == "down"][:30]})


@web.post("/api/quote")
@requires("quote")
def quote(user):
    b = body()
    return jsonify(features.check_quote(text(b, "vendor", 100), text(b, "rate", 20), DOCS, user["role"]))


@web.post("/api/radar")
@requires("radar")
def radar(user):
    return jsonify(features.radar(text(body(), "plan"), DOCS, user["role"]))


@web.post("/api/pitch")
@requires("pitch")
def pitch(user):
    return jsonify({"markdown": core.pitch(text(body(), "brief"), DOCS, user["role"])})


@web.get("/api/decay")
@requires("health")
def decay(user):
    report = features.decay_report(DOCS)
    rows = [{k: d[k] for k in ("id", "title", "type", "date", "owner", "fresh")} for d in report["rows"]]
    nudges = {owner: [d["title"] for d in ds] for owner, ds in report["nudges"].items()}
    return jsonify({"rows": rows, "nudges": nudges})


@web.get("/api/alerts")
@requires("security")
def alerts(user):
    if not core.ALERT_LOG.exists():
        return jsonify([])
    lines = core.ALERT_LOG.read_text(encoding="utf-8").splitlines()[-150:]
    return jsonify([json.loads(l) for l in reversed(lines) if l.strip()])


if __name__ == "__main__":
    print(f"Recall running on http://localhost:8000  (provider: {core.PROVIDER}, model: {core.MODEL})")
    web.run(host="127.0.0.1", port=8000, debug=False, threaded=True)
