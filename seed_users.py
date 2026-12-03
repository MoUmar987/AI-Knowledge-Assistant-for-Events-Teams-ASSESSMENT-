"""
Creates users.json with DEMO accounts (one per role). Passwords are stored only as salted hashes.
Run:  python seed_users.py        (the server also runs this automatically if users.json is missing)

DEMO ONLY: these test passwords are for running the prototype locally. In a real deployment users
would sign in with their company Google account (SSO) instead.
"""
import json
from pathlib import Path

from werkzeug.security import generate_password_hash

USERS_FILE = Path(__file__).parent / "users.json"

DEMO_USERS = [
    # user_id          display name           role       demo password
    ("staff.priya",    "Priya Nair",          "staff",   "Staff@Demo2026"),
    ("manager.arjun",  "Arjun Mehta",         "manager", "Manager@Demo2026"),
    ("admin.meera",    "Meera Iyer",          "admin",   "Admin@Demo2026"),
]


def seed():
    users = [{"user_id": uid, "name": name, "role": role, "password_hash": generate_password_hash(pw)}
             for uid, name, role, pw in DEMO_USERS]
    USERS_FILE.write_text(json.dumps({"users": users}, indent=2))
    return users


if __name__ == "__main__":
    for u in seed():
        print(f'created {u["user_id"]:<15} role={u["role"]}')
    print(f"saved hashed passwords to {USERS_FILE.name}")
