"""Refuse to look secure while still using the published default passwords.

The defaults (admin1234 ...) are in the README, so anyone can try them. They are fine on your own laptop and not fine on a
server others can reach. This module lists which settings are still default; the app shows a red bar to the admin, logs a
warning, and refuses to start when TT_REQUIRE_SECURE=1 (the run scripts and docker-compose set it).
"""
from __future__ import annotations

import os

KNOWN_DEFAULTS = {
    "TT_ADMIN_PASSWORD": {"admin1234", "change-me", ""},
    "TT_TEACHER_PASSWORD": {"teacher1234", "change-me", ""},
    "TT_STUDENT_PASSWORD": {"student1234", "change-me", ""},
    "TT_SECRET": {"dev-secret-change-me", "change-me-to-a-long-random-string", "change-me", ""},
}


def insecure_defaults(env=None) -> list[str]:
    env = os.environ if env is None else env
    return [k for k, bad in KNOWN_DEFAULTS.items() if env.get(k, "") in bad]


def enforce(env=None) -> None:
    env = os.environ if env is None else env
    bad = insecure_defaults(env)
    if bad and env.get("TT_REQUIRE_SECURE") == "1":
        raise SystemExit("ไม่เริ่มระบบ: ยังใช้ค่าเริ่มต้นของ " + ", ".join(bad) +
                         " ตั้งค่าใหม่ก่อน (หรือรัน run.sh / run.bat ซึ่งสร้างค่าที่ปลอดภัยให้) เพื่อทดสอบบนเครื่องตัวเองให้เอา TT_REQUIRE_SECURE ออก")
    if bad:
        print("[เตือน] ยังใช้ค่าเริ่มต้นของ " + ", ".join(bad) + " ถ้าเปิดให้คนอื่นเข้าได้ ต้องเปลี่ยนก่อน", flush=True)


ACCOUNTS = {"admin": "TT_ADMIN_PASSWORD", "teacher": "TT_TEACHER_PASSWORD", "student": "TT_STUDENT_PASSWORD"}


def default_accounts(env=None) -> dict:
    """{role: password} for the accounts still using the exact published default (<role>1234). Only these are shown on the
    login page (a laptop demo); once a real password is set nothing is shown, and a changed value is never echoed."""
    env = os.environ if env is None else env
    return {role: f"{role}1234" for role, key in ACCOUNTS.items() if env.get(key, f"{role}1234") == f"{role}1234"}
