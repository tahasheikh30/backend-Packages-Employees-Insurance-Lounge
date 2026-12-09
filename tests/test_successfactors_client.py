"""The SuccessFactors adapter: OAuth with a signed SAML bearer assertion, OData paging, retries, and refusing to leak credentials."""
from __future__ import annotations

import base64
import urllib.parse
from datetime import UTC, datetime

import httpx
import pytest
from lxml import etree
from signxml import XMLVerifier

from app.config import SuccessFactorsSettings
from app.core.clock import FixedClock
from app.core.successfactors import SuccessFactorsDirectory
from app.domain.directory import DirectoryEmployee, SkippedRecord
from app.domain.errors import DirectoryUnavailable
from tests.saml_helpers import Idp
from tests.sf_samples import entity, page

KEY = Idp()
BASE = "https://api.successfactors.example"
CFG = SuccessFactorsSettings(api_base_url=BASE, company_id="ACME", client_id="client-123", api_user="apiuser",
                             signing_key_pem=KEY.key_pem, signing_cert_pem=KEY.cert_pem)
TOKEN = {"access_token": "tok-1", "token_type": "Bearer", "expires_in": 3600}


class Server:
    """A scripted SuccessFactors: records every request and answers from a queue of handlers."""

    def __init__(self, *answers) -> None:
        self.requests: list[httpx.Request] = []
        self.answers = list(answers)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json=TOKEN)
        answer = self.answers.pop(0) if self.answers else page([])
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def api(self):
        return [r for r in self.requests if r.url.path != "/oauth/token"]

    def tokens(self):
        return [r for r in self.requests if r.url.path == "/oauth/token"]


def directory(server: Server, sleeps: list[float] | None = None) -> SuccessFactorsDirectory:
    clock = FixedClock()
    return SuccessFactorsDirectory(CFG, clock, client=httpx.Client(transport=httpx.MockTransport(server)),
                                   sleep=(sleeps.append if sleeps is not None else (lambda _: None)))


def fetched(server: Server, **kw):
    return list(directory(server, **kw).fetch_all())


# ================================================================ authentication
def test_the_token_request_carries_a_signed_saml_bearer_assertion():
    s = Server(page([entity()]))
    fetched(s)
    form = urllib.parse.parse_qs(s.tokens()[0].content.decode())
    assert form["company_id"] == ["ACME"] and form["client_id"] == ["client-123"]
    assert form["grant_type"] == ["urn:oasis:names:tc:SAML:2.0:grant-type:saml2-bearer"] or form["grant_type"] == ["urn:ietf:params:oauth:grant-type:saml2-bearer"]
    xml = base64.b64decode(form["assertion"][0])
    signed = XMLVerifier().verify(xml, x509_cert=KEY.cert_pem, expect_references=1).signed_xml
    text = etree.tostring(signed).decode()
    assert "apiuser" in text and "www.successfactors.com" in text and f"{BASE}/oauth/token" in text and "client-123" in text


def test_the_assertion_is_short_lived_and_the_api_call_uses_the_bearer_token():
    s = Server(page([entity()]))
    fetched(s)
    assert s.api()[0].headers["authorization"] == "Bearer tok-1" and s.api()[0].headers["accept"] == "application/json"
    xml = base64.b64decode(urllib.parse.parse_qs(s.tokens()[0].content.decode())["assertion"][0]).decode()
    assert "NotOnOrAfter" in xml


def test_one_token_serves_every_page():
    nxt = f"{BASE}/odata/v2/EmpEmployment?$skiptoken=2"
    s = Server(page([entity("SF1")], nxt), page([entity("SF2")]))
    assert [e.sf_user_id for e in fetched(s)] == ["SF1", "SF2"] and len(s.tokens()) == 1 and len(s.api()) == 2


def test_an_expired_token_is_replaced():
    clock = FixedClock()
    s = Server(page([entity("SF1")]), page([entity("SF2")]))
    d = SuccessFactorsDirectory(CFG, clock, client=httpx.Client(transport=httpx.MockTransport(s)), sleep=lambda _: None)
    list(d.fetch_all())
    clock.advance(seconds=3600)
    list(d.fetch_all())
    assert len(s.tokens()) == 2


def test_a_rejected_token_is_refreshed_once_then_given_up():
    s = Server(httpx.Response(401), page([entity()]))
    assert len(fetched(s)) == 1 and len(s.tokens()) == 2
    s2 = Server(httpx.Response(401), httpx.Response(401))
    with pytest.raises(DirectoryUnavailable):
        fetched(s2)


def test_a_failed_token_request_is_an_error_without_the_response_body():
    def handler(request):
        return httpx.Response(400, json={"error": "invalid_client", "secret_hint": "leaky-detail"})
    d = SuccessFactorsDirectory(CFG, FixedClock(), client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda _: None)
    with pytest.raises(DirectoryUnavailable) as exc:
        list(d.fetch_all())
    assert "leaky-detail" not in str(exc.value) and "invalid_client" not in str(exc.value)


# ================================================================ reading
def test_the_request_asks_for_the_person_job_email_phone_and_national_id():
    s = Server(page([]))
    fetched(s)
    url = str(s.api()[0].url)
    assert url.startswith(f"{BASE}/odata/v2/EmpEmployment?") and "$format=json" in url and "$top=" in url
    for nav in ("personNav", "personalInfoNav", "emailNav", "phoneNav", "nationalIdNav", "jobInfoNav"):
        assert nav in urllib.parse.unquote(url)


def test_records_are_mapped_and_unreadable_ones_are_reported_not_fatal():
    s = Server(page([entity("SF1"), {"endDate": None}, entity("SF3", end=(2020, 1, 1))]))
    got = fetched(s)
    assert isinstance(got[0], DirectoryEmployee) and got[0].full_name == "Amna Raza"
    assert got[1] == SkippedRecord(None, "missing_user_id")
    assert isinstance(got[2], DirectoryEmployee) and got[2].is_active is False


def test_an_empty_directory_is_an_empty_list():
    assert fetched(Server(page([]))) == []


def test_the_next_link_must_stay_on_the_same_host_and_gets_no_credentials():
    s = Server(page([entity("SF1")], "https://evil.example.com/steal?x=1"))
    with pytest.raises(DirectoryUnavailable):
        fetched(s)
    assert all(r.url.host == "api.successfactors.example" for r in s.requests)


def test_a_runaway_chain_of_pages_is_stopped():
    nxt = f"{BASE}/odata/v2/EmpEmployment?$skiptoken=x"
    s = Server(*[page([entity(f"SF{i}")], nxt) for i in range(5000)])
    with pytest.raises(DirectoryUnavailable):
        fetched(s)


# ================================================================ failure handling
def test_a_busy_server_is_retried_with_a_growing_pause():
    sleeps: list[float] = []
    s = Server(httpx.Response(503), httpx.Response(429, headers={"Retry-After": "1"}), page([entity()]))
    assert len(fetched(s, sleeps=sleeps)) == 1
    assert len(sleeps) == 2 and sleeps[1] >= sleeps[0] > 0


def test_it_gives_up_after_three_attempts():
    s = Server(httpx.Response(503), httpx.Response(503), httpx.Response(503), page([entity()]))
    with pytest.raises(DirectoryUnavailable):
        fetched(s)
    assert len(s.api()) == 3


def test_a_client_error_is_not_retried():
    s = Server(httpx.Response(400), page([entity()]))
    with pytest.raises(DirectoryUnavailable):
        fetched(s)
    assert len(s.api()) == 1


def test_a_network_failure_is_retried_and_then_reported():
    s = Server(httpx.ConnectError("boom"), page([entity()]))
    assert len(fetched(s)) == 1
    with pytest.raises(DirectoryUnavailable):
        fetched(Server(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow")))


@pytest.mark.parametrize("answer", [httpx.Response(200, content=b"<html>not json</html>"), httpx.Response(200, json={"unexpected": 1}),
                                    httpx.Response(200, json={"d": {"results": "nope"}}), httpx.Response(200, json=[1, 2])])
def test_an_answer_of_the_wrong_shape_is_an_error(answer):
    with pytest.raises(DirectoryUnavailable):
        fetched(Server(answer))


def test_errors_never_contain_the_keys_or_tokens():
    with pytest.raises(DirectoryUnavailable) as exc:
        fetched(Server(httpx.Response(500), httpx.Response(500), httpx.Response(500)))
    text = str(exc.value)
    assert "tok-1" not in text and "PRIVATE KEY" not in text and "client-123" not in text and datetime.now(UTC).year > 2000
