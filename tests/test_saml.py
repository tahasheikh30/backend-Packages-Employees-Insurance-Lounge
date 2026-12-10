"""The SAML validator: it accepts a response only when the identity provider's signature and every condition hold."""
from __future__ import annotations

import base64
import urllib.parse
import zlib
from datetime import timedelta

import pytest

from app.core.saml import Saml
from app.domain.sso import SamlRejected
from tests.saml_helpers import ACS, IDP_ENTITY, NOW, SP_ENTITY, Idp

IDP = Idp()
OTHER = Idp()


@pytest.fixture
def saml() -> Saml:
    return Saml(IDP.settings())


def read(saml: Saml, raw: str, now=NOW):
    return saml.read_response(raw, now)


def refused(saml: Saml, raw: str, now=NOW) -> str:
    with pytest.raises(SamlRejected) as exc:
        saml.read_response(raw, now)
    return exc.value.reason


# ================================================================ the good paths
@pytest.mark.parametrize("sign", ["assertion", "response", "both"])
def test_a_signed_response_is_accepted_whichever_part_the_idp_signs(saml, sign):
    who = read(saml, IDP.response(sign=sign))
    assert who.subject == "SF1001" and who.in_response_to == "_req1" and who.session_index == "sess-1"


def test_the_id_can_come_from_an_attribute_instead_of_the_name_id():
    s = Saml(IDP.settings(id_attribute="userId"))
    assert read(s, IDP.response(subject="someone@corp", attributes={"userId": "SF2002"})).subject == "SF2002"
    assert refused(s, IDP.response(subject="someone@corp", attributes={"other": "x"})) == "no_subject"


def test_a_little_clock_difference_is_tolerated(saml):
    assert read(saml, IDP.response(), NOW + timedelta(minutes=5, seconds=60)).subject == "SF1001"
    assert read(saml, IDP.response(), NOW - timedelta(minutes=1, seconds=60)).subject == "SF1001"


# ================================================================ forged or altered
def test_an_unsigned_response_is_refused(saml):
    assert refused(saml, IDP.response(sign="none")) == "unsigned"


def test_a_response_signed_by_another_key_is_refused(saml):
    assert refused(saml, OTHER.response()) == "bad_signature"
    assert refused(saml, OTHER.response(sign="response")) == "bad_signature"


@pytest.mark.parametrize("sign", ["assertion", "response"])
def test_changing_the_signed_content_breaks_the_signature(saml, sign):
    raw = IDP.response(sign=sign, tamper=lambda b: b.replace(b"SF1001", b"SF9999"))
    assert refused(saml, raw) == "bad_signature"


def test_a_second_unsigned_assertion_cannot_be_slipped_in(saml):
    raw = IDP.response(assertions=2, sign="assertion")
    assert refused(saml, raw) == "assertion_count"


def test_an_encrypted_assertion_is_not_accepted(saml):
    raw = IDP.response(sign="response", tamper=lambda b: b.replace(b"Assertion", b"EncryptedAssertion"))
    assert refused(saml, raw) in {"bad_signature", "assertion_count", "unsigned"}


@pytest.mark.parametrize("payload", [
    b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>',
    b'<!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]><r>&b;</r>',
])
def test_entities_and_doctypes_are_refused(saml, payload):
    assert refused(saml, base64.b64encode(payload).decode()) == "dtd"


@pytest.mark.parametrize("raw", ["", "not base64!!", base64.b64encode(b"<not-closed").decode(), base64.b64encode(b"<a/>").decode(),
                                 base64.b64encode(b"x" * 300_000).decode()])
def test_garbage_is_refused_without_a_crash(saml, raw):
    assert refused(saml, raw)


# ================================================================ conditions
def test_the_response_must_have_been_asked_for(saml):
    assert refused(saml, IDP.response(in_response_to="", in_response_to_assertion="")) == "no_in_response_to"


def test_a_failed_status_is_refused(saml):
    assert refused(saml, IDP.response(status="urn:oasis:names:tc:SAML:2.0:status:AuthnFailed")) == "status"


def test_the_issuer_must_be_our_identity_provider(saml):
    assert refused(saml, IDP.response(issuer="https://evil.example.com/saml")) == "issuer"


def test_the_audience_must_be_us(saml):
    assert refused(saml, IDP.response(audience="https://someone-else.example.org")) == "audience"
    assert refused(saml, IDP.response(audience="")) == "audience"


def test_the_recipient_and_destination_must_be_our_acs_url(saml):
    assert refused(saml, IDP.response(recipient="https://evil.example.com/acs")) == "recipient"
    assert refused(saml, IDP.response(sign="response", destination="https://evil.example.com/acs")) == "destination"


def test_an_expired_response_is_refused(saml):
    assert refused(saml, IDP.response(), NOW + timedelta(minutes=5, seconds=121)) == "expired"
    assert refused(saml, IDP.response(not_on_or_after=NOW - timedelta(minutes=10), confirm_not_on_or_after=NOW + timedelta(minutes=5))) == "expired"
    assert refused(saml, IDP.response(confirm_not_on_or_after=NOW - timedelta(minutes=10))) == "expired"


def test_a_response_that_is_not_valid_yet_is_refused(saml):
    assert refused(saml, IDP.response(), NOW - timedelta(minutes=1, seconds=121)) == "not_yet_valid"


def test_a_long_session_does_not_keep_an_old_response_alive(saml):
    assert refused(saml, IDP.response(), NOW + timedelta(days=1)) == "expired"


def test_an_overlong_or_empty_subject_is_refused(saml):
    assert refused(saml, IDP.response(subject="x" * 300)) == "no_subject"
    assert refused(saml, IDP.response(subject="  ")) == "no_subject"


# ================================================================ what we send and publish
def test_the_login_url_carries_a_deflated_authn_request_naming_us(saml):
    url = saml.login_url("_abc123", NOW)
    parts = urllib.parse.urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://idp.example.com/sso"
    xml = zlib.decompress(base64.b64decode(urllib.parse.parse_qs(parts.query)["SAMLRequest"][0]), -15).decode()
    assert 'ID="_abc123"' in xml and SP_ENTITY in xml and ACS in xml and "AuthnRequest" in xml


def test_the_metadata_names_our_entity_and_acs_url(saml):
    xml = saml.metadata()
    assert SP_ENTITY in xml and ACS in xml and "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" in xml and IDP_ENTITY not in xml
