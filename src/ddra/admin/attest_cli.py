"""`ddra-admin attest`: make a key, sign, write out and check approval records (docs/ATTESTATION.md).

`keygen` and `verify` read no settings, no database and no network, so they work on any machine with ddra installed.
Exit codes of verify: 0 every record is good, 1 one is not good or could not be checked, 2 a wrong call (a key file or
folder that cannot be used).
"""

import argparse
import json
import os
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from ddra.attest import facts, keys, records, signer, verify
from ddra.attest.facts import GapError
from ddra.attest.git_objects import CheckoutError
from ddra.attest.keys import AttestKeyError
from ddra.attest.strict_json import shown
from ddra.attest.verify import Checked
from ddra.core.config import Settings
from ddra.storage.db import Conn, connect
from ddra.storage.migrate import check as pending_migrations

Write = Callable[[str], object]
GOOD, NOT_GOOD, USAGE = 0, 1, 2
OFFLINE = ("keygen", "verify")  # no settings and no database
NOT_PROVED = (
    "Not proved: that the approver's GitHub account was their own to use that day, that the patch is right, or that\n"
    "the holder of the key told the truth. The key's holder can sign anything (docs/ATTESTATION.md)."
)


def add_parser(sub: Any) -> None:
    attest = sub.add_parser("attest", help="signed approval records: keygen, sign, export, verify")
    verbs = attest.add_subparsers(dest="attest_command", required=True)
    k = verbs.add_parser("keygen", help="write a new private key (mode 0600) and print its public key and id")
    k.add_argument("file", type=Path, help="a new file; an existing one is never overwritten")
    for name, text in (
        ("sign", "sign the records of pushed runs that have none with the key of DDRA_ATTEST_KEY_PATH"),
        ("export", "write the records, one JSON envelope on each line"),
    ):
        p = verbs.add_parser(name, help=text)
        which = p.add_mutually_exclusive_group(required=True)
        which.add_argument("run_id", nargs="?", default=None, metavar="RUN_ID")
        which.add_argument("--repo", default=None, metavar="OWNER/NAME", help="every pushed run of this repo")
        if name == "export":
            p.add_argument("--out", type=Path, default=None, metavar="FILE", help="a new file (default: print them)")
    v = verbs.add_parser("verify", help="check records with the public key alone: no database, settings or network")
    v.add_argument("file", type=Path, help="one envelope, or one on each line")
    v.add_argument("--key", type=Path, action="append", required=True, metavar="PUB", help="public key (repeatable)")
    v.add_argument("--repo-dir", type=Path, default=None, metavar="CHECKOUT", help="also compare the pushed commit")
    v.add_argument("--commit", default=None, metavar="SHA", help="also require that every record is of this commit")


def offline(args: argparse.Namespace, write: Write) -> int:
    return _keygen(args.file, write) if args.attest_command == "keygen" else _verify(args, write)


def command(args: argparse.Namespace, settings: Callable[[], Settings], write: Write) -> int:
    """sign and export."""
    if args.repo is not None and args.repo.count("/") != 1:
        _say(f"ddra-admin: expected OWNER/NAME, not {shown(args.repo)}\n")
        return USAGE
    cfg = settings()
    url = args.database_url or cfg.database_url
    with connect(url) as conn:
        if pending := pending_migrations(conn):
            _say(f"ddra-admin: the database has {len(pending)} migrations pending. Run `ddra-admin migrate` before.\n")
            return NOT_GOOD
        run_ids = [args.run_id] if args.repo is None else records.pushed_runs(conn, args.repo)
        if args.attest_command == "export":
            return _export(conn, run_ids, args.out, write)
    if not run_ids:
        _say(f"ddra-admin: {shown(args.repo)} has no pushed run in this database\n")
        return NOT_GOOD
    return _sign(cfg.attest_key_path, url, run_ids, write)


def _say(text: str) -> None:
    """To stderr: stdout is often redirected to the key's or the records' file."""
    sys.stderr.write(text)


def _keygen(path: Path, write: Write) -> int:
    try:
        key = keys.generate(path)
    except AttestKeyError as exc:
        _say(f"ddra-admin: {exc}\n")
        return NOT_GOOD
    write(key.public_pem())
    write(f"key id: {key.key_id}\n")
    return GOOD


def _sign(path: Path | None, url: str, run_ids: list[str], write: Write) -> int:
    if path is None:
        _say("ddra-admin: DDRA_ATTEST_KEY_PATH is not set, so there is no key to sign with\n")
        return NOT_GOOD
    try:
        outcomes = signer.sign_now(url, keys.load_private(path.expanduser()), run_ids)
    except (AttestKeyError, signer.BusyError) as exc:
        _say(f"ddra-admin: {exc}\n")
        return NOT_GOOD
    for o in outcomes:
        write(f"{o.run_id}: {'signed' if o.made else f'not signed: {o.why}'}\n")
    write(f"records made: {sum(o.made for o in outcomes)}, runs looked at: {len(outcomes)}\n")
    return NOT_GOOD if outcomes and all(o.gap for o in outcomes) else GOOD


def _export(conn: Conn, run_ids: list[str], out: Path | None, write: Write) -> int:
    """The records go to stdout or the file; what is missing goes to stderr, so a redirect holds records only."""
    lines = []
    for run_id in run_ids:
        found = records.envelopes(conn, run_id)
        lines += [json.dumps(envelope) + "\n" for envelope in found]
        if not found:
            print(f"{run_id}: no record: {_why_none(conn, run_id)}", file=sys.stderr)
    if not lines:
        print("ddra-admin: there is no record to write", file=sys.stderr)
        return NOT_GOOD
    if out is None:
        write("".join(lines))
        return GOOD
    try:
        with _new_file(out) as f:
            f.write("".join(lines))
    except OSError as exc:
        print(f"ddra-admin: cannot write {out}: {exc.strerror or type(exc).__name__}", file=sys.stderr)
        return NOT_GOOD
    print(f"{len(lines)} records written to {out}", file=sys.stderr)
    return GOOD


def _new_file(path: Path) -> AbstractContextManager[Any]:
    """Mode 0600, as the audit export: it names people. Never over an existing file."""
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8")


def _why_none(conn: Conn, run_id: str) -> str:
    try:
        facts.read(conn, run_id)
    except GapError as exc:
        return str(exc)
    return "it was not signed yet (is DDRA_ATTEST_KEY_PATH set?); `ddra-admin attest sign` makes one"


def _verify(args: argparse.Namespace, write: Write) -> int:
    try:
        public = {keys.key_id(key): key for key in map(keys.load_public, args.key)}
        with args.file.open("rb") as f:
            data = f.read(verify.MAX_FILE_BYTES + 1)
    except AttestKeyError as exc:
        _say(f"ddra-admin: {exc}\n")
        return USAGE
    except OSError as exc:
        _say(f"ddra-admin: cannot read {args.file}: {exc.strerror or type(exc).__name__}\n")
        return USAGE
    if len(data) > verify.MAX_FILE_BYTES:
        _say(f"ddra-admin: {args.file} is larger than {verify.MAX_FILE_BYTES} bytes\n")
        return NOT_GOOD
    found = verify.split(data)
    if not found:
        write(f"NOT GOOD: {args.file} holds no record\n")
        return NOT_GOOD
    bad = 0
    for number, record in enumerate(found, 1):
        try:
            checked = verify.check(record, public, args.repo_dir)
        except CheckoutError as exc:
            _say(f"ddra-admin: {exc}\n")
            return USAGE
        about = checked.statement
        if args.commit is not None and about is not None and about.commit != args.commit.lower():
            checked = Checked((*checked.problems, f"it is of another commit than {shown(args.commit)}"), about)
        bad += not checked.good
        write(f"record {number}: {'GOOD' if checked.good else 'NOT GOOD'}\n")
        for line in _lines(checked, args.repo_dir is not None):
            write(f"  {line}\n")
    write(f"{len(found) - bad} of {len(found)} records are good.\n")
    write(NOT_PROVED + "\n")
    return NOT_GOOD if bad else GOOD


def _lines(checked: Checked, with_checkout: bool) -> list[str]:
    out = [f"problem: {p}" for p in checked.problems]
    if (s := checked.statement) is not None:
        out += [
            f"commit {s.commit} in {s.repo}, pull request {s.pr_number}, on top of {s.approved_head}",
            f"patch {s.patch_sha256}, {len(s.files)} file(s)",
            f"approved by {shown(s.approver)} (GitHub user id {s.approver_id}) in comment {s.comment_id};"
            f" ddra recorded it at {s.approval_recorded_at}",
        ]
    if checked.good:
        out.append(f"signed with {', '.join(checked.key_ids)}")
        if with_checkout:
            out.append("proved: the key's holder signed this, and the commit holds exactly the recorded patch")
        else:
            out.append("proved: the key's holder signed this. The commit itself was not read (--repo-dir does that)")
    return out + [f"note: {n}" for n in checked.notes]
