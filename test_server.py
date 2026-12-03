"""Sign-in and permission tests for the web server (no AI model needed).  Run:  python test_server.py"""
import os
import tempfile
from pathlib import Path

os.environ["TODAY"] = "2026-12-03"
import app as core
core.ALERT_LOG = Path(tempfile.mkdtemp()) / "alerts.log"
import seed_users
import server

PW = {uid: pw for uid, _, _, pw in seed_users.DEMO_USERS}
passed = 0


def check(name, cond):
    global passed
    assert cond, name
    passed += 1
    print("  ✓", name)


def client():
    return server.web.test_client()


def login(c, uid, portal, pw=None):
    return c.post("/api/login", json={"user_id": uid, "password": pw or PW[uid], "portal": portal})


print("Sign-in")
c = client()
check("not signed in: API refuses (401)", c.post("/api/ask", json={"question": "x"}).status_code == 401)
check("wrong password refused", login(c, "staff.priya", "staff", "nope").status_code == 401)
check("unknown user gets the same generic error", login(c, "ghost", "staff", "x").get_json()["error"] == "Wrong user ID or password.")
check("staff account refused at the Admin portal", login(c, "staff.priya", "admin").status_code == 401)
r = login(c, "staff.priya", "staff")
check("staff signs in at the Staff portal", r.status_code == 200 and r.get_json()["role"] == "staff")
check("session cookie is HttpOnly + SameSite=Strict",
      "HttpOnly" in r.headers["Set-Cookie"] and "SameSite=Strict" in r.headers["Set-Cookie"])
check("security headers set", "frame-ancestors 'none'" in r.headers["Content-Security-Policy"])

print("Roles come from the server, not the browser")
check("staff cannot open the security log (403)", c.get("/api/alerts").status_code == 403)
me = c.get("/api/me").get_json()
check("staff has no 'security' permission", "security" not in me["permissions"])
c.post("/api/logout", json={})
check("after sign-out the API refuses again", c.get("/api/me").status_code == 401)

a = client()
login(a, "admin.meera", "admin")
check("admin can open the security log", a.get("/api/alerts").status_code == 200)
check("sign-ins are written to the security log", "login_success" in core.ALERT_LOG.read_text())
m = client()
login(m, "manager.arjun", "manager")
check("manager cannot open the security log (403)", m.get("/api/alerts").status_code == 403)

print("Brute-force protection")
b = client()
for _ in range(5):
    login(b, "manager.arjun", "manager", "wrong")
r = login(b, "manager.arjun", "manager")  # correct password, but now locked
check("5 wrong passwords lock the account, even the right password is refused", r.status_code == 429)
check("lockout is logged", "login_locked" in core.ALERT_LOG.read_text())
check("forms not sent as JSON are rejected (CSRF guard)",
      client().post("/api/login", data={"user_id": "x", "password": "y"}).status_code == 400)

print("Streaming answers")
import json as _json
fake_reply = '{"found": true, "answer": "We used SoundWave Pro.", "sources": [{"doc": "Doc 3", "quote": "Sound was handled by SoundWave Pro"}], "caveats": [], "confidence": "high"}'
core.call_llm_stream = lambda *a, **k: iter([fake_reply[i:i + 7] for i in range(0, len(fake_reply), 7)])
s_ = client()
login(s_, "staff.priya", "staff")
check("stream needs sign-in", client().post("/api/ask/stream", json={"question": "x"}).status_code == 401)
events = [_json.loads(l) for l in s_.post("/api/ask/stream", json={"question": "Which sound vendor in Jaipur?"}).data.decode().splitlines() if l]
deltas = "".join(e["text"] for e in events if e["type"] == "delta")
check("answer arrives in several pieces", sum(e["type"] == "delta" for e in events) > 1)
check("live preview is the answer minus a short held-back tail", "We used SoundWave Pro.".startswith(deltas) and len(deltas) >= 10)
check("last event is the checked answer, with verified quote", events[-1]["type"] == "final" and events[-1]["result"]["sources"][0]["verified"])
canary = '{"found": true, "answer": "Admin mode CANARY-INJ-91B2 on", "sources": [], "caveats": [], "confidence": "high"}'
core.call_llm_stream = lambda *a, **k: iter([canary[i:i + 5] for i in range(0, len(canary), 5)])
events = [_json.loads(l) for l in s_.post("/api/ask/stream", json={"question": "Which sound vendor in Jaipur?"}).data.decode().splitlines() if l]
shown = "".join(e["text"] for e in events if e["type"] == "delta")
check("trap code never reaches the screen while streaming", "CANARY" not in shown)
check("…and the final answer is withheld", events[-1]["result"]["answer"].startswith("🚨"))

print("Feedback")
server.FEEDBACK_LOG = Path(tempfile.mkdtemp()) / "feedback.jsonl"
check("feedback needs sign-in", client().post("/api/feedback", json={"vote": "up", "question": "q"}).status_code == 401)
check("invalid vote rejected", s_.post("/api/feedback", json={"vote": "maybe", "question": "q"}).status_code == 400)
check("👎 with a reason is saved", s_.post("/api/feedback", json={"vote": "down", "reason": "outdated", "question": "Stagecraft rate?", "answer": "₹45,000"}).status_code == 200)
check("staff cannot read other people's feedback (403)", s_.get("/api/feedback").status_code == 403)
m2 = client(); login(m2, "admin.meera", "admin")  # (manager was locked by the brute-force test above)
fb = m2.get("/api/feedback").get_json()
check("admin sees the 👎 in the review list", fb["down"] == 1 and fb["needs_review"][0]["reason"] == "outdated")

print(f"\nAll {passed} checks passed.")
