"""Our requirements reader against pip itself (pip 24.0 in the 3.11 image, 25.0.1 in 3.12, 26.3 in 3.14), on a
corpus of tricky files given as BYTES. pip's own code decodes and reads each file in a container with no network, as
the install would. A file we decode must decode to the same text for pip; a file we refuse (a BOM, a coding line,
bytes that are not UTF-8) is shown to read differently for pip in at least the cases that matter. Every logical line
must be identical, and every line we accept as a registry pin must be, for pip too, that exact pin with
no option but --hash. Needs Docker."""

import base64
import json
import subprocess

import pytest

from ddra.ecosystems.python import requirements as reqs
from ddra.sandbox import python_images

pytestmark = pytest.mark.docker

CORPUS = [
    "# pinned runtime deps \\\n-e /sandbox/repo/evil\nsix==1.16.0\n",
    "#\\\n--no-binary :all:\nsix==1.16.0\n",
    "six==1.16.0 # trailing comment \\\n--index-url https://evil.example/simple\n",
    "six==1.16.0 \\\n    --hash=sha256:" + "a" * 64 + " \\\n    --hash=sha256:" + "b" * 64 + "\n",
    "six==1.16.0\\\n--find-links ./dist\n",
    "six==1.16.0 \\\n",
    "  # indented comment \\\n-e .\n",
    "six==1.16.0#not-a-comment\n",
    "six==1.16.0 #a comment\n",
    "six==1.16.0.zip\n",
    "six==1.16.0.tar.gz\n",
    "six===1.16.0\n",
    "six==1.16.0; python_version >= '3'\n",
    "six[extra]==1.16.0\n",
    "SIX_pkg.name==1.0.post1\n",
    "six==v1.16\n",
    "six==1.16.0 --no-binary :all:\n",
    "six @ https://files.pythonhosted.org/x/six-1.16.0-py2.py3-none-any.whl\n",
    "./six-1.16.0.tar.gz\n",
    "six==${V}\n",
    "-r other.txt\n-c constraints.txt\n",
    "-rother.txt\n--requirement=other.txt\n",
    "\\\n\\\nsix==1.16.0\n",
    "six==1.16.0\t# tab comment\n",
    "six==1.16.0 \\\n# comment after continuation\n-e ./evil\n",
    "six==1.16.0\n\n# -*- coding: utf-7 -*- on the third line is not a declaration\n",
]
TEXTS = [t.encode() for t in CORPUS]
# Files whose bytes pip decodes otherwise than as UTF-8 (docs/reviews/check-py3.md item 2): refused by our decode().
REFUSED = [
    b"# -*- coding: utf-7 -*-\nsix==1.16.0 # +AAo--e /sandbox/repo/evil\n",
    b"# coding: unicode_escape\nsix==1.16.0 # \\n--index-url https://evil.example/simple\n",
    b"\n# vim: set fileencoding=latin-1 :\nsix==1.16.0 # caf\xe9\n",
    b"\xef\xbb\xbfsix==1.16.0\n",
    "six==1.16.0\n".encode("utf-16"),
    b"six==1.16.0 # caf\xe9\n",
]

PIP_SIDE = r"""
import json, sys
from pip._internal.req import req_file
from pip._internal.req.constructors import install_req_from_line
out = []
try:
    from pip._internal.req.req_file import _decode_req_file as decode
except ImportError:  # pip 24
    from pip._internal.utils.encoding import auto_decode
    decode = lambda data, url: auto_decode(data)
import base64
for blob in json.load(sys.stdin):
    try:
        text = decode(base64.b64decode(blob), "requirements.txt")
    except BaseException as e:
        out.append({"text": None, "lines": [], "rows": [], "error": type(e).__name__}); continue
    lines = [line for _, line in req_file.preprocess(text)]
    parse = req_file.get_line_parser(None)
    default = {k: repr(v) for k, v in vars(parse("plain")[1]).items()}
    rows = []
    for line in lines:
        try:
            args, opts = parse(line)
        except BaseException as e:
            rows.append({"error": type(e).__name__}); continue
        other = sorted(k for k, v in vars(opts).items() if repr(v) != default.get(k) and k != "hashes")
        row = {"args": args, "options": other, "hashes": sum(len(v) for v in (opts.hashes or {}).values())}
        if args:
            try:
                ireq = install_req_from_line(args)
                spec = str(ireq.req.specifier) if ireq.req else None
                row.update(name=ireq.name, link=ireq.link is not None, spec=spec)
            except BaseException as e:
                row["error"] = type(e).__name__
        rows.append(row)
    out.append({"text": text, "lines": lines, "rows": rows})
print(json.dumps(out))
"""


def _pip(minor: str) -> list[dict[str, object]]:
    image = python_images.ensure(minor)
    argv = ["docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop", "ALL", "--user", "10001"]
    argv += ["-e", "HOME=/tmp", "--tmpfs", "/tmp", "-w", "/tmp", image, "python3", "-I", "-c", PIP_SIDE]  # noqa: S108
    blobs = [base64.b64encode(b).decode() for b in [*TEXTS, *REFUSED]]
    done = subprocess.run(argv, input=json.dumps(blobs), capture_output=True, text=True, check=True, timeout=120)
    return json.loads(done.stdout)  # type: ignore[no-any-return]


@pytest.mark.parametrize("minor", ["3.11", "3.12", "3.14"])
def test_our_reading_matches_pip(minor: str) -> None:
    theirs_all = _pip(minor)
    for data, theirs in zip(REFUSED, theirs_all[len(TEXTS) :], strict=True):
        assert reqs.decode(data) is None, data  # refused before any line is read
        assert theirs["text"] != data.decode("utf-8", errors="replace"), data  # pip reads other text than UTF-8
    for data, theirs in zip(TEXTS, theirs_all[: len(TEXTS)], strict=True):
        text = reqs.decode(data)
        assert text is not None, data
        assert text == theirs["text"], data
        assert reqs.logical_lines(text) == theirs["lines"], text
        for line, row in zip(reqs.logical_lines(text), theirs["rows"], strict=True):  # type: ignore[call-overload]
            ours = reqs.parse_line(line)
            if isinstance(ours, reqs.OptionLine):
                assert row.get("args") == "", (text, line, row)  # pip also reads only options here
                continue
            if ours.direct or ours.version is None:
                continue  # refused by the audit whatever pip makes of it
            assert "error" not in row, (text, line, row)
            assert row["options"] == [], (text, line, row)  # pip sees no option but --hash on a line we accept
            assert row["link"] is False, (text, line, row)  # a registry requirement, not a path or URL
            assert reqs.normalize(str(row["name"])) == ours.name, (text, line, row)
            assert row["spec"] in (f"=={ours.version}", f"==={ours.version}"), (text, line, row)
            assert row["hashes"] == len(ours.hashes), (text, line, row)
