"""Reads employees from SAP SuccessFactors Employee Central over the OData v2 API.

Sign-in to the API is OAuth 2.0 with a SAML bearer assertion: we sign a short assertion naming the API user with our private
key (its certificate is registered on the OAuth client in SuccessFactors) and exchange it for an access token. Nothing here
writes to SuccessFactors. Error messages never carry response bodies, tokens or keys."""

from __future__ import annotations

import base64
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx
from lxml import etree
from signxml import XMLSigner, methods  # type: ignore[attr-defined]

from app.config import SuccessFactorsSettings
from app.domain.directory import DirectoryEmployee, SkippedRecord, map_employment
from app.domain.errors import DirectoryUnavailable
from app.domain.ports import Clock

NS_A = "urn:oasis:names:tc:SAML:2.0:assertion"
GRANT = "urn:ietf:params:oauth:grant-type:saml2-bearer"
AUDIENCE = "www.successfactors.com"
EXPAND = ("personNav,personNav/personalInfoNav,personNav/emailNav,personNav/phoneNav,personNav/nationalIdNav,"
          "personNav/homeAddressNav,jobInfoNav")
PAGE_SIZE = 500
MAX_PAGES = 1000
ATTEMPTS = 3
RETRY_STATUS = {429, 502, 503, 504}
TOKEN_MARGIN = timedelta(seconds=60)
TIMEOUT = httpx.Timeout(30.0, connect=10.0)


def _stamp(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class SuccessFactorsDirectory:
    def __init__(self, cfg: SuccessFactorsSettings, clock: Clock, *, client: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._cfg, self._clock, self._sleep = cfg, clock, sleep
        self._http = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
        self._token: str | None = None
        self._token_expires: datetime = datetime.min.replace(tzinfo=UTC)

    # ------------------------------------------------------------------ the port
    def fetch_all(self) -> Iterator[DirectoryEmployee | SkippedRecord]:
        today = self._clock.now().date()
        # OData names keep their literal $ , /
        query = urlencode({"$format": "json", "$top": PAGE_SIZE, "$expand": EXPAND}, safe="$,/", quote_via=quote)
        url: str | None = f"{self._cfg.api_base_url}/odata/v2/EmpEmployment?{query}"
        for _ in range(MAX_PAGES):
            if url is None:
                return
            body = self._get(url)
            data = body.get("d") if isinstance(body, dict) else None
            results = data.get("results") if isinstance(data, dict) else None
            if not isinstance(results, list):
                raise DirectoryUnavailable("SuccessFactors answered in an unexpected format")
            for item in results:
                yield map_employment(item, today) if isinstance(item, dict) else SkippedRecord(None, "not_an_object")
            assert isinstance(data, dict)
            url = self._next(data)
        raise DirectoryUnavailable("SuccessFactors returned too many pages")

    def _next(self, data: dict[str, Any]) -> str | None:
        link = data.get("__next")
        if not link:
            return None
        base, nxt = urlsplit(self._cfg.api_base_url), urlsplit(str(link))
        if (nxt.scheme, nxt.netloc) != (base.scheme, base.netloc):
            raise DirectoryUnavailable("SuccessFactors pointed at another server; the sync was stopped")
        return str(link)

    # ------------------------------------------------------------------ requests
    def _get(self, url: str) -> Any:
        refreshed = False
        for attempt in range(1, ATTEMPTS + 1):
            try:
                resp = self._http.get(url, headers={"Authorization": f"Bearer {self._access_token()}", "Accept": "application/json"})
            except httpx.TransportError as exc:
                if attempt == ATTEMPTS:
                    raise DirectoryUnavailable("SuccessFactors could not be reached") from exc
                self._sleep(self._pause(attempt, None))
                continue
            if resp.status_code == 401 and not refreshed:
                refreshed, self._token = True, None
                continue
            if resp.status_code in RETRY_STATUS and attempt < ATTEMPTS:
                self._sleep(self._pause(attempt, resp.headers.get("Retry-After")))
                continue
            if resp.status_code != 200:
                raise DirectoryUnavailable(f"SuccessFactors answered with status {resp.status_code}")
            try:
                return resp.json()
            except ValueError as exc:
                raise DirectoryUnavailable("SuccessFactors answered in an unexpected format") from exc
        raise DirectoryUnavailable("SuccessFactors could not be read")

    @staticmethod
    def _pause(attempt: int, retry_after: str | None) -> float:
        base = float(2 ** (attempt - 1))
        try:
            asked = float(retry_after) if retry_after else 0.0
        except ValueError:
            asked = 0.0
        return min(max(base, asked), 30.0)

    # ------------------------------------------------------------------ the access token
    def _access_token(self) -> str:
        now = self._clock.now()
        if self._token is None or now >= self._token_expires - TOKEN_MARGIN:
            self._token, ttl = self._request_token(now)
            self._token_expires = now + timedelta(seconds=ttl)
        return self._token

    def _request_token(self, now: datetime) -> tuple[str, int]:
        cfg = self._cfg
        url = f"{cfg.api_base_url}/oauth/token"
        form = {"company_id": cfg.company_id, "client_id": cfg.client_id, "grant_type": GRANT,
                "assertion": base64.b64encode(self._assertion(url, now)).decode()}
        try:
            resp = self._http.post(url, data=form, headers={"Accept": "application/json"})
        except httpx.TransportError as exc:
            raise DirectoryUnavailable("SuccessFactors could not be reached") from exc
        try:
            body = resp.json() if resp.status_code == 200 else None
            assert isinstance(body, dict)
            token, ttl = str(body["access_token"]), int(body.get("expires_in", 600))
        except (ValueError, KeyError, TypeError, AttributeError, AssertionError) as exc:
            raise DirectoryUnavailable("SuccessFactors refused the integration's sign-in") from exc
        return token, max(ttl, 60)

    def _assertion(self, token_url: str, now: datetime) -> bytes:
        def q(tag: str) -> str:
            return f"{{{NS_A}}}{tag}"

        a = etree.Element(q("Assertion"), nsmap={"saml2": NS_A})
        a.set("ID", "_" + uuid.uuid4().hex)
        a.set("Version", "2.0")
        a.set("IssueInstant", _stamp(now))
        etree.SubElement(a, q("Issuer")).text = self._cfg.client_id
        sub = etree.SubElement(a, q("Subject"))
        etree.SubElement(sub, q("NameID")).text = self._cfg.api_user
        conf = etree.SubElement(sub, q("SubjectConfirmation"))
        conf.set("Method", "urn:oasis:names:tc:SAML:2.0:cm:bearer")
        data = etree.SubElement(conf, q("SubjectConfirmationData"))
        data.set("NotOnOrAfter", _stamp(now + timedelta(minutes=5)))
        data.set("Recipient", token_url)
        cond = etree.SubElement(a, q("Conditions"))
        cond.set("NotBefore", _stamp(now - timedelta(minutes=1)))
        cond.set("NotOnOrAfter", _stamp(now + timedelta(minutes=5)))
        etree.SubElement(etree.SubElement(cond, q("AudienceRestriction")), q("Audience")).text = AUDIENCE
        signer = XMLSigner(method=methods.enveloped, signature_algorithm="rsa-sha256", digest_algorithm="sha256",
                           c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#")
        signed = signer.sign(a, key=self._cfg.signing_key_pem, cert=self._cfg.signing_cert_pem, reference_uri="#" + str(a.get("ID")))
        return bytes(etree.tostring(signed))
