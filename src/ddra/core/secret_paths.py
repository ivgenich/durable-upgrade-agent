"""Files of the repository the model may not read, because their purpose is to hold a secret: `.env`, private keys,
credential files, key stores.

By name only, and only data files: a source file is never refused, whatever it is called, since the repair may need
it. A secret inside any other file is the job of core/secret_text.py, which masks the forms it knows. Templates that
are meant to be committed (`.env.example`) can be read.

This limits what is sent to the model. It is no wall inside the sandbox: a test, or code the model writes, can still
open the file there, and its output goes back to the model (masked as above).
"""

import re
from pathlib import PurePosixPath

_TEMPLATE = re.compile(r"\.(?:example|sample|template|tmpl|dist|defaults?|schema)$")
_ENV = re.compile(r"^(?:\.env(?:rc)?|\.dev\.vars|[\w-]+\.env)(?:[._-][\w.-]+)?$")
_COPY = re.compile(r"(?:~|\.(?:bak|old|orig|save|swp|copy|backup))$")  # an editor's or a person's copy
_SOURCE = re.compile(r"\.(?:[cm]?[jt]sx?|pyi?|vue|svelte|md|rst)$")
SUFFIXES = frozenset(
    {".pem", ".key", ".p8", ".p12", ".pfx", ".pk8", ".ppk", ".jks", ".keystore", ".kdb", ".kdbx", ".asc", ".gpg"}
    | {".tfvars", ".tfstate"}
)
NAMES = frozenset(
    {
        ".netrc",
        "_netrc",
        ".pgpass",
        ".my.cnf",
        ".pypirc",
        ".git-credentials",
        ".htpasswd",
        ".dockercfg",
        ".dockerconfigjson",
        ".vault-token",
        ".vault_pass",
        "credentials",
        "master.key",
        "kubeconfig",
    }
)
_NAMED = re.compile(
    r"^id_(?:rsa|dsa|ecdsa|ed25519)(?:[_-][\w-]+)?$"
    r"|^env\.(?:local|prod|production|dev|development|staging|test)$"
    r"|^(?:secrets?|credentials?)(?:\.[\w-]+)?\.(?:json|ya?ml|toml|ini|env|txt|csv|xml|properties)$"
    r"|\.tfvars\.json$|_credentials\.json$"
    r"|^(?:service[-_]?account|firebase-adminsdk|gcp[-_]?key|client[-_]?secret)[\w.-]*\.json$"
)
_IN_DIR = frozenset({(".docker", "config.json"), (".kube", "config"), (".aws", "config")})


def read_refusal(rel: str) -> str | None:
    """Why the model may not read this normalised path, or None. The reason is shown to the model."""
    parts = [p.casefold() for p in PurePosixPath(rel).parts]
    if not parts:
        return None
    name = _COPY.sub("", parts[-1])
    if _TEMPLATE.search(name) or _SOURCE.search(name):
        return None
    held = (
        _ENV.search(name)
        or name in NAMES
        or _NAMED.search(name)
        or PurePosixPath(name).suffix in SUFFIXES
        or (len(parts) > 1 and (parts[-2], name) in _IN_DIR)
        or ".ssh" in parts[:-1]
    )
    return refusal_text(rel) if held else None


def refusal_text(rel: str) -> str:
    return f"{rel} may hold secrets, so it cannot be read; work without it"
