"""An approval record without a checkout: what is signed, and that a change of any part of it is noticed."""

import base64
import copy
import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from ddra.attest import dsse, keys, statement, strict_json, verify
from ddra.attest.keys import SigningKey
from ddra.attest.statement import StatementError
from tests.attest_seed import COMMIT, IMAGE, make_facts, payload


@pytest.fixture(scope="module")
def key(tmp_path_factory: pytest.TempPathFactory) -> SigningKey:
    return keys.generate(tmp_path_factory.mktemp("key") / "one.pem")


@pytest.fixture(scope="module")
def other(tmp_path_factory: pytest.TempPathFactory) -> SigningKey:
    return keys.generate(tmp_path_factory.mktemp("key") / "two.pem")


def _public(*signing: SigningKey) -> dict[str, Any]:
    return {k.key_id: load_pem_public_key(k.public_pem().encode()) for k in signing}


def _check(envelope: Any, *signing: SigningKey) -> verify.Checked:
    return verify.check(json.dumps(envelope).encode(), _public(*signing))


def _signed(value: Any, key: SigningKey) -> dict[str, Any]:
    return dsse.sign(json.dumps(value).encode(), key)


def test_a_record_as_made_is_good_and_holds_no_text_of_the_run(key: SigningKey) -> None:
    envelope = dsse.sign(payload(), key)
    found = _check(envelope, key)
    assert found.good
    assert found.problems == ()
    assert found.key_ids == (key.key_id,)
    assert found.statement is not None
    assert (found.statement.commit, found.statement.approver, found.statement.approver_id) == (COMMIT, "maintainer", 41)
    said = json.loads(payload())
    assert said["predicate"]["checkImage"] == IMAGE
    assert said["subject"] == [{"name": "acme/widget", "digest": {"gitCommit": COMMIT}}]
    for hidden in (b"a secret test name", b"some text", b"fmt.format"):
        assert hidden not in payload()


def test_the_pre_authentication_encoding_of_the_dsse_specification() -> None:
    """The test vector of protocol.md, and a type and body whose length in bytes is not their length in characters."""
    assert dsse.pae("http://example.com/HelloWorld", b"hello world") == (
        b"DSSEv1 29 http://example.com/HelloWorld 11 hello world"
    )
    assert dsse.pae("é", "ü!".encode()) == b"DSSEv1 2 \xc3\xa9 3 \xc3\xbc!"


def test_code_written_from_the_specification_alone_verifies_a_record(key: SigningKey) -> None:
    """Nothing of ddra below this line but the envelope and the public key's text."""
    envelope = json.loads(json.dumps(dsse.sign(payload(), key)))
    body = base64.b64decode(envelope["payload"])
    kind = envelope["payloadType"].encode()
    message = b"DSSEv1 " + str(len(kind)).encode() + b" " + kind + b" " + str(len(body)).encode() + b" " + body
    public: Any = load_pem_public_key(key.public_pem().encode())
    public.verify(base64.b64decode(envelope["signatures"][0]["sig"]), message)
    with pytest.raises(InvalidSignature):
        public.verify(base64.b64decode(envelope["signatures"][0]["sig"]), body)
    assert envelope["payloadType"] == "application/vnd.in-toto+json"
    assert json.loads(body)["_type"] == "https://in-toto.io/Statement/v1"


def _leaves(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    if isinstance(value, dict | list) and value:
        for k, inner in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _leaves(inner, (*path, k))
    else:
        yield path


def _at(value: Any, path: tuple[Any, ...]) -> tuple[Any, Any]:
    for part in path[:-1]:
        value = value[part]
    return value, path[-1]


def _other_value(old: Any) -> Any:
    if isinstance(old, bool):
        return not old
    if isinstance(old, int):
        return old + 1
    if isinstance(old, str) and old:
        return ("0" if old[0] != "0" else "1") + old[1:]
    return "x"


LEAVES = list(_leaves(json.loads(payload())))


@pytest.mark.parametrize("path", LEAVES, ids=lambda p: ".".join(map(str, p)))
def test_a_change_of_any_signed_value_breaks_the_signature(key: SigningKey, path: tuple[Any, ...]) -> None:
    envelope = dsse.sign(payload(), key)
    said = json.loads(payload())
    holder, last = _at(said, path)
    holder[last] = _other_value(holder[last])
    envelope["payload"] = base64.b64encode(json.dumps(said, sort_keys=True, separators=(",", ":")).encode()).decode()
    found = _check(envelope, key)
    assert not found.good
    assert found.statement is None  # nothing unsigned is shown as if it were


def test_the_leaves_cover_every_field() -> None:
    assert len(LEAVES) > 40
    assert ("predicate", "approval", "approver", "githubUserId") in LEAVES
    assert ("predicate", "evidence", 4, "sha256") in LEAVES


# Changes the key's holder signed: the parts that say the same thing twice must still agree.
SIGNED_LIES: dict[str, Callable[[dict[str, Any]], object]] = {
    "another type": lambda s: s.update(_type="https://in-toto.io/Statement/v0.1"),
    "another predicate": lambda s: s.update(predicateType="https://slsa.dev/provenance/v1"),
    "two subjects": lambda s: s["subject"].append(s["subject"][0]),
    "no subject": lambda s: s["subject"].clear(),
    "another subject": lambda s: s["subject"][0]["digest"].update(gitCommit="d" * 40),
    "a second digest": lambda s: s["subject"][0]["digest"].update(sha1="d" * 40),
    "another subject name": lambda s: s["subject"][0].update(name="acme/other"),
    "another repository": lambda s: s["predicate"].update(repository="acme/other"),
    "another pull request": lambda s: s["predicate"].update(pullRequest=8),
    "another head": lambda s: s["predicate"]["approvedHead"].update(gitCommit="d" * 40),
    "another patch hash": lambda s: s["predicate"]["patch"].update(sha256="d" * 64),
    "another file hash": lambda s: s["predicate"]["patch"]["files"][0].update(sha256="d" * 64),
    "another size": lambda s: s["predicate"]["patch"]["files"][0].update(bytes=1),
    "another path": lambda s: s["predicate"]["patch"]["files"][0].update(path="src/b.js"),
    "a file twice": lambda s: s["predicate"]["patch"]["files"].append(s["predicate"]["patch"]["files"][0]),
    "no file": lambda s: s["predicate"]["patch"]["files"].clear(),
    "no patch evidence": lambda s: s["predicate"]["evidence"].pop(),
    "the auto policy": lambda s: s["predicate"]["approval"].update(policy="auto"),
    "nobody": lambda s: s["predicate"]["approval"]["approver"].update(login=""),
    "a yes for a number": lambda s: s["predicate"]["approval"]["approver"].update(githubUserId=True),
    "a time that is none": lambda s: s["predicate"].update(signedAt="yesterday"),
    "an upper-case hash": lambda s: s["predicate"]["pushedCommit"].update(gitCommit="B" * 40),
    "a missing field": lambda s: s["predicate"].pop("signer"),
    "an unknown field": lambda s: s["predicate"].update(mergedBy="x"),
    "an unknown field on top": lambda s: s.update(note="x"),
    "an unknown field deep inside": lambda s: s["predicate"]["approval"]["approver"].update(admin=True),
}


@pytest.mark.parametrize("name", SIGNED_LIES)
def test_a_signed_statement_that_does_not_agree_with_itself_is_refused(key: SigningKey, name: str) -> None:
    said = json.loads(payload())
    SIGNED_LIES[name](said)
    found = _check(_signed(said, key), key)
    assert not found.good
    assert "statement cannot be accepted" in found.problems[0]


def test_build_never_signs_what_the_verifier_would_refuse() -> None:
    with pytest.raises(StatementError, match="wrong form"):
        payload(replace(make_facts(), repo="not a repo"))


def test_another_key_or_no_key_of_it_is_not_good(key: SigningKey, other: SigningKey) -> None:
    envelope = dsse.sign(payload(), key)
    assert not _check(envelope, other).good
    assert _check(envelope, other, key).good  # after a change of the key: both are given


def test_the_key_id_is_a_hint_that_must_not_lie(key: SigningKey, other: SigningKey) -> None:
    swapped = dsse.sign(payload(), key)
    swapped["signatures"][0]["keyid"] = other.key_id
    found = _check(swapped, key, other)
    assert not found.good
    assert "names the key" in found.problems[0]
    forged = dsse.sign(payload(), other)
    forged["signatures"][0]["keyid"] = key.key_id  # a trusted id on a signature that key did not make
    assert not _check(forged, key).good
    del swapped["signatures"][0]["keyid"]  # DSSE: optional
    assert _check(swapped, key, other).good


def test_two_signatures(key: SigningKey, other: SigningKey) -> None:
    both = dsse.sign(payload(), key)
    both["signatures"] += dsse.sign(payload(), other)["signatures"]
    assert _check(both, key, other).key_ids == (key.key_id, other.key_id)
    one = _check(both, other)
    assert one.good
    assert one.key_ids == (other.key_id,)
    assert "1 other signature(s)" in one.notes[0]
    both["signatures"][1]["sig"] = both["signatures"][0]["sig"]  # it names one key and was made with another
    assert not _check(both, key, other).good


@pytest.mark.parametrize(
    "change",
    [
        {"payloadType": "application/vnd.in-toto+json "},
        {"payloadType": "text/plain"},
        {"payloadType": 1},
        {"payload": "%%%"},
        {"payload": None},
        {"payload": ""},
        {"signatures": []},
        {"signatures": {}},
        {"signatures": [{}]},
        {"signatures": [{"sig": "AAAA"}]},
        {"signatures": [{"sig": ""}] * 17},
    ],
    ids=str,
)
def test_a_changed_envelope_is_not_good(key: SigningKey, change: dict[str, Any]) -> None:
    assert not _check(dsse.sign(payload(), key) | change, key).good


def test_a_signed_payload_of_another_type_is_not_good(key: SigningKey) -> None:
    sig = base64.b64encode(key.sign(dsse.pae("text/plain", payload()))).decode()
    envelope = {
        "payloadType": "text/plain",
        "payload": base64.b64encode(payload()).decode(),
        "signatures": [{"sig": sig}],
    }
    found = _check(envelope, key)
    assert not found.good
    assert "another type" in found.problems[0]


def test_the_envelope_follows_dsse_on_base64_and_extra_fields(key: SigningKey) -> None:
    """URL-safe base64 must be accepted, and a field DSSE does not name is ignored; we say that one was there."""
    envelope = copy.deepcopy(dsse.sign(payload(), key))
    for where, name in ((envelope, "payload"), (envelope["signatures"][0], "sig")):
        where[name] = where[name].replace("+", "-").replace("/", "_")
    envelope["comment"] = "approved twice"
    found = _check(envelope, key)
    assert found.good
    assert found.notes == ('unsigned fields in the envelope were ignored: "comment"',)


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (b'{"a": 1, "a": 2}', "twice"),
        (b'{"a": {"b": 1, "\\u0062": 2}}', "twice"),
        (b'{"a": NaN}', "not JSON"),
        (b'{"a": "\\ud800"}', "UTF-8"),
        (b"\xff", "UTF-8"),
        (b"[" * 100_000, "deep|not valid JSON"),
        (b"1" * 10_000, "not valid JSON"),
        (b"{} {}", "not valid JSON"),
        (b" " * 200_000, "larger than"),
    ],
    ids=lambda v: str(v)[:20],
)
def test_json_is_read_strictly(text: bytes, why: str) -> None:
    with pytest.raises(strict_json.JsonError, match=why):
        strict_json.loads(text, 150_000)


def test_a_repeated_key_in_the_envelope_or_the_statement_is_refused(key: SigningKey) -> None:
    text = json.dumps(dsse.sign(payload(), key))
    twice = text.replace('{"payloadType"', '{"payload": "e30=", "payloadType"', 1).encode()
    assert "twice" in verify.check(twice, _public(key)).problems[0]
    inner = payload().replace(b'{"_type"', b'{"predicateType":"x","_type"', 1)
    found = verify.check(json.dumps(dsse.sign(inner, key)).encode(), _public(key))
    assert "twice" in found.problems[0]


def test_untrusted_text_is_shown_without_control_characters() -> None:
    assert strict_json.shown("a\x1b[2J\u202eb\n") == '"a\\u001b[2J\\u202eb\\n"'
    assert len(strict_json.shown("x" * 5000)) < 300


def test_the_type_is_the_page_in_this_repository() -> None:
    path = statement.PREDICATE_TYPE.split("/blob/main/")[1]
    page = (Path(__file__).parents[3] / path).read_text(encoding="utf-8")
    assert statement.PREDICATE_TYPE in page
    names = {part for leaf in LEAVES for part in leaf if isinstance(part, str)}
    assert sorted(n for n in names if f"`{n}`" not in page and f'"{n}"' not in page) == []
