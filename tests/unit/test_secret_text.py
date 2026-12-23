"""core/secret_text.py and core/secret_paths.py: what the model never sees. Every secret here is made up, and built at
run time so that no scanner takes this file for a leak."""

import base64
import hashlib
import json
import time
from collections.abc import Iterable

import pytest

from ddra.core.path_policy import WRITABLE_SUFFIXES
from ddra.core.secret_paths import read_refusal
from ddra.core.secret_text import MASK, mask, places, spans, without_cut_word
from ddra.core.secret_values import Masker, values_in


def _chars(n: int, seed: str = "x") -> str:
    """n letters and digits, always the same, with at least one of each in front."""
    raw = "".join(hashlib.sha256(f"{seed}{i}".encode()).hexdigest() for i in range(n // 64 + 1))
    return ("a1" + raw)[:n]


def _key(lines: int = 6, kind: str = "RSA ") -> str:
    body = base64.b64encode(hashlib.sha256(b"made up").digest() * 2 * lines).decode()
    rows = [body[i * 64 : i * 64 + 64] for i in range(lines)]
    return "\n".join([f"-----BEGIN {kind}PRIVATE KEY-----", *rows, f"-----END {kind}PRIVATE KEY-----"])


JWT = ".".join(["eyJ" + _chars(20), "eyJ" + _chars(40), _chars(43)])
TOKENS = [
    "ghp_" + _chars(36),
    "ghs_" + _chars(36),
    "github_pat_" + _chars(60),
    "glpat-" + _chars(20),
    "npm_" + _chars(36),
    "pypi-" + _chars(80),
    "sk-ant-" + "api03-" + _chars(60),
    "sk-proj-" + _chars(60),
    "sk-" + _chars(48),
    "sk_" + "live_" + _chars(24),
    "whsec_" + _chars(32),
    "AKIA" + _chars(16).upper(),
    "AIza" + _chars(35),
    "GOCSPX-" + _chars(28),
    "xoxb-" + _chars(40),
    "SG." + _chars(22) + "." + _chars(43),
    JWT,
]


@pytest.mark.parametrize("token", TOKENS, ids=lambda t: t[:7])
@pytest.mark.parametrize("around", ['const t = "{}";', "KEY={}", "Authorization: Bearer {} failed", '{{"a":"{}"}}',
                                    "a\\n{}", "a%20{}", "\\u0022{} ",
                                    "\x1b[31m{} ", "\x1b[1;31m{} ", "\x1b[m{} ", "\x1b[38;5;9m{} ",
                                    "TOKEN_{}"])  # fmt: skip
def test_a_token_of_a_known_form_is_masked(token: str, around: str) -> None:
    out = mask(around.format(token))
    assert token not in out
    assert token[-12:] not in out
    assert out == around.format(MASK)
    assert mask(out) == out


@pytest.mark.parametrize("kind", ["", "RSA ", "EC ", "OPENSSH ", "ENCRYPTED "])
def test_a_private_key_block_is_masked_and_the_line_count_kept(kind: str) -> None:
    text = f"before\n{_key(kind=kind)}\nafter\n"
    out = mask(text)
    assert out == f"before\n{MASK}" + "\n" * 8 + "after\n"
    assert out.count("\n") == text.count("\n")


def _rows(text: str) -> list[str]:
    return [r for r in text.splitlines() if "-----" not in r]


@pytest.mark.parametrize(
    "shown",
    [
        lambda k: json.dumps({"private_key": k}),
        lambda k: "const k = " + " +\n  ".join(f'"{r}\\n"' for r in k.splitlines()) + ";",
        lambda k: "`" + "\n".join("    " + r for r in k.splitlines()) + "`",
        lambda k: "out: " + k[: len(k) // 2],  # the end cut off
        lambda k: "out: " + k[: k.index("-----END") - 40],  # in the middle of its last line
        lambda k: k[40:] + "\nafter",  # the beginning cut off, as in the tail of a test's output
        lambda k: "x\n" + k[len(k) // 2 :],
        lambda k: "\n".join(f"// {r}" for r in k.splitlines()),
        lambda k: "\n".join(f"    -   {r}" for r in k.splitlines()),
        lambda k: "\n".join(f"  {i} | {r}" for i, r in enumerate(k.splitlines())),
        lambda k: "(" + "\n".join(f'b"{r}\\n"' for r in k.splitlines()) + ")",
        lambda k: json.dumps(json.dumps({"k": k})),
        lambda k: json.dumps(k)[50:],
        lambda k: k.replace("\n", "\r\n"),
        lambda k: k.replace("KEY-----\n", "KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,01\n\n", 1),
    ],
    ids=[
        "json",
        "literals",
        "template",
        "no-end",
        "no-last-line",
        "no-begin",
        "second-half",
        "comment",
        "diff",
        "numbered",
        "bytes",
        "json-twice",
        "json-no-begin",
        "crlf",
        "headers",
    ],
)
def test_a_key_in_another_dress_is_masked(shown: object) -> None:
    key = _key()
    assert callable(shown)
    out = mask(str(shown(key)))
    assert MASK in out
    for row in _rows(key):
        assert row[:24] not in out
        assert row[-24:] not in out


@pytest.mark.parametrize(
    "code",
    [
        "if (pem.startsWith('-----BEGIN PRIVATE KEY-----')) return pem.endsWith('-----END PRIVATE KEY-----');",
        "-----BEGIN PUBLIC KEY-----\n" + _chars(64) + "\n-----END PUBLIC KEY-----",
        "axios.get('http://user:pass@example.com')",
        "const db = 'postgres://postgres:postgres@localhost:5432/test';",
        "url = f'https://{user}:${PASSWORD_FROM_ENV1}@host/'",
        "password = 'correct horse battery 1'",
        "self._password = settings.password2_from_env",
        "//registry.npmjs.org/:_authToken=${NPM_TOKEN}",
        "`//registry.npmjs.org/:_authToken=\\${NPM_TOKEN}`",
        "https://user%3An%40me:p%40ss%3Aword@x.com/",
        "sha512-" + base64.b64encode(hashlib.sha512(b"x").digest()).decode(),
        "commit " + hashlib.sha1(b"x", usedforsecurity=False).hexdigest(),
        "task-" + _chars(48),
        "'-----BEGIN PRIVATE KEY-----' + base64EncodedKeyBody + '-----END PRIVATE KEY-----'",
        "x = '-----BEGIN PRIVATE KEY-----',\n  someLongVariableNameThatGoesOnAndOnForever = 1",
        'class="sk-or-something-long-enough-here"',
        "highs_and_lows_by_month_and_region_2024",
        "x.y:_auth = computeAuthHeader(user)",
        "const B = '-----BEGIN PRIVATE KEY-----'\n"
        + "function f() { return 1; }\n" * 100
        + "'sha512-"
        + "aB3d" * 22
        + "'\nconst E = '-----END PRIVATE KEY-----'",
        "ask-" + _chars(48),
        "npm_config_registry npm_package_version_of_something_long_enough",
    ],
)
def test_ordinary_code_is_left_alone(code: str) -> None:
    assert mask(code) == code


def test_registry_credentials_and_url_passwords() -> None:
    secret = _chars(24)
    assert mask(f"//registry.npmjs.org/:_authToken={secret}\n") == f"//registry.npmjs.org/:_authToken={MASK}\n"
    assert mask(f"a=1\n_auth = {secret}==\n") == f"a=1\n_auth = {MASK}\n"
    assert mask(f"postgres://app:{secret}@db:5432/x") == f"postgres://app:{MASK}@db:5432/x"


S = "Zq7" + _chars(29, "s")  # a random value


def _own(values: Iterable[str], text: str) -> str:
    return mask(text, Masker(values).spans(text))


@pytest.mark.parametrize(
    "file",
    [
        f"API_KEY={S}\n",
        f"export K='{S}'\n",
        f"K={S} # prod\n",
        f'K="{S}"; # prod\n',
        f"\ufeffK={S}\r\nB=1\r\n",
        json.dumps({"type": "x", "private": S, "n": 1}),
        json.dumps({"a": {"b": [S]}}, indent=1),
        f"keys:\n  - {S}\n",
        f"https://me:{S}@github.com\n",
        f"machine h login me password {S}\n",
        f"db.host:5432:app:me:{S}\n",
        S,
        f"DATABASE_URL=postgres://u:{S}@h/db\n",
    ],
)
def test_the_value_of_a_secret_file_is_found_in_every_format(file: str) -> None:
    for data in (file.encode(), file.encode("utf-16")):
        assert _own(values_in(data), f"printed: {S}.") == f"printed: {MASK}."


def test_ordinary_settings_in_a_secret_file_are_not_hidden_elsewhere() -> None:
    text = """NODE_OPTIONS=--max-old-space-size=4096
TS_CONFIG=tsconfig.es2022.json
MODEL=claude-sonnet-5-5
DB_HOST=db1.internal.example.com
URL=http://localhost:3000/a/path
NODE_ENV=development
SECRET_KEY=changeme
NAME=a sentence with 1 digit in it
AUTHOR_EMAIL=joe1@example.com
KEYCLOAK_HOST=keycloak1.example.com
AUTH_HOST=keycloak1.example.com
PASS_THROUGH_PATH=src/api/v2/index.js
CACHE_KEY=myapp-cache-v2
SESSION_STORE=@keyv/redis-v4
OUT=dist/Report2024/coverageHtml
"""
    assert values_in(text.encode()) == frozenset()
    odd = "aB3$xY9!kLm2#pQ7"
    assert odd in values_in(f'DB_PASSWORD="{odd}"\n'.encode())
    assert odd in values_in(f"h:5432:db:me:{odd}\n".encode())
    assert values_in(b"DB_PASSWORD=summer2024rain\n") == {"summer2024rain"}  # the name says it


def test_a_public_certificate_gives_no_values() -> None:
    row = _key().splitlines()[1]
    assert values_in(f"-----BEGIN CERTIFICATE-----\n{row}\n{row}\n-----END CERTIFICATE-----\n".encode()) == frozenset()
    assert values_in(_key().encode()) >= {row}


def test_a_longer_value_is_masked_whole_and_in_one_pass() -> None:
    short = _chars(20)
    assert _own([short, f"{short}tail9"], f"{short}tail9") == MASK
    many = Masker(f"{_chars(30, str(i))}" for i in range(2_000))
    started = time.monotonic()
    for _ in range(3_000):
        many.spans("const a = require('a');\n" * 40)
    assert time.monotonic() - started < 5


def test_the_cut_word_at_the_start_of_a_long_tail_goes() -> None:
    tail = _chars(30) + " failed\n" + "x\n" * 1_000
    assert without_cut_word(tail) == tail[30:]
    assert without_cut_word("short " + _chars(30)) == "short " + _chars(30)
    assert without_cut_word("y" * 3_000) == ""
    packed = '{"a":"' + "y," * 480 + TOKENS[0] + '","b":' + "1," * 900
    assert TOKENS[0][6:] not in without_cut_word(packed)


def test_a_value_is_looked_for_in_the_masked_text_only() -> None:
    text = f'a = "{S}"\nb = "{S}"\nc = 1\n'
    where = Masker([S]).spans(text)
    assert places(text, where, "c = 1") == [text.index("c = 1")]
    assert places(text, where, "b = ") == [text.index("b = ")]
    assert len(places(text, where, ' = "')) == 2
    for guess in (S, S[:1], f'a = "{S[0]}', "[secret", MASK, '"\nb = "' + S[0]):
        assert places(text, where, guess) == []
    assert places("x" * 5, [], "xx") == [0, 2]  # counted like str.count


def test_large_inputs_take_no_long_time() -> None:
    row = base64.b64encode(b"a" * 48).decode()
    blobs = [
        (row + "\n") * 20_000 + "-----END PRIVATE KEY-----",
        "-----BEGIN PRIVATE KEY-----\n" * 20_000,
        "-----BEGIN PRIVATE KEY-----\n" + (row + "\n") * 20_000,
        "-----END PRIVATE KEY-----\n" * 20_000,
        "x://" * 100_000 + "@",
        "x://a:" + "b1" * 200_000,
        "eyJ" * 200_000,
        "sk-" * 200_000,
        "_live_" * 100_000,
        ("-----BEGIN PRIVATE KEY-----" + " " * 50) * 5_000,
        "+" * 500_000 + "!-----END PRIVATE KEY-----",
        " " * 500_000 + "!-----END PRIVATE KEY-----",
        "-----BEGIN PRIVATE KEY-----Version:" * 15_000,
        ("-----BEGIN PRIVATE KEY-----" + "\n" * 9) * 15_000,
        ("a\n" * 9 + "-----END PRIVATE KEY-----") * 15_000,
        ("-----BEGIN PRIVATE KEY-----\n" + row + "\n") * 5_000,
        (row + "\n-----END PRIVATE KEY-----\n") * 5_000,
        "A=x" + " " * 500_000 + "y",
        "a" * 500_000 + "=",
        "a.b-" * 125_000,
        "password " * 60_000,
        "K='" * 160_000,
        "-----BEGIN CERTIFICATE-----" * 18_000,
        " eyJ" + "a.eyJ" * 100_000,
        ":_auth" + " " * 500_000,
    ]
    for blob in blobs:
        started = time.monotonic()
        mask(blob)
        places(blob, spans(blob), "a")
        without_cut_word(blob)
        values_in(blob.encode())
        assert time.monotonic() - started < 3, blob[:40]


@pytest.mark.parametrize(
    "path",
    [
        ".env", ".env.local", ".env.production", "apps/api/.env", "prod.env", ".ENV", "certs/server.pem", "server.key",
        "id_rsa", ".ssh/id_ed25519", ".ssh/config", "app.p12", "release.keystore", ".netrc", ".pypirc",
        ".env~", "secrets.dev.yaml",
        "id_rsa_prod", "config/env.production", ".env-prod", "server.pem.bak", "id_rsa.bak",
        "credentials.toml", "client_secret_123.json",
        "prod.tfvars.json", ".dev.vars",
        ".aws/credentials", ".docker/config.json", "service-account-prod.json", "secrets.yml", "terraform.tfstate",
        "prod.tfvars", "credentials.json", "AuthKey_X.p8",
    ],
)  # fmt: skip
def test_files_that_hold_secrets_cannot_be_read(path: str) -> None:
    assert "may hold secrets" in str(read_refusal(path))


@pytest.mark.parametrize(
    "path",
    [
        ".env.example", ".env.sample", "config/.env.template", "src/env.js", "src/secrets.ts", "lib/credentials.py",
        "src/.env.ts", "id_rsa.pub", "package.json", ".npmrc", "docs/secrets.md", "test/key.test.js", "src/key.js",
        "config.json", "environment.yml", ".", "public.crt", "src/credentials/index.js",
    ],
)  # fmt: skip
def test_source_and_templates_can_be_read(path: str) -> None:
    assert read_refusal(path) is None


@pytest.mark.parametrize("folder", ["", "src/", "credentials/", "secrets/"])
@pytest.mark.parametrize(
    "stem", ["credentials", "secrets", "id_rsa", ".env", "prod.env", "service-account", "master.key"]
)
def test_no_file_the_model_may_edit_is_refused(folder: str, stem: str) -> None:
    """A replayed edit must not be refused because of the name (workflows/dbos_setup.py)."""
    for suffix in [*WRITABLE_SUFFIXES, ".py", ".pyi"]:
        assert read_refusal(f"{folder}{stem}{suffix}") is None
