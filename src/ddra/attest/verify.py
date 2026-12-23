"""Check records with the public key alone: no database, no settings, no network.

In order: the envelope is read, a signature is verified with one of the given keys, and only then the signed bytes,
those very bytes, are read as a statement. With a checkout the pushed commit itself is compared (commit_check.py).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ddra.attest import commit_check, dsse, statement, strict_json
from ddra.attest.dsse import EnvelopeError
from ddra.attest.statement import Statement, StatementError
from ddra.attest.strict_json import JsonError

MAX_RECORD_BYTES = 4 * 1024 * 1024
MAX_FILE_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True)
class Checked:
    problems: tuple[str, ...]
    statement: Statement | None = None  # None: nothing in it was signed by a given key, so nothing of it is shown
    key_ids: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def good(self) -> bool:
        return not self.problems and self.statement is not None and bool(self.key_ids)


def split(data: bytes) -> list[bytes]:
    """The records of a file: one JSON object, or one on each line as `attest export` writes them."""
    lines = [line for line in data.split(b"\n") if line.strip()]
    if len(lines) > 1 and all(line.lstrip().startswith(b"{") and line.rstrip().endswith(b"}") for line in lines):
        return lines
    return [data] if lines else []


def check(data: bytes, keys: Mapping[str, Ed25519PublicKey], checkout: Path | None = None) -> Checked:
    try:
        envelope = dsse.parse(strict_json.loads(data, MAX_RECORD_BYTES))
    except (JsonError, EnvelopeError) as exc:
        return Checked((f"the envelope cannot be read: {exc}",))
    signers = dsse.signers(envelope, dict(keys))
    if not signers:
        return Checked(("no signature in it was made with a given key over this content",))
    problems = [
        f"a signature names the key {strict_json.shown(s.keyid)}, and was made with {key_id}"
        for key_id, s in signers
        if s.keyid not in ("", key_id)
    ]
    if envelope.payload_type != dsse.PAYLOAD_TYPE:
        return Checked((*problems, f"signed content of another type: {strict_json.shown(envelope.payload_type)}"))
    try:
        found = statement.read(strict_json.loads(envelope.payload, MAX_RECORD_BYTES))
    except (JsonError, StatementError) as exc:
        return Checked((*problems, f"the signed statement cannot be accepted: {exc}"))
    if checkout is not None:
        problems += commit_check.problems(checkout, found)
    key_ids = tuple(dict.fromkeys(key_id for key_id, _ in signers))
    notes = []
    if others := len(envelope.signatures) - len(signers):
        notes.append(f"{others} other signature(s) in it were made with no given key, and count for nothing")
    if envelope.ignored:
        notes.append(f"unsigned fields in the envelope were ignored: {strict_json.shown(', '.join(envelope.ignored))}")
    return Checked(tuple(problems), found, key_ids, tuple(notes))
