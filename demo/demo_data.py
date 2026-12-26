"""Delete the whole demo/ folder before going live.

Demo and UAT data for a LOCAL machine: two companies, employees, and one account per kind of staff.

Run after `alembic upgrade head` and `python -m app.seed --illustrative`, using the settings in `demo/demo.env`:
    python demo/demo_data.py

DEMO ONLY, and safe to run again: it adds whatever is missing and leaves everything else alone (a changed password stays changed).
It refuses to run unless the app uses exactly the public keys in `demo/demo.env`, and refuses a database that holds any company or
account other than its own samples, so it cannot be pointed at real data by mistake.
Every sample account has the password printed at the end.
"""
from __future__ import annotations

import base64
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.domain.privileges import Grant, Preset  # noqa: E402
from app.domain.privileges import Permission as P  # noqa: E402
from demo.demo_history import DemoHistory  # noqa: E402
from tests import factories as f  # noqa: E402

PW = "Sup3r-Secret-pw"
DEMO_KEYS = {"FIELD_ENCRYPTION_KEY": base64.b64encode(b"k" * 32).decode(), "BLIND_INDEX_KEY": base64.b64encode(b"b" * 32).decode()}
COMPANIES = {"pkg-ltd", "pkg-lanka"}
# "amna" is the old name of the sample employee taha; it is renamed on load, so it must be accepted until then.
ACCOUNTS = {"taha", "amna", "bilal", "uw.general", "uw.life", "hr.alpha", "group", "sec.desk", "root", "hr.both"}
FORMAT = '{"columns":[{"field":"employee_no"},{"field":"amount"}]}'


class NotADemoDatabase(Exception):
    pass


def ensure_demo_environment(environ: Mapping[str, str]) -> None:
    if environ.get("ENVIRONMENT") not in ("development", "test") or any(environ.get(k) != v for k, v in DEMO_KEYS.items()):
        sys.exit("Refusing to run: load the demo settings first. This script is for local demos only.")


def _check_demo_database(conn: Any) -> tuple[Any, Any]:
    others = {r[0] for r in f.rows(conn, "SELECT username FROM users")} - ACCOUNTS
    foreign = {r[0] for r in f.rows(conn, "SELECT code FROM companies")} - COMPANIES
    if others or foreign:
        raise NotADemoDatabase("This database holds records that are not demo samples, so nothing was changed.")
    gen = f.one(conn, "SELECT id FROM providers WHERE code='igi-general'")
    life = f.one(conn, "SELECT id FROM providers WHERE code='igi-life'")
    if gen is None or life is None:
        raise NotADemoDatabase("The sample catalogue is missing. Run `python -m app.seed --illustrative` first.")
    return gen, life


class _Loader:
    def __init__(self, conn: Any, hasher: Any) -> None:
        self.conn, self.hasher = conn, hasher

    def company(self, code: str, name: str):
        return f.one(self.conn, "SELECT id FROM companies WHERE code=%s", (code,)) or f.company(self.conn, code, name)

    def account(self, name: str, kind: str, person=None):
        """The new account's id, or None when it already exists (an existing account is never touched)."""
        if f.one(self.conn, "SELECT id FROM users WHERE lower(username)=%s", (name,)):
            return None
        return f.one(self.conn, "INSERT INTO users (username,email,kind,password_hash,person_id,must_change_password,sessions_valid_after) "
                                "VALUES (%s,%s,%s,%s,%s,false,now() - interval '1 second') RETURNING id",
                     (name, f"{name}@example.com", kind, self.hasher.hash(PW), person))

    def employee(self, name: str, company, employee_no: str) -> None:
        if f.one(self.conn, "SELECT id FROM users WHERE username=%s", (name,)):
            return
        # A fixed CNIC per employee number. The factory's counter restarts on every run, so on a database that already holds
        # people (the old sample "amna") a counter based CNIC collides with an existing one.
        digits = "".join(ch for ch in employee_no if ch.isdigit()).zfill(6)
        pe = f.person(self.conn, name.title() + " Khan", cnic=f"42101-9{digits}-1")
        emp = f.employment(self.conn, company, pe, employee_no)
        f.run(self.conn, "UPDATE employments SET department='Finance', grade='M2' WHERE id=%s", (emp,))
        f.run(self.conn, "UPDATE persons SET date_of_birth='1990-05-05', mobile='0300-1234567' WHERE id=%s", (pe,))
        self.account(name, "employee", pe)

    def rename_legacy_employee(self, old: str, new: str) -> None:
        """An older demo database has the sample employee under their old name. Rename that person in place (same employee
        number, requests and family), instead of adding a second person who would collide on employee number and CNIC."""
        exists = "SELECT id FROM users WHERE username=%s"
        if f.one(self.conn, exists, (new,)) or not f.one(self.conn, exists, (old,)):
            return
        f.run(self.conn, "UPDATE persons SET full_name=%s WHERE id=(SELECT person_id FROM users WHERE username=%s)",
              (new.title() + " Khan", old))
        f.run(self.conn, "UPDATE users SET username=%s, email=%s WHERE username=%s", (new, f"{new}@example.com", old))

    def drop_unused_dependent(self, owner: str, full_name: str) -> None:
        """Remove a sample family member that was removed from the sample set, unless a request already refers to them."""
        f.run(self.conn, "DELETE FROM dependents d USING users u WHERE u.username=%s AND d.person_id=u.person_id AND d.full_name=%s "
                         "AND NOT EXISTS (SELECT 1 FROM application_members m WHERE m.dependent_id=d.id) "
                         "AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.insured_dependent_id=d.id)", (owner, full_name))

    def restore_or_add_dependent(self, person_id, relation: str, full_name: str, dob: str) -> None:
        removed = f.one(self.conn, "SELECT id FROM dependents WHERE person_id=%s AND full_name=%s LIMIT 1", (person_id, full_name))
        if removed is None:
            f.run(self.conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,%s,%s,%s)",
                  (person_id, relation, full_name, dob))
        else:
            f.run(self.conn, "UPDATE dependents SET is_active=true WHERE id=%s", (removed,))

    def family(self, name: str, members) -> None:
        """Sample dependents (My family), so a plan can be bought for a family member. Added, or brought back if they were
        removed in the app (removing only hides them), when the employee has nobody listed. Any that lack an ID number
        (older demo databases) get one, because the insurer needs it for a family purchase."""
        pe = f.one(self.conn, "SELECT person_id FROM users WHERE username=%s", (name,))
        if pe is None:
            return
        if not f.one(self.conn, "SELECT count(*) FROM dependents WHERE person_id=%s AND is_active", (pe,)):
            for relation, full_name, dob in members:
                self.restore_or_add_dependent(pe, relation, full_name, dob)
        for dep_id, in f.rows(self.conn, "SELECT id FROM dependents WHERE person_id=%s AND id_number_enc IS NULL ORDER BY id", (pe,)):
            digits = f"42101{int(str(dep_id).replace("-", "")[:12], 16) % 10**7:07d}7"
            f.run(self.conn, "UPDATE dependents SET id_number_enc=%s, id_number_bidx=%s, id_number_last4=%s WHERE id=%s",
                  (f._cipher.encrypt(digits, "dependents.id_number"), f._bidx.compute(digits), digits[-4:], dep_id))

    def staff(self, name: str, preset: str, companies=(), providers=()) -> None:
        uid = self.account(name, "staff")
        if uid is not None:
            f.give_preset(self.conn, uid, Preset(preset), companies, providers)

    def hr_with_split_rights(self, a: Any, b: Any) -> None:
        """Approve deductions only for Packages Ltd, export payroll only for Packages Lanka."""
        hr = self.account("hr.both", "staff")
        if hr is None:
            return

        def g(p, *t):
            return Grant(p, False, frozenset(t))
        f.give(self.conn, hr, [g(P.EMPLOYMENT_READ, a, b), g(P.DEDUCTION_READ, a, b), g(P.DEDUCTION_APPROVE, a),
                               g(P.PAYROLL_EXPORT, b), g(P.PAYROLL_FORMAT_READ, a, b)])

    def payroll_formats(self, companies) -> None:
        for co in companies:
            f.run(self.conn, "INSERT INTO payroll_export_formats (company_id, code, name, config) SELECT %s,'std','Standard CSV',%s "
                             "WHERE NOT EXISTS (SELECT 1 FROM payroll_export_formats WHERE company_id=%s AND code='std')", (co, FORMAT, co))


def load(conn: Any, hasher: Any) -> None:
    gen, life = _check_demo_database(conn)
    ld = _Loader(conn, hasher)
    a, b = ld.company("pkg-ltd", "Packages Ltd"), ld.company("pkg-lanka", "Packages Lanka")
    ld.rename_legacy_employee("amna", "taha")
    ld.drop_unused_dependent("taha", "Zain Khan")
    ld.employee("taha", a, "E1001")
    ld.employee("bilal", b, "E2001")
    ld.family("taha", [("spouse", "Sana Khan", "1992-03-14"), ("child", "Mariam Khan", "2019-11-21")])
    ld.family("bilal", [("spouse", "Hina Khan", "1991-07-09"), ("child", "Daniyal Khan", "2018-01-30")])
    ld.staff("uw.general", "underwriter", providers=(gen,))
    ld.staff("uw.life", "underwriter", providers=(life,))
    ld.staff("hr.alpha", "company_hr", companies=(a,))
    ld.staff("group", "group_admin")
    ld.staff("sec.desk", "securities_desk")
    ld.staff("root", "super_admin")
    ld.hr_with_split_rights(a, b)
    ld.payroll_formats((a, b))
    DemoHistory(conn, datetime.now(UTC).date()).load()


def main() -> None:
    ensure_demo_environment(os.environ)
    import psycopg2

    from app.config import Settings
    from app.container import build_container

    c = build_container(Settings.from_env(os.environ))
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    try:
        with conn.cursor() as cur:
            cur.execute("SET app.access = 'all'")          # seeding writes every account's rows: see migration 0031
        try:
            load(conn, c.hasher)
        except NotADemoDatabase as exc:
            conn.rollback()
            sys.exit(str(exc))
        conn.commit()
    finally:
        conn.close()
    print("Demo data ready. Password for every account:", PW)  # noqa: T201
    print("Employees: taha (Packages Ltd, family: Sana, Mariam), bilal (Packages Lanka, family: Hina, Daniyal)")  # noqa: T201
    print("Staff: uw.general, uw.life (underwriters), hr.alpha (company HR), group (group admin), root (super admin), hr.both, "  # noqa: T201
          "sec.desk (IGI Securities desk)")


if __name__ == "__main__":
    main()
