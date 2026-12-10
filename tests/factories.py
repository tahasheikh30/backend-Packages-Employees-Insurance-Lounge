"""Test data builders. Plain SQL so the tests exercise the real constraints."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID, uuid4

from app.core.crypto import BlindIndex, FieldCipher
from app.domain.privileges import (
    DIMENSION,
    EMPLOYEE_PERMISSIONS,
    STAFF_BASELINE,
    Dimension,
    Permission,
    Preset,
    expand,
    preset_grants,
)

_cipher = FieldCipher(b"k" * 32)
_bidx = BlindIndex(b"b" * 32)
_seq = itertools.count(1)


def one(conn, sql: str, params: tuple = ()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        return row[0] if row else None


def rows(conn, sql: str, params: tuple = ()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def run(conn, sql: str, params: tuple = ()) -> None:
    with conn.cursor() as cur:
        cur.execute(sql, params)


def company(conn, code: str, name: str | None = None) -> UUID:
    return one(conn, "INSERT INTO companies (code, name) VALUES (%s, %s) RETURNING id", (code, name or code.title()))


def person(conn, name: str, cnic: str | None = None) -> UUID:
    n = next(_seq)
    cnic = cnic or f"42101-{1000000 + n:07d}-1"
    digits = "".join(ch for ch in cnic if ch.isdigit())
    return one(
        conn,
        "INSERT INTO persons (full_name, email, cnic_enc, cnic_bidx, cnic_last4) VALUES (%s,%s,%s,%s,%s) RETURNING id",
        (name, f"{name.split()[0].lower()}{n}@example.com",
         _cipher.encrypt(cnic, "persons.cnic"), _bidx.compute(cnic), digits[-4:]),
    )


def employment(conn, company_id: UUID, person_id: UUID, employee_no: str, status: str = "active") -> UUID:
    return one(
        conn,
        "INSERT INTO employments (company_id, person_id, employee_no, work_email, status, joining_date)"
        " VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
        (company_id, person_id, employee_no, f"{employee_no}@{company_id}.example.com", status, date(2020, 1, 1)),
    )


def user(conn, username: str, preset: str, person_id: UUID | None = None, *, companies=(), providers=()) -> UUID:
    """An account. `preset` is 'employee' or a preset name whose grants are written (companies/providers set their scope)."""
    kind = "employee" if preset == "employee" else "staff"
    uid = one(
        conn,
        "INSERT INTO users (username, email, kind, password_hash, person_id) VALUES (%s,%s,%s,%s,%s) RETURNING id",
        (username, f"{username}@example.com", kind, "$2b$04$placeholderplaceholderplaceholderplaceholderplace", person_id),
    )
    if kind == "staff":
        give_preset(conn, uid, Preset(preset), companies, providers)
    return uid


def give(conn, user_id: UUID, grants, granted_by: UUID | None = None) -> None:
    """Write grants straight into the tables (tests setting up an account; the API is tested through the admin endpoints)."""
    for g in grants:
        run(conn, "INSERT INTO user_privileges (user_id, permission, all_targets, granted_by) VALUES (%s,%s,%s,%s)",
            (user_id, g.permission.value, g.everything, granted_by))
        column = "company_id" if DIMENSION[g.permission] is Dimension.COMPANY else "provider_id"
        for t in g.targets:
            run(conn, f"INSERT INTO user_privilege_targets (user_id, permission, {column}) VALUES (%s,%s,%s)",
                (user_id, g.permission.value, t))


def give_preset(conn, user_id: UUID, preset: Preset, companies=(), providers=()) -> None:
    give(conn, user_id, preset_grants(preset, frozenset(companies), frozenset(providers)))


def provider(conn, code: str, kind: str = "general") -> UUID:
    return one(conn, "INSERT INTO providers (code, name, kind) VALUES (%s,%s,%s) RETURNING id", (code, code.upper(), kind))


def product(conn, provider_id: UUID, code: str, category: str = "vehicle") -> UUID:
    return one(conn, "INSERT INTO products (provider_id, code, name, category) VALUES (%s,%s,%s,%s) RETURNING id",
               (provider_id, code, code.title(), category))


def plan(conn, product_id: UUID, code: str) -> UUID:
    return one(conn, "INSERT INTO plans (product_id, code, name) VALUES (%s,%s,%s) RETURNING id", (product_id, code, code.title()))


def application(conn, company_id: UUID, employment_id: UUID, plan_id: UUID, status: str = "submitted",
                gross: str = "10000.00", net: str = "8500.00") -> UUID:
    return one(
        conn,
        "INSERT INTO applications (company_id, employment_id, plan_id, status, premium_gross, discount_percent, premium_net)"
        " VALUES (%s,%s,%s,%s,%s,15,%s) RETURNING id",
        (company_id, employment_id, plan_id, status, gross, net),
    )


def policy(conn, company_id: UUID, employment_id: UUID, application_id: UUID, plan_id: UUID, provider_id: UUID,
           number: str | None = None) -> UUID:
    status = "active" if number else "pending_number"
    return one(
        conn,
        "INSERT INTO policies (company_id, employment_id, application_id, plan_id, provider_id, policy_number, status, premium_net)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,8500) RETURNING id",
        (company_id, employment_id, application_id, plan_id, provider_id, number, status),
    )


@dataclass
class Side:
    """Everything that belongs to one company in the two-company world."""
    company_id: UUID
    person_id: UUID
    employment_id: UUID
    employee_user: UUID
    hr_user: UUID
    application_id: UUID
    policy_id: UUID


@dataclass
class World:
    a: Side
    b: Side
    group_admin: UUID
    super_admin: UUID
    underwriter: UUID
    provider_id: UUID
    plan_id: UUID
    product_id: UUID
    extra: dict = field(default_factory=dict)


def build_world(conn) -> World:
    """Two companies, each with an employee, an HR user, an application and a policy."""
    prov = provider(conn, "igi-general")
    prod = product(conn, prov, "motor")
    pl = plan(conn, prod, "comprehensive")

    def side(code: str, label: str) -> Side:
        co = company(conn, code)
        pe = person(conn, f"{label} Employee")
        em = employment(conn, co, pe, f"{label}-001")
        eu = user(conn, f"emp-{code}", "employee", pe)
        hr = user(conn, f"hr-{code}", "company_hr", companies=(co,))
        ap = application(conn, co, em, pl)
        po = policy(conn, co, em, ap, pl, prov, number=f"POL-{label}-1")
        return Side(co, pe, em, eu, hr, ap, po)

    a, b = side("company-a", "Alpha"), side("company-b", "Beta")
    ga = user(conn, "group-admin", "group_admin")
    sa = user(conn, "super-admin", "super_admin")
    uw = user(conn, "underwriter", "underwriter", providers=(prov,))
    return World(a, b, ga, sa, uw, prov, pl, prod)


def holders(permission: Permission) -> set[str]:
    """Which kinds of account a freshly made preset account would hold this permission as: 'employee' and the preset names."""
    out: set[str] = set()
    if permission in EMPLOYEE_PERMISSIONS:
        out.add("employee")
    for preset in Preset:
        grants = expand(preset_grants(preset, {uuid4()} if preset is Preset.COMPANY_HR else set(),
                                      {uuid4()} if preset is Preset.UNDERWRITER else set()))
        if permission in STAFF_BASELINE or permission in grants:
            out.add(preset.value)
    return out
