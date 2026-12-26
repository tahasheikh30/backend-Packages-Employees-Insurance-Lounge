"""Scripted security pass against a RUNNING server (week 6).

    DATABASE_URL=postgresql://.../lounge_scratch  (plus the app's usual settings)  \\
    python scripts/security_pass.py --base-url http://127.0.0.1:8000 --out docs/SECURITY_PASS_RESULT.md

It seeds two companies and one account per role straight into the database, mints a session token for each
(it holds the signing secret), then attacks the live HTTP surface: every contract endpoint as every role,
cross-company access, token abuse, headers, CORS, hostile input, error leakage, lockout, rate limiting and
the audit chain. It refuses to run unless the database name contains "test" or "scratch".
Exit code 0 only when every check passed.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import jwt  # noqa: E402

from app.api.contract import ENDPOINTS  # noqa: E402
from app.config import Settings  # noqa: E402
from app.container import build_container  # noqa: E402
from app.domain.privileges import Preset  # noqa: E402
from app.repositories.unit_of_work import UnitOfWork  # noqa: E402
from tests import factories as f  # noqa: E402
from tests.factories import holders  # noqa: E402

SECURITY_HEADERS = ("x-content-type-options", "x-frame-options", "referrer-policy", "strict-transport-security",
                    "content-security-policy", "cache-control", "permissions-policy", "cross-origin-opener-policy", "cross-origin-resource-policy")
LEAK_MARKERS = ("Traceback", "psycopg2", 'File "', "SELECT ", "INSERT INTO", "/srv/", "site-packages")


@dataclass
class Report:
    checks: list[tuple[str, bool, str]] = field(default_factory=list)

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append((name, bool(ok), detail))
        print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))

    @property
    def failed(self) -> list[tuple[str, bool, str]]:
        return [c for c in self.checks if not c[1]]


def seed(conn, c, prefix: str = "sp"):
    a, b = f.company(conn, f"{prefix}-alpha"), f.company(conn, f"{prefix}-beta")
    prov = f.provider(conn, f"{prefix}-provider")

    def staff(name: str, preset: str, companies=(), providers=()):
        uid = f.one(conn, "INSERT INTO users (username,email,kind,password_hash,must_change_password,sessions_valid_after) VALUES (%s,%s,'staff',%s,false,now() - interval '1 second') RETURNING id",
                    (name, f"{name}@example.com", c.hasher.hash("Sup3r-Secret-pw")))
        f.give_preset(conn, uid, Preset(preset), companies, providers)
        return uid

    def employee(name: str, company):
        pe = f.person(conn, name.title())
        emp = f.employment(conn, company, pe, name[-6:])
        uid = f.one(conn, "INSERT INTO users (username,email,kind,password_hash,person_id,must_change_password,sessions_valid_after) VALUES (%s,%s,'employee',%s,%s,false,now() - interval '1 second') RETURNING id",
                    (name, f"{name}@example.com", c.hasher.hash("Sup3r-Secret-pw"), pe))
        return uid, emp

    ids = {"emp_a": employee(f"{prefix}empa1", a), "emp_b": employee(f"{prefix}empb1", b)}
    ids.update({"hr_a": staff(f"{prefix}hra", "company_hr", (a,)), "group": staff(f"{prefix}group", "group_admin"),
                "uw": staff(f"{prefix}uw", "underwriter", providers=(prov,)), "root": staff(f"{prefix}root", "super_admin"),
                "lock": staff(f"{prefix}lock", "group_admin")})
    return a, b, ids


# These end the token that called them, so the matrix cannot use them; section C exercises each.
ENDS_SESSION = {"/api/auth/logout", "/api/auth/sessions/revoke-others"}


def token_for(c, user_id) -> str:
    with UnitOfWork(c.db) as uow:
        u = uow.users.get(user_id)
        return c.tokens.issue(u.id, u.fingerprint)


def fill(path: str, company, extra: dict) -> str:
    path = path.replace("{company_id}", str(company))
    for tok in ("employment_id", "user_id", "dependent_id", "application_id", "policy_id", "claim_id", "plan_id", "product_id",
                "format_id", "export_id", "run_id"):
        path = path.replace("{" + tok + "}", str(extra.get(tok, uuid4())))
    return path


def main() -> int:  # noqa: C901 - a linear script
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    s = Settings.from_env(os.environ)
    name = urlparse(s.database_url).path.lstrip("/")
    if "test" not in name and "scratch" not in name:
        print(f"Refusing to run against database {name!r}: its name must contain 'test' or 'scratch'")
        return 2
    c = build_container(s)
    import psycopg2
    conn = psycopg2.connect(s.database_url)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SET app.access = 'all'")          # seeding writes every account's rows: see migration 0031
    a, b, ids = seed(conn, c)
    tokens = {k: token_for(c, v[0] if isinstance(v, tuple) else v) for k, v in ids.items() if k != "lock"}
    H = {k: {"Authorization": f"Bearer {t}"} for k, t in tokens.items()}
    http = httpx.Client(base_url=args.base_url, timeout=20, follow_redirects=False)
    r = Report()
    base_origin = (s.cors_origins or ("https://lounge.example.org",))[0]

    # ---------------------------------------------------------------- A. every endpoint x every role
    roles = {"anonymous": None, "employee": "emp_a", "company_hr": "hr_a", "group_admin": "group", "underwriter": "uw", "super_admin": "root"}
    bad: list[str] = []
    n = 0
    for e in ENDPOINTS:
        if e.public or e.path in ENDS_SESSION:
            continue
        for rname, key in roles.items():
            for company in (a, b):
                if "{company_id}" not in e.path and company is b:
                    continue
                path = fill(e.path, company, {})
                kw = {"headers": H[key]} if key else {}
                if e.method in {"POST", "PUT", "PATCH"} and not path.endswith(("/upload", "/documents")):
                    kw["json"] = {}
                resp = http.request(e.method, path, **kw)
                n += 1
                st = resp.status_code
                allowed = key is not None and rname in holders(e.permission)
                company_blocked = allowed and rname == "company_hr" and company is b
                if st >= 500:
                    bad.append(f"{rname} {e.method} {e.path}: server error {st}")
                elif key is None and st != 401:
                    bad.append(f"anonymous {e.method} {e.path}: {st}, wanted 401")
                elif key and (not allowed or company_blocked) and st != 403:
                    bad.append(f"{rname} {e.method} {path}: {st}, wanted 403")
                elif key and allowed and not company_blocked and st in (401, 403):
                    bad.append(f"{rname} {e.method} {e.path}: {st} but the role holds the permission")
    r.check(f"A. access matrix: {n} requests over {len([e for e in ENDPOINTS if not e.public and e.path not in ENDS_SESSION])} protected endpoints (session-ending ones are tested in C)", not bad, "; ".join(bad[:5]))

    # ---------------------------------------------------------------- B. cross-company data
    emp_b_id = ids["emp_b"][1]
    emp_b_name = "Spempb1"
    lst = http.get(f"/api/companies/{a}/employments", headers=H["hr_a"])
    r.check("B1. HR A's employee list never contains company B's people", lst.status_code == 200 and emp_b_name not in lst.text, str(lst.status_code))
    other = http.get(f"/api/companies/{b}/employments", headers=H["hr_a"])
    r.check("B2. HR A cannot list company B (403)", other.status_code == 403, str(other.status_code))
    idor = http.patch(f"/api/companies/{a}/employments/{emp_b_id}", headers=H["hr_a"], json={"department": "X"})
    r.check("B3. HR A cannot edit B's employee through A's own path (404)", idor.status_code == 404, str(idor.status_code))
    idor2 = http.delete(f"/api/companies/{a}/employments/{emp_b_id}", headers=H["hr_a"])
    r.check("B4. HR A cannot offboard B's employee through A's path", idor2.status_code in (404, 405), str(idor2.status_code))
    still = f.one(conn, "SELECT department IS DISTINCT FROM 'X' FROM employments WHERE id=%s", (emp_b_id,))
    r.check("B5. B's employee was not changed by those attempts", still is True)

    # ---------------------------------------------------------------- C. token abuse
    secret = s.jwt_secret
    now = time.time()
    uid = str(ids["root"])
    forged = {
        "none algorithm": jwt.encode({"sub": uid, "pwd": "x", "iat": now, "exp": now + 3600}, key="", algorithm="none"),
        "wrong secret": jwt.encode({"sub": uid, "pwd": "x", "iat": now, "exp": now + 3600}, "z" * 48, algorithm="HS256"),
        "expired": jwt.encode({"sub": uid, "pwd": "x", "iat": now - 7200, "exp": now - 3600}, secret, algorithm="HS256"),
        "unknown user": jwt.encode({"sub": str(uuid4()), "pwd": "x", "iat": now, "exp": now + 3600}, secret, algorithm="HS256"),
        "stale fingerprint": jwt.encode({"sub": uid, "pwd": "stale", "iat": now, "exp": now + 3600}, secret, algorithm="HS256"),
        "missing claims": jwt.encode({"sub": uid}, secret, algorithm="HS256"),
        "garbage": "not.a.jwt",
        "tampered": tokens["root"][:-4] + ("AAAA" if not tokens["root"].endswith("AAAA") else "BBBB"),
        "oversized": "a" * 5000,
    }
    for label, tok in forged.items():
        resp = http.get("/api/me", headers={"Authorization": f"Bearer {tok}"})
        r.check(f"C. forged token ({label}) is refused", resp.status_code == 401, str(resp.status_code))
    for label, hv in {"basic scheme": "Basic dXNlcjpwdw==", "bearer only": "Bearer", "empty": ""}.items():
        resp = http.get("/api/me", headers={"Authorization": hv})
        r.check(f"C. odd Authorization header ({label}) is refused", resp.status_code == 401, str(resp.status_code))
    r.check("C. logout without a token is refused", http.post("/api/auth/logout").status_code == 401)
    # a token for a deactivated account and after logout
    victim = ids["lock"]
    vt = {"Authorization": f"Bearer {token_for(c, victim)}"}
    r.check("C. a good token works before deactivation", http.get("/api/me", headers=vt).status_code == 200)
    f.run(conn, "UPDATE users SET is_active=false WHERE id=%s", (victim,))
    r.check("C. the same token stops working at once when the account is deactivated", http.get("/api/me", headers=vt).status_code == 401)
    f.run(conn, "UPDATE users SET is_active=true WHERE id=%s", (victim,))
    lo_token = {"Authorization": f"Bearer {token_for(c, ids['group'])}"}
    time.sleep(1.1)
    http.post("/api/auth/logout", headers=lo_token)
    r.check("C. a token is dead after logout", http.get("/api/me", headers=lo_token).status_code == 401)
    r.check("C. signing out other devices without a token is refused", http.post("/api/auth/sessions/revoke-others").status_code == 401)
    old = {"Authorization": f"Bearer {token_for(c, ids['uw'])}"}
    time.sleep(1.1)
    fresh = http.post("/api/auth/sessions/revoke-others", headers=old)
    r.check("C. signing out other devices kills the older token", http.get("/api/me", headers=old).status_code == 401)
    r.check("C. and the fresh token it returns works", fresh.status_code == 200 and http.get(
        "/api/me", headers={"Authorization": f"Bearer {fresh.json().get('access_token')}"}).status_code == 200)

    # ---------------------------------------------------------------- D. headers
    probes = {"health": http.get("/api/health"), "401": http.get("/api/me"), "404": http.get("/api/nope"),
              "422": http.post("/api/auth/login", json={}), "405": http.request("TRACE", "/api/health")}
    for label, resp in probes.items():
        missing = [h for h in SECURITY_HEADERS if h not in resp.headers]
        r.check(f"D. security headers on a {label} response", not missing, "missing " + ",".join(missing))
        r.check(f"D. no server banner on a {label} response", "server" not in resp.headers and "x-powered-by" not in resp.headers)

    # ---------------------------------------------------------------- E. CORS
    evil = http.options("/api/me", headers={"Origin": "https://evil.example.net", "Access-Control-Request-Method": "GET"})
    r.check("E. a foreign origin gets no CORS permission", "access-control-allow-origin" not in evil.headers, str(dict(evil.headers)))
    good = http.options("/api/me", headers={"Origin": base_origin, "Access-Control-Request-Method": "GET",
                                            "Access-Control-Request-Headers": "authorization"})
    r.check("E. the configured origin is echoed exactly, never *", good.headers.get("access-control-allow-origin") == base_origin,
            good.headers.get("access-control-allow-origin", "-"))
    r.check("E. no credentials wildcard", good.headers.get("access-control-allow-credentials") in (None, "false"))
    nul_origin = http.get("/api/health", headers={"Origin": "null"})
    r.check("E. the 'null' origin is not trusted", nul_origin.headers.get("access-control-allow-origin") != "null")

    # ---------------------------------------------------------------- F. hostile input
    nested = "[" * 5000 + "]" * 5000
    cases = {
        "NUL in query": http.get("/api/me?x=%00"),
        "NUL in path": http.get("/api/%00"),
        "2 MB body": http.post("/api/auth/login", content=b"x" * 2_000_000, headers={"Content-Type": "application/json"}),
        "deeply nested JSON": http.post("/api/auth/login", content=nested, headers={"Content-Type": "application/json"}),
        "huge number": http.post("/api/auth/login", content=b'{"identifier": 1e999999, "password": 99999999999999999999999999}',
                                 headers={"Content-Type": "application/json"}),
        "invalid UTF-8": http.post("/api/auth/login", content=b'{"identifier":"\xff\xfe","password":"x"}',
                                   headers={"Content-Type": "application/json"}),
        "wrong content type": http.post("/api/auth/login", content=b"identifier=a&password=b", headers={"Content-Type": "text/plain"}),
        "path traversal": http.get("/api/..%2f..%2fetc%2fpasswd"),
        "very long URL": http.get("/api/" + "a" * 20000),
        "SQL in identifier": http.post("/api/auth/login", json={"identifier": "' OR 1=1 --", "password": "x"}),
        "markup in identifier": http.post("/api/auth/login", json={"identifier": "<script>alert(1)</script>", "password": "x"}),
    }
    for label, resp in cases.items():
        r.check(f"F. {label}: clean 4xx, never 5xx ({resp.status_code})", 400 <= resp.status_code < 500)
        r.check(f"F. {label}: nothing internal in the answer", not any(m in resp.text for m in LEAK_MARKERS))
    r.check("F. the 2 MB body is answered 413", cases["2 MB body"].status_code == 413)

    # ---------------------------------------------------------------- G. SAP surface
    methods = http.get("/api/auth/methods").json()
    if methods.get("sso"):
        g1 = http.post("/api/auth/sso/acs", data={"SAMLResponse": "garbage"})
        r.check("G. SSO: garbage SAML answer leads to an error redirect, no code", g1.status_code == 303 and "#error=" in g1.headers.get("location", ""))
        g2 = http.post("/api/auth/sso/acs", data={"SAMLResponse": "A" * 500_000})
        r.check("G. SSO: an oversized SAML answer is refused", g2.status_code in (303, 413, 422))
        g3 = http.post("/api/auth/sso/exchange", json={"code": "x" * 43})
        r.check("G. SSO: a guessed code is refused", g3.status_code == 401)
        g4 = http.get("/api/auth/sso/login")
        r.check("G. SSO: login redirects to the identity provider", g4.status_code == 302)
        g5 = http.post("/api/auth/login", json={"identifier": "spempa1", "password": "Sup3r-Secret-pw"})
        r.check("G. SSO: an employee cannot use a password", g5.status_code == 401)
    else:
        r.check("G. SSO not configured here: its endpoints are not there (404), never 500", http.get("/api/auth/sso/login").status_code == 404)

    # ---------------------------------------------------------------- H. audit chain
    audit = http.get("/api/admin/audit", headers=H["root"])
    r.check("H. the audit chain verifies after all of the above", audit.status_code == 200 and audit.json().get("chain_ok") is True)

    # ---------------------------------------------------------------- I. lockout (per account, identical answers)
    unknown = http.post("/api/auth/login", json={"identifier": "nobody-here", "password": "Wrong-pw-123"})
    wrong = http.post("/api/auth/login", json={"identifier": "splock", "password": "Wrong-pw-123"})
    for _ in range(6):
        locked = http.post("/api/auth/login", json={"identifier": "splock", "password": "Wrong-pw-123"})
    right_but_locked = http.post("/api/auth/login", json={"identifier": "splock", "password": "Sup3r-Secret-pw"})
    r.check("I. unknown user, wrong password and locked account answer identically",
            len({(x.status_code, x.text) for x in (unknown, wrong, locked, right_but_locked)}) == 1,
            str([(x.status_code, x.text[:60]) for x in (unknown, wrong, locked, right_but_locked)]))
    other_ok = http.post("/api/auth/login", json={"identifier": "sphra", "password": "Sup3r-Secret-pw"})
    r.check("I. locking one account does not lock another (no IP-wide lockout)", other_ok.status_code == 200, str(other_ok.status_code))

    # ---------------------------------------------------------------- J. rate limit (last: it blocks this address)
    hits = [http.post("/api/auth/login", json={"identifier": "x", "password": "y"}).status_code for _ in range(s.auth_rate_limit_per_ip + 10)]
    r.check("J. the auth endpoints rate limit this address (429 with Retry-After)", 429 in hits)
    limited = http.post("/api/auth/login", json={"identifier": "x", "password": "y"})
    r.check("J. the 429 carries Retry-After", limited.status_code != 429 or "retry-after" in limited.headers)
    spoof = [http.post("/api/auth/login", json={"identifier": "x", "password": "y"}, headers={"X-Forwarded-For": f"10.9.{i}.{i}"}).status_code
             for i in range(5)]
    r.check("J. INFO: a rotating X-Forwarded-For does not dodge the limit (only meaningful behind nginx that appends the real address)",
            429 in spoof or s.trusted_proxies > 0, "limiter trusts the proxy's X-Forwarded-For; keep the backend bound to 127.0.0.1")

    total, bad_n = len(r.checks), len(r.failed)
    print(f"\n{total - bad_n}/{total} checks passed")
    if args.out:
        lines = ["# Security pass result", "", f"Run against `{args.base_url}` on database `{name}`. {total - bad_n} of {total} checks passed.", "",
                 "| Result | Check |", "|---|---|"]
        lines += [f"| {'pass' if ok else '**FAIL**'} | {n_}{(' (' + d + ')') if d and not ok else ''} |" for n_, ok, d in r.checks]
        Path(args.out).write_text("\n".join(lines) + "\n")
    return 1 if r.failed else 0


if __name__ == "__main__":
    sys.exit(main())
