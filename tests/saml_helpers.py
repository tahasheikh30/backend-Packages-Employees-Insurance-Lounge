"""A test identity provider: builds and signs SAML responses the way SAP's does, so the validator is tested against
real signatures (valid, forged, tampered and wrapped)."""
from __future__ import annotations

import base64
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from lxml import etree
from signxml import XMLSigner, methods

from app.config import SamlSettings

NS_P = "urn:oasis:names:tc:SAML:2.0:protocol"
NS_A = "urn:oasis:names:tc:SAML:2.0:assertion"
SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
IDP_ENTITY = "https://idp.example.com/saml"
SP_ENTITY = "https://lounge.example.org/saml/metadata"
ACS = "https://lounge.example.org/api/auth/sso/acs"
NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)


def _stamp(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Idp:
    """One signing key and certificate. Make a second Idp to forge with a key the service does not trust."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test idp")])
        self.cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(self.key.public_key())
                     .serial_number(x509.random_serial_number()).not_valid_before(NOW - timedelta(days=365))
                     .not_valid_after(NOW + timedelta(days=3650)).sign(self.key, hashes.SHA256()))
        self.key_pem = self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()).decode()
        self.cert_pem = self.cert.public_bytes(serialization.Encoding.PEM).decode()

    def settings(self, **over: object) -> SamlSettings:
        base = {"idp_sso_url": "https://idp.example.com/sso", "idp_entity_id": IDP_ENTITY, "idp_cert_pem": self.cert_pem,
                "sp_entity_id": SP_ENTITY, "acs_url": ACS, "frontend_url": "https://lounge.example.org/signed-in",
                "id_attribute": "", "clock_skew_seconds": 120}
        base.update(over)
        return SamlSettings(**base)  # type: ignore[arg-type]

    def sign(self, element: etree._Element) -> etree._Element:
        signer = XMLSigner(method=methods.enveloped, signature_algorithm="rsa-sha256", digest_algorithm="sha256",
                           c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#")
        return signer.sign(element, key=self.key_pem, cert=self.cert_pem, reference_uri="#" + str(element.get("ID")))

    def xml(self, *, in_response_to: str = "_req1", subject: str = "SF1001", audience: str = SP_ENTITY, recipient: str = ACS,
            destination: str | None = ACS, issuer: str = IDP_ENTITY, not_before: datetime | None = None,
            not_on_or_after: datetime | None = None, confirm_not_on_or_after: datetime | None = None,
            status: str = SUCCESS, sign: str = "assertion", attributes: dict[str, str] | None = None,
            session_index: str | None = "sess-1", assertions: int = 1, in_response_to_assertion: str | None = "same",
            now: datetime | None = None) -> bytes:
        t0 = now or NOW
        nb = not_before or t0 - timedelta(minutes=1)
        nooa = not_on_or_after or t0 + timedelta(minutes=5)
        confirm = confirm_not_on_or_after or nooa
        irt_a = in_response_to if in_response_to_assertion == "same" else in_response_to_assertion

        def q(ns: str, tag: str) -> str:
            return f"{{{ns}}}{tag}"

        resp = etree.Element(q(NS_P, "Response"), nsmap={"samlp": NS_P, "saml": NS_A})
        resp.set("ID", "_resp" + uuid.uuid4().hex)
        resp.set("Version", "2.0")
        resp.set("IssueInstant", _stamp(t0))
        if destination:
            resp.set("Destination", destination)
        if in_response_to:
            resp.set("InResponseTo", in_response_to)
        etree.SubElement(resp, q(NS_A, "Issuer")).text = issuer
        st = etree.SubElement(resp, q(NS_P, "Status"))
        etree.SubElement(st, q(NS_P, "StatusCode")).set("Value", status)
        for _ in range(assertions):
            a = etree.SubElement(resp, q(NS_A, "Assertion"), nsmap={"saml": NS_A})
            a.set("ID", "_a" + uuid.uuid4().hex)
            a.set("Version", "2.0")
            a.set("IssueInstant", _stamp(t0))
            etree.SubElement(a, q(NS_A, "Issuer")).text = issuer
            sub = etree.SubElement(a, q(NS_A, "Subject"))
            nid = etree.SubElement(sub, q(NS_A, "NameID"))
            nid.text = subject
            conf = etree.SubElement(sub, q(NS_A, "SubjectConfirmation"))
            conf.set("Method", "urn:oasis:names:tc:SAML:2.0:cm:bearer")
            data = etree.SubElement(conf, q(NS_A, "SubjectConfirmationData"))
            data.set("NotOnOrAfter", _stamp(confirm))
            data.set("Recipient", recipient)
            if irt_a:
                data.set("InResponseTo", irt_a)
            cond = etree.SubElement(a, q(NS_A, "Conditions"))
            cond.set("NotBefore", _stamp(nb))
            cond.set("NotOnOrAfter", _stamp(nooa))
            if audience:
                etree.SubElement(etree.SubElement(cond, q(NS_A, "AudienceRestriction")), q(NS_A, "Audience")).text = audience
            if session_index:
                authn = etree.SubElement(a, q(NS_A, "AuthnStatement"))
                authn.set("AuthnInstant", _stamp(t0))
                authn.set("SessionIndex", session_index)
            if attributes:
                stmt = etree.SubElement(a, q(NS_A, "AttributeStatement"))
                for name, value in attributes.items():
                    attr = etree.SubElement(stmt, q(NS_A, "Attribute"))
                    attr.set("Name", name)
                    etree.SubElement(attr, q(NS_A, "AttributeValue")).text = value
            if sign in ("assertion", "both"):
                signed = self.sign(a)
                resp.replace(a, signed)
        if sign in ("response", "both"):
            resp = self.sign(resp)
        return etree.tostring(resp)

    def response(self, tamper: Callable[[bytes], bytes] | None = None, **kw: object) -> str:
        raw = self.xml(**kw)  # type: ignore[arg-type]
        return base64.b64encode(tamper(raw) if tamper else raw).decode()
