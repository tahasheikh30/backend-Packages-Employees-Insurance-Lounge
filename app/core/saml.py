"""SAML 2.0 service-provider side: build the login request, and accept the identity provider's answer only when its signature
and every condition hold. Written for the one flow we use: SP-initiated, HTTP-Redirect out, HTTP-POST back, signed assertion
or signed response, no encryption.

Nothing is trusted until it comes out of signature verification: every claim is read from the element the signature covers,
exactly one assertion is allowed, and DTDs and entities are refused before the XML is parsed."""

from __future__ import annotations

import base64
import binascii
import copy
import re
import urllib.parse
import zlib
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.exceptions import InvalidSignature as CryptoInvalidSignature
from lxml import etree
from signxml import XMLVerifier  # type: ignore[attr-defined]
from signxml.exceptions import SignXMLException

from app.config import SamlSettings
from app.domain.sso import SamlIdentity, SamlRejected

NS_P = "urn:oasis:names:tc:SAML:2.0:protocol"
NS_A = "urn:oasis:names:tc:SAML:2.0:assertion"
NS_DS = "http://www.w3.org/2000/09/xmldsig#"
NS_MD = "urn:oasis:names:tc:SAML:2.0:metadata"
SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
POST_BINDING = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
MAX_RESPONSE_BYTES = 256 * 1024
MAX_SUBJECT = 256
_DTD = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


def _q(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


def _parse_time(value: str | None, reason: str) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise SamlRejected(reason) from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class Saml:
    def __init__(self, settings: SamlSettings) -> None:
        self._cfg = settings
        self._skew = timedelta(seconds=settings.clock_skew_seconds)

    # ------------------------------------------------------------------ going out
    def login_url(self, request_id: str, now: datetime) -> str:
        cfg = self._cfg
        req = etree.Element(_q(NS_P, "AuthnRequest"), nsmap={"samlp": NS_P, "saml": NS_A})
        req.set("ID", request_id)
        req.set("Version", "2.0")
        req.set("IssueInstant", now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
        req.set("Destination", cfg.idp_sso_url)
        req.set("ProtocolBinding", POST_BINDING)
        req.set("AssertionConsumerServiceURL", cfg.acs_url)
        etree.SubElement(req, _q(NS_A, "Issuer")).text = cfg.sp_entity_id
        etree.SubElement(req, _q(NS_P, "NameIDPolicy")).set("AllowCreate", "false")
        deflater = zlib.compressobj(9, zlib.DEFLATED, -15)
        packed = deflater.compress(etree.tostring(req)) + deflater.flush()
        query = urllib.parse.urlencode({"SAMLRequest": base64.b64encode(packed).decode()})
        return cfg.idp_sso_url + ("&" if "?" in cfg.idp_sso_url else "?") + query

    def metadata(self) -> str:
        cfg = self._cfg
        ed = etree.Element(_q(NS_MD, "EntityDescriptor"), nsmap={"md": NS_MD})
        ed.set("entityID", cfg.sp_entity_id)
        sp = etree.SubElement(ed, _q(NS_MD, "SPSSODescriptor"))
        sp.set("AuthnRequestsSigned", "false")
        sp.set("WantAssertionsSigned", "true")
        sp.set("protocolSupportEnumeration", NS_P)
        etree.SubElement(sp, _q(NS_MD, "NameIDFormat")).text = "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified"
        acs = etree.SubElement(sp, _q(NS_MD, "AssertionConsumerService"))
        acs.set("Binding", POST_BINDING)
        acs.set("Location", cfg.acs_url)
        acs.set("index", "0")
        acs.set("isDefault", "true")
        return str(etree.tostring(ed, xml_declaration=True, encoding="UTF-8").decode())

    # ------------------------------------------------------------------ coming back
    def read_response(self, saml_response: str, now: datetime) -> SamlIdentity:
        response = self._parse(saml_response)
        assertions = response.findall(_q(NS_A, "Assertion"))
        if len(assertions) != 1 or response.find(_q(NS_A, "EncryptedAssertion")) is not None:
            raise SamlRejected("assertion_count")
        assertion, response_verified = self._verify(response, assertions[0])
        status = response.find(f"{_q(NS_P, 'Status')}/{_q(NS_P, 'StatusCode')}")
        if status is None or status.get("Value") != SUCCESS:
            raise SamlRejected("status")
        destination = response.get("Destination")
        if destination and destination != self._cfg.acs_url:
            raise SamlRejected("destination")
        return self._claims(assertion, response if response_verified else None, now)

    @staticmethod
    def _parse(saml_response: str) -> Any:
        try:
            raw = base64.b64decode(saml_response, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise SamlRejected("malformed") from exc
        if not raw:
            raise SamlRejected("malformed")
        if len(raw) > MAX_RESPONSE_BYTES:
            raise SamlRejected("too_large")
        if _DTD.search(raw):
            raise SamlRejected("dtd")
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False, huge_tree=False)
        try:
            root = etree.fromstring(raw, parser)  # noqa: S320  # nosec B320 - hardened parser, DTDs refused above
        except etree.LxmlError as exc:
            raise SamlRejected("malformed") from exc
        if root.tag != _q(NS_P, "Response"):
            raise SamlRejected("malformed")
        return root

    def _verify(self, response: Any, assertion: Any) -> tuple[Any, bool]:
        """The signed element, and whether the whole response (not just the assertion) was what was signed."""
        if assertion.find(_q(NS_DS, "Signature")) is not None:
            target, whole = copy.deepcopy(assertion), False
        elif response.find(_q(NS_DS, "Signature")) is not None:
            target, whole = response, True
        else:
            raise SamlRejected("unsigned")
        try:
            result = XMLVerifier().verify(etree.tostring(target), x509_cert=self._cfg.idp_cert_pem, expect_references=1)
        except (SignXMLException, CryptoInvalidSignature, ValueError, etree.LxmlError) as exc:
            raise SamlRejected("bad_signature") from exc
        verified = result[0] if isinstance(result, list) else result
        signed = verified.signed_xml
        assert signed is not None
        if whole:
            inner = signed.findall(_q(NS_A, "Assertion"))
            if len(inner) != 1:
                raise SamlRejected("assertion_count")
            return inner[0], True
        return signed, False

    def _claims(self, a: Any, verified_response: Any, now: datetime) -> SamlIdentity:
        cfg = self._cfg
        issuer = a.find(_q(NS_A, "Issuer"))
        if issuer is None or (issuer.text or "").strip() != cfg.idp_entity_id:
            raise SamlRejected("issuer")
        self._check_conditions(a, now)
        confirmation = a.find(f"{_q(NS_A, 'Subject')}/{_q(NS_A, 'SubjectConfirmation')}")
        data = confirmation.find(_q(NS_A, "SubjectConfirmationData")) if confirmation is not None else None
        if confirmation is None or confirmation.get("Method") != BEARER or data is None:
            raise SamlRejected("confirmation")
        if data.get("Recipient") != cfg.acs_url:
            raise SamlRejected("recipient")
        if _parse_time(data.get("NotOnOrAfter"), "expired") + self._skew <= now:
            raise SamlRejected("expired")
        asked = data.get("InResponseTo") or (verified_response.get("InResponseTo") if verified_response is not None else None)
        if not asked:
            raise SamlRejected("no_in_response_to")
        subject = self._subject(a)
        authn = a.find(_q(NS_A, "AuthnStatement"))
        return SamlIdentity(subject=subject, in_response_to=asked, session_index=authn.get("SessionIndex") if authn is not None else None)

    def _check_conditions(self, a: Any, now: datetime) -> None:
        cond = a.find(_q(NS_A, "Conditions"))
        if cond is None:
            raise SamlRejected("no_conditions")
        if cond.get("NotBefore") and _parse_time(cond.get("NotBefore"), "not_yet_valid") - self._skew > now:
            raise SamlRejected("not_yet_valid")
        if _parse_time(cond.get("NotOnOrAfter"), "expired") + self._skew <= now:
            raise SamlRejected("expired")
        audiences = [(x.text or "").strip() for x in cond.findall(f"{_q(NS_A, 'AudienceRestriction')}/{_q(NS_A, 'Audience')}")]
        if self._cfg.sp_entity_id not in audiences:
            raise SamlRejected("audience")

    def _subject(self, a: Any) -> str:
        name = self._cfg.id_attribute
        value = ""
        if name:
            for attr in a.findall(f"{_q(NS_A, 'AttributeStatement')}/{_q(NS_A, 'Attribute')}"):
                if name in (attr.get("Name"), attr.get("FriendlyName")):
                    first = attr.find(_q(NS_A, "AttributeValue"))
                    value = (first.text or "").strip() if first is not None else ""
                    break
        else:
            nid = a.find(f"{_q(NS_A, 'Subject')}/{_q(NS_A, 'NameID')}")
            value = (nid.text or "").strip() if nid is not None else ""
        if not value or len(value) > MAX_SUBJECT:
            raise SamlRejected("no_subject")
        return value
