"""Adapters: hasher, tokens, limiter, client address, notifier contract, spreadsheet reader."""
from __future__ import annotations

import io
import time
import zipfile
from uuid import uuid4

import jwt
import pytest
from openpyxl import Workbook

from app.core.clock import FixedClock
from app.core.hasher import BcryptHasher
from app.core.notifier import ConsoleNotifier, FakeNotifier
from app.core.ratelimit import SlidingWindowLimiter
from app.core.spreadsheet import MAX_ROWS, ExcelReader
from app.core.tokens import JwtCodec
from app.domain.errors import Unauthorized, ValidationFailed
from app.middleware.limits import client_ip

SECRET = "s" * 48


# ---------------------------------------------------------------- hasher
def test_hasher_round_trip_and_wrong_password():
    h = BcryptHasher(4)
    hashed = h.hash("Correct-Horse1")
    assert h.verify("Correct-Horse1", hashed) and not h.verify("Correct-Horse2", hashed)
    assert hashed != h.hash("Correct-Horse1")                    # salted


def test_hasher_never_raises_on_bad_input():
    h = BcryptHasher(4)
    assert h.verify("x" * 100, h.hash("x" * 10)) is False         # over 72 bytes
    assert h.verify("x", "not-a-hash") is False
    h.verify_decoy("x" * 100)


def test_decoy_takes_comparable_time():
    h = BcryptHasher(6)
    hashed = h.hash("pw")
    t = time.perf_counter(); h.verify("wrong", hashed); real = time.perf_counter() - t
    t = time.perf_counter(); h.verify_decoy("wrong"); decoy = time.perf_counter() - t
    assert 0.3 < decoy / real < 3.0


# ---------------------------------------------------------------- tokens
def codec(clock=None, secret=SECRET, hours=12):
    return JwtCodec(secret, hours, clock or FixedClock())


def test_token_round_trip():
    c, uid = codec(), uuid4()
    claims = c.decode(c.issue(uid, "fp123"))
    assert claims.user_id == uid and claims.fingerprint == "fp123"


def test_token_carries_identity_only():
    c = codec()
    payload = jwt.decode(c.issue(uuid4(), "fp"), SECRET, algorithms=["HS256"], options={"verify_exp": False})
    assert set(payload) == {"sub", "pwd", "iat", "exp"}          # no role, no grants, no email


def test_expired_token_is_refused():
    clock = FixedClock()
    c = codec(clock)
    token = c.issue(uuid4(), "fp")
    clock.advance(hours=12, seconds=1)
    with pytest.raises(Unauthorized):
        c.decode(token)


def test_token_just_before_expiry_is_valid():
    clock = FixedClock()
    c = codec(clock)
    token = c.issue(uuid4(), "fp")
    clock.advance(hours=11, minutes=59)
    c.decode(token)


def test_tampered_wrong_secret_and_garbage_tokens_are_refused():
    c, other = codec(), codec(secret="z" * 48)
    token = c.issue(uuid4(), "fp")
    for bad in (token[:-2] + "xx", other.issue(uuid4(), "fp"), "", "abc", "a.b.c", token + "x"):
        with pytest.raises(Unauthorized):
            c.decode(bad)


def test_algorithm_none_is_refused():
    now = FixedClock().now().timestamp()
    unsigned = jwt.encode({"sub": str(uuid4()), "pwd": "x", "iat": now, "exp": now + 999}, key=None, algorithm="none")
    with pytest.raises(Unauthorized):
        codec().decode(unsigned)


@pytest.mark.parametrize("drop", ["sub", "exp", "iat", "pwd"])
def test_tokens_missing_a_claim_are_refused(drop):
    now = FixedClock().now().timestamp()
    payload = {"sub": str(uuid4()), "pwd": "x", "iat": now, "exp": now + 999}
    del payload[drop]
    with pytest.raises(Unauthorized):
        codec().decode(jwt.encode(payload, SECRET, algorithm="HS256"))


def test_token_without_expiry_is_refused_and_bad_subject_too():
    now = FixedClock().now().timestamp()
    with pytest.raises(Unauthorized):
        codec().decode(jwt.encode({"sub": "not-a-uuid", "pwd": "x", "iat": now, "exp": now + 99}, SECRET, algorithm="HS256"))


# ---------------------------------------------------------------- rate limiter
def test_limiter_allows_then_blocks_then_recovers():
    t = [0.0]
    lim = SlidingWindowLimiter(3, 60, now=lambda: t[0])
    assert [lim.check("a")[0] for _ in range(3)] == [True] * 3
    ok, retry = lim.check("a")
    assert not ok and 1 <= retry <= 61
    t[0] = 61
    assert lim.check("a")[0]


def test_limiter_keys_are_independent():
    lim = SlidingWindowLimiter(1, 60, now=lambda: 0.0)
    assert lim.check("a")[0] and lim.check("b")[0] and not lim.check("a")[0]


def test_limiter_memory_is_bounded():
    lim = SlidingWindowLimiter(5, 60, now=lambda: 0.0)
    for i in range(50_100):
        lim.check(f"ip{i}")
    assert len(lim._hits) < 50_001


# ---------------------------------------------------------------- client address
def scope(peer="10.0.0.9", xff=None):
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    return {"type": "http", "client": (peer, 1234), "headers": headers}


def test_no_trusted_proxy_ignores_the_header():
    assert client_ip(scope(xff="1.1.1.1"), 0) == "10.0.0.9"


def test_one_trusted_proxy_uses_the_last_entry_so_forged_ones_are_ignored():
    assert client_ip(scope(xff="6.6.6.6, 203.0.113.5"), 1) == "203.0.113.5"
    assert client_ip(scope(xff="203.0.113.5"), 1) == "203.0.113.5"


def test_two_trusted_proxies():
    assert client_ip(scope(xff="6.6.6.6, 203.0.113.5, 10.1.1.1"), 2) == "203.0.113.5"


def test_missing_or_short_header_falls_back_to_the_peer():
    assert client_ip(scope(), 1) == "10.0.0.9"
    assert client_ip(scope(xff="1.1.1.1"), 2) == "10.0.0.9"
    assert client_ip({"type": "http", "headers": []}, 1) == "unknown"


# ---------------------------------------------------------------- notifier contract
def test_fake_notifier_records_and_can_fail():
    n = FakeNotifier()
    n.send("a@b.c", "otp_login", {"code": "123456", "minutes": 10})
    assert n.last()[0] == "a@b.c"
    n.fail_next = 1
    with pytest.raises(RuntimeError):
        n.send("a@b.c", "otp_login", {})
    n.send("a@b.c", "welcome", {"username": "u", "password": "p"})
    assert len(n.sent) == 2


def test_console_notifier_renders(capsys):
    ConsoleNotifier().send("a@b.c", "otp_login", {"code": "654321", "minutes": 10})
    assert "654321" in capsys.readouterr().out


# ---------------------------------------------------------------- spreadsheet reader
def workbook(rows, header=("Employee ID", "Name", "CNIC", "Email")):
    wb = Workbook()
    ws = wb.active
    if header:
        ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_reader_maps_headers_and_skips_blank_rows():
    data = workbook([(1001, "Ayesha Raza", "42101-1234567-1", "a@b.co"), (None, None, None, None), (1002, "Bilal", "42101-1234567-2", "b@b.co")])
    rows = ExcelReader().read_rows(data)
    assert len(rows) == 2 and rows[0]["employee_no"] == 1001 and rows[0]["full_name"] == "Ayesha Raza"


def test_reader_rejects_non_excel_and_empty_input():
    for bad in (b"", b"hello world", b"%PDF-1.4 ...", b"PK not really a zip"):
        with pytest.raises(ValidationFailed):
            ExcelReader().read_rows(bad)


def test_reader_rejects_oversized_files():
    with pytest.raises(ValidationFailed):
        ExcelReader().read_rows(b"PK" + b"0" * (10 * 1024 * 1024 + 1))


def test_reader_rejects_a_zip_bomb_quickly():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"0" * (60 * 1024 * 1024))
        z.writestr("[Content_Types].xml", b"<x/>")
    start = time.perf_counter()
    with pytest.raises(ValidationFailed):
        ExcelReader().read_rows(buf.getvalue())
    assert time.perf_counter() - start < 5


def test_reader_rejects_too_many_zip_parts():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for i in range(250):
            z.writestr(f"f{i}.xml", b"x")
    with pytest.raises(ValidationFailed):
        ExcelReader().read_rows(buf.getvalue())


def test_reader_refuses_xml_entity_attacks():
    """A workbook declaring XML entities (billion laughs / external entity) must fail cleanly: 422, no expansion, no fetch."""
    good = workbook([(1, "A B", "42101-1234567-1", "a@b.co")])
    src = zipfile.ZipFile(io.BytesIO(good))
    out = io.BytesIO()
    evil = ('<?xml version="1.0"?><!DOCTYPE lol [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>')
    with zipfile.ZipFile(out, "w") as z:
        for item in src.infolist():
            z.writestr(item.filename, evil if item.filename == "xl/worksheets/sheet1.xml" else src.read(item.filename))
    start = time.perf_counter()
    with pytest.raises(ValidationFailed):
        ExcelReader().read_rows(out.getvalue())
    assert time.perf_counter() - start < 5


def test_reader_rejects_too_many_rows():
    data = workbook([(i, "N N", "42101-1234567-1", "a@b.co") for i in range(MAX_ROWS + 1)])
    with pytest.raises(ValidationFailed):
        ExcelReader().read_rows(data)


def test_reader_rejects_a_sheet_without_headings():
    wb = Workbook()
    wb.active.append([None, None])
    buf = io.BytesIO(); wb.save(buf)
    with pytest.raises(ValidationFailed):
        ExcelReader().read_rows(buf.getvalue())


def test_reader_formulas_are_read_as_values_not_evaluated():
    wb = Workbook(); ws = wb.active
    ws.append(["Employee ID", "Name"]); ws.append([1, "=1+1"])
    buf = io.BytesIO(); wb.save(buf)
    row = ExcelReader().read_rows(buf.getvalue())[0]
    assert row["full_name"] in ("=1+1", None)                    # never the computed value 2


# ---------------------------------------------------------------- SMTP adapter and container wiring
def test_smtp_notifier_uses_starttls_login_and_sends_the_rendered_message(monkeypatch):
    import smtplib

    from app.core.notifier import SmtpNotifier
    calls = []

    class StubSMTP:
        def __init__(self, host, port, timeout=None):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            calls.append(("starttls", context is not None))

        def login(self, user, password):
            calls.append(("login", user))

        def send_message(self, msg):
            calls.append(("send", msg["To"], msg["From"], msg["Subject"], msg.get_content()))

    monkeypatch.setattr(smtplib, "SMTP", StubSMTP)
    SmtpNotifier("mail.example.org", 587, "u", "p", "lounge@example.org").send("a@b.co", "otp_login", {"code": "123456", "minutes": 10})
    kinds = [c[0] for c in calls]
    assert kinds == ["connect", "starttls", "login", "send"] and calls[1][1] is True      # TLS before credentials
    assert calls[3][1:4] == ("a@b.co", "lounge@example.org", "Your Insurance Lounge sign-in code") and "123456" in calls[3][4]


def test_smtp_notifier_skips_login_without_credentials_and_does_not_log_the_recipient(monkeypatch, caplog):
    import logging
    import smtplib

    from app.core.notifier import SmtpNotifier
    seen = []

    class StubSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, context=None): seen.append("tls")
        def login(self, *a): seen.append("login")
        def send_message(self, msg): seen.append("send")

    monkeypatch.setattr(smtplib, "SMTP", StubSMTP)
    with caplog.at_level(logging.INFO):
        SmtpNotifier("h", 25, "", "", "x@y.z").send("secret.person@b.co", "welcome", {"username": "u", "password": "pw-123"})
    assert seen == ["tls", "send"]
    assert "secret.person" not in caplog.text and "pw-123" not in caplog.text


def test_container_chooses_the_notifier_from_settings():
    from app.config import Settings
    from app.container import _notifier
    from app.core.notifier import ConsoleNotifier, SmtpNotifier
    from tests.conftest import valid_env
    assert isinstance(_notifier(Settings.from_env(valid_env())), ConsoleNotifier)
    base = {k: v for k, v in valid_env().items() if k != "NOTIFIER"}
    smtp = Settings.from_env({**base, "SMTP_HOST": "m.example.org", "SMTP_FROM": "a@b.org"})
    assert isinstance(_notifier(smtp), SmtpNotifier)
