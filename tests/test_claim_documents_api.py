"""Claim documents: PDF, JPEG and PNG only, checked by their bytes, at most 10 MB, ten to a claim, owner only."""
from __future__ import annotations

import hashlib
from uuid import uuid4

import pytest

from app.domain.claim import MAX_DOCUMENT_BYTES
from tests import factories as f
from tests.env import Env
from tests.w5 import JPEG, PDF, PNG, Claims


@pytest.fixture
def w(env: Env) -> Claims:
    return Claims(env)


def test_the_owner_attaches_a_pdf_and_gets_its_details_back_without_the_content(w):
    cid = w.filed("amna")
    r = w.upload("amna", cid, "Garage bill.pdf")
    assert r.status_code == 201
    d = r.json()
    assert d["filename"] == "Garage bill.pdf" and d["mime_type"] == "application/pdf" and d["size_bytes"] == len(PDF)
    assert d["sha256"] == hashlib.sha256(PDF).hexdigest() and d["id"] and d["created_at"] and "content" not in d
    assert w.client.get(f"/api/claims/{cid}", headers=w.tok("amna")).json()["documents"] == [d]


def test_jpeg_and_png_are_accepted_and_stored_byte_for_byte(w):
    cid = w.filed("amna")
    assert w.upload("amna", cid, "photo.jpg", JPEG, "image/jpeg").status_code == 201
    assert w.upload("amna", cid, "scan.png", PNG, "image/png").status_code == 201
    stored = {bytes(r[0]) for r in f.rows(w.conn, "SELECT content FROM claim_documents")}
    assert stored == {JPEG, PNG}
    assert f.one(w.conn, "SELECT bool_and(sha256 = encode(sha256(content),'hex') AND size_bytes = length(content)) FROM claim_documents") is True


def test_documents_are_listed_oldest_first(w):
    cid = w.filed("amna")
    w.upload("amna", cid, "one.pdf")
    w.env.clock.advance(seconds=5)
    w.upload("amna", cid, "two.png", PNG, "image/png")
    assert [d["filename"] for d in w.client.get(f"/api/claims/{cid}", headers=w.tok("amna")).json()["documents"]] == ["one.pdf", "two.png"]


@pytest.mark.parametrize("name,content,mime", [
    ("run.exe", b"MZ\x90\x00 program", "application/pdf"), ("page.html", b"<script>alert(1)</script>", "text/html"),
    ("pic.gif", b"GIF89a....", "image/gif"), ("notes.txt", b"plain words", "text/plain"), ("fake.pdf", PNG, "application/pdf"),
    ("fake.png", PDF, "image/png"), ("empty.pdf", b"", "application/pdf"), ("macro.pdf", PDF + b"/JavaScript (app.alert(1))", "application/pdf"),
    ("zip.pdf", b"PK\x03\x04 zipped", "application/pdf"), ("noheader.pdf", b"just text claiming to be a pdf", "application/pdf"),
])
def test_other_files_and_disguised_files_are_refused(w, name, content, mime):
    cid = w.filed("amna")
    r = w.upload("amna", cid, name, content, mime)
    assert r.status_code == 422 and w.count("SELECT count(*) FROM claim_documents") == 0


def test_a_file_name_cannot_carry_a_path_or_markup(w):
    cid = w.filed("amna")
    d = w.upload("amna", cid, "../../etc/<img src=x onerror=1>.pdf").json()
    assert "/" not in d["filename"] and "<" not in d["filename"] and d["filename"].endswith(".pdf")
    assert w.upload("amna", cid, "", PDF).status_code in (201, 422)


def test_exactly_ten_megabytes_is_fine_and_one_byte_more_is_not(w):
    cid = w.filed("amna")
    ok = PDF + b"0" * (MAX_DOCUMENT_BYTES - len(PDF))
    assert w.upload("amna", cid, "big.pdf", ok).status_code == 201
    assert w.upload("amna", cid, "bigger.pdf", ok + b"0").status_code in (413, 422)
    assert w.count("SELECT count(*) FROM claim_documents") == 1


def test_a_claim_holds_at_most_ten_documents(w):
    cid = w.filed("amna")
    for i in range(10):
        assert w.upload("amna", cid, f"d{i}.pdf").status_code == 201
    assert w.upload("amna", cid, "eleventh.pdf").status_code == 409 and w.count("SELECT count(*) FROM claim_documents") == 10
    other = w.filed("amna", str(f.one(w.conn, "SELECT policy_id FROM claims WHERE id=%s", (cid,))))
    assert w.upload("amna", other).status_code == 201


def test_nobody_else_can_add_to_or_probe_a_claim(w):
    cid = w.filed("amna")
    for who in ("carla", "bilal"):
        assert w.upload(who, cid).status_code == 404
    assert w.upload("amna", str(uuid4())).status_code == 404
    for who in ("hr_a", "group", "root", "uw_g"):
        assert w.upload(who, cid).status_code == 403
    assert w.count("SELECT count(*) FROM claim_documents") == 0


@pytest.mark.parametrize("status", ["intimated", "documents_requested", "under_review"])
def test_documents_can_be_added_while_the_claim_is_open(w, status):
    cid = w.filed("amna")
    f.run(w.conn, "UPDATE claims SET status=%s WHERE id=%s", (status, cid))
    assert w.upload("amna", cid).status_code == 201


@pytest.mark.parametrize("status", ["approved", "rejected", "settled", "closed"])
def test_documents_cannot_be_added_once_the_claim_is_decided(w, status):
    cid = w.filed("amna")
    f.run(w.conn, "UPDATE claims SET status=%s, settled_at=CASE WHEN %s='settled' THEN now() END WHERE id=%s", (status, status, cid))
    assert w.upload("amna", cid).status_code == 409 and w.count("SELECT count(*) FROM claim_documents") == 0


def test_a_request_without_a_file_is_a_422(w):
    cid = w.filed("amna")
    assert w.client.post(f"/api/claims/{cid}/documents", headers=w.tok("amna")).status_code == 422
    assert w.client.post(f"/api/claims/{cid}/documents", headers=w.tok("amna"), json={"file": "x"}).status_code == 422


def test_an_upload_is_audited_without_its_content_or_name(w):
    cid = w.filed("amna")
    w.upload("amna", cid, "Secret diagnosis.pdf")
    assert w.count("SELECT count(*) FROM audit_log WHERE action='claim.document_added' AND entity_id=%s", (cid,)) == 1
    assert w.count("SELECT count(*) FROM audit_log WHERE details::text ILIKE '%%diagnosis%%'") == 0


def test_removing_a_claim_row_removes_its_documents(w):
    cid = w.filed("amna")
    w.upload("amna", cid)
    f.run(w.conn, "DELETE FROM claims WHERE id=%s", (cid,))
    assert w.count("SELECT count(*) FROM claim_documents") == 0
