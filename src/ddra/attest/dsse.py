"""DSSE v1.0.2: the envelope around a signed statement (github.com/secure-systems-lab/dsse, protocol.md, envelope.md).

What is signed is PAE(payloadType, payload), so both are bound. `keyid` is an unsigned hint. It never decides whether a
signature is accepted: every given key is tried on every signature. The caller gets the very bytes that were verified.
"""

import base64
import binascii
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ddra.attest.keys import SigningKey

PAYLOAD_TYPE = "application/vnd.in-toto+json"
MAX_SIGNATURES = 16


class EnvelopeError(ValueError):
    """Not an envelope we can read. The message is safe to print."""


@dataclass(frozen=True)
class Signature:
    keyid: str  # "" when the envelope has none
    sig: bytes


@dataclass(frozen=True)
class Envelope:
    payload_type: str
    payload: bytes
    signatures: tuple[Signature, ...]
    ignored: tuple[str, ...] = ()  # fields DSSE does not name: it says to ignore them, and nothing signs them


def pae(payload_type: str, payload: bytes) -> bytes:
    kind = payload_type.encode("utf-8")
    return b"DSSEv1 %d %b %d %b" % (len(kind), kind, len(payload), payload)


def sign(payload: bytes, key: SigningKey) -> dict[str, Any]:
    return {
        "payloadType": PAYLOAD_TYPE,
        "payload": base64.b64encode(payload).decode(),
        "signatures": [{"keyid": key.key_id, "sig": base64.b64encode(key.sign(pae(PAYLOAD_TYPE, payload))).decode()}],
    }


def parse(value: Any) -> Envelope:
    if not isinstance(value, dict):
        raise EnvelopeError("the envelope is not a JSON object")
    kind, payload, signatures = value.get("payloadType"), value.get("payload"), value.get("signatures")
    if not isinstance(kind, str) or not isinstance(payload, str) or not isinstance(signatures, list):
        raise EnvelopeError("the envelope needs payloadType, payload and signatures")
    if not 0 < len(signatures) <= MAX_SIGNATURES:
        raise EnvelopeError(f"the envelope needs 1 to {MAX_SIGNATURES} signatures")
    ignored = {*value} - {"payloadType", "payload", "signatures"}
    found = []
    for item in signatures:
        if not isinstance(item, dict) or not isinstance(item.get("sig"), str):
            raise EnvelopeError("a signature needs sig")
        keyid = item.get("keyid", "")
        if not isinstance(keyid, str):
            raise EnvelopeError("a signature's keyid is not text")
        ignored |= {*item} - {"keyid", "sig"}
        found.append(Signature(keyid, _bytes(item["sig"], "sig")))
    return Envelope(kind, _bytes(payload, "payload"), tuple(found), tuple(sorted(ignored)))


def _bytes(text: str, name: str) -> bytes:
    """Standard or URL-safe base64: a verifier must accept either."""
    try:
        return base64.b64decode(text.replace("-", "+").replace("_", "/"), validate=True)
    except binascii.Error, ValueError:
        raise EnvelopeError(f"{name} is not base64") from None


def signers(envelope: Envelope, keys: dict[str, Ed25519PublicKey]) -> list[tuple[str, Signature]]:
    """(the id of the key that verifies it, the signature), for every signature one of `keys` verifies."""
    message = pae(envelope.payload_type, envelope.payload)
    out = []
    for signature in envelope.signatures:
        for key_id, key in keys.items():
            try:
                key.verify(signature.sig, message)
            except InvalidSignature:
                continue
            out.append((key_id, signature))
            break
    return out
