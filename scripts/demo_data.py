"""Demo and UAT data for a LOCAL machine: two companies, employees, and one account per kind of staff.

Run once after `alembic upgrade head` and `python -m app.seed --illustrative`, using the settings in `.env.demo`:
    python scripts/demo_data.py

DEMO ONLY. The sample records are written with the fixed keys in `.env.demo`, so this refuses to run unless the app is using exactly
those keys. Never point it at a real database. Every account has the password printed at the end.
"""
import base64
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DEMO_KEYS = {"FIELD_ENCRYPTION_KEY": base64.b64encode(b"k" * 32).decode(), "BLIND_INDEX_KEY": base64.b64encode(b"b" * 32).decode()}
if os.environ.get("ENVIRONMENT") not in ("development", "test") or any(os.environ.get(k) != v for k, v in DEMO_KEYS.items()):
    sys.exit("Refusing to run: load the demo settings first (`set -a; . ./.env.demo; set +a`). This script is for local demos only.")

import psycopg2
from app.config import Settings
from app.container import build_container
from tests import factories as f
from app.domain.privileges import Preset, Permission as P, Grant

c = build_container(Settings.from_env(os.environ))
conn = psycopg2.connect(os.environ["DATABASE_URL"]); conn.autocommit = True
PW = "Sup3r-Secret-pw"
a = f.company(conn, "pkg-ltd", "Packages Ltd"); b = f.company(conn, "pkg-lanka", "Packages Lanka")
gen = f.one(conn, "SELECT id FROM providers WHERE code='igi-general'"); life = f.one(conn, "SELECT id FROM providers WHERE code='igi-life'")

def account(name, kind, email, person=None):
    return f.one(conn, "INSERT INTO users (username,email,kind,password_hash,person_id,must_change_password,sessions_valid_after) VALUES (%s,%s,%s,%s,%s,false,now() - interval '1 second') RETURNING id",
                 (name, email, kind, c.hasher.hash(PW), person))
for name, co, no in (("amna", a, "E1001"), ("bilal", b, "E2001")):
    pe = f.person(conn, name.title() + " Khan"); emp = f.employment(conn, co, pe, no)
    f.run(conn, "UPDATE employments SET department='Finance', grade='M2' WHERE id=%s", (emp,))
    f.run(conn, "UPDATE persons SET date_of_birth='1990-05-05', mobile='0300-1234567' WHERE id=%s", (pe,))
    account(name, "employee", f"{name}@example.com", pe)

def staff(name, preset, companies=(), providers=()):
    uid = account(name, "staff", f"{name}@example.com")
    f.give_preset(conn, uid, Preset(preset), companies, providers)
    return uid
staff("uw.general", "underwriter", providers=(gen,))
staff("uw.life", "underwriter", providers=(life,))
staff("hr.alpha", "company_hr", companies=(a,))
staff("group", "group_admin")
staff("sec.desk", "securities_desk")
staff("root", "super_admin")
# HR with different rights per company: approve deductions only for Packages Ltd, export payroll only for Packages Lanka
hr = account("hr.both", "staff", "hr.both@example.com")
G = lambda p, *t: Grant(p, False, frozenset(t))
f.give(conn, hr, [G(P.EMPLOYMENT_READ, a, b), G(P.DEDUCTION_READ, a, b), G(P.DEDUCTION_APPROVE, a), G(P.PAYROLL_EXPORT, b), G(P.PAYROLL_FORMAT_READ, a, b)])
f.run(conn, "INSERT INTO payroll_export_formats (company_id, code, name, config) VALUES (%s,'std','Standard CSV',%s)", (a, '{"columns":[{"field":"employee_no"},{"field":"amount"}]}'))
f.run(conn, "INSERT INTO payroll_export_formats (company_id, code, name, config) VALUES (%s,'std','Standard CSV',%s)", (b, '{"columns":[{"field":"employee_no"},{"field":"amount"}]}'))
print("Demo data ready. Password for every account:", PW)
print("Employees: amna (Packages Ltd), bilal (Packages Lanka)")
print("Staff: uw.general, uw.life (underwriters), hr.alpha (company HR), group (group admin), root (super admin), hr.both, sec.desk (IGI Securities desk)")
