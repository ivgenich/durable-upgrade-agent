"""Exact host names: the entries of DDRA_METRICS_HOSTS, and the name in a request's Host header.

No wildcards and no suffix rules anywhere: a name is either in the list, letter for letter (case aside), or it is
not. The list weakens the guard against DNS rebinding (app/host_check.py) for each name in it, so an entry that
could stand for more than one name, or that a scraper would never send, is an error and not a guess.
"""

import ipaddress
import re

_LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")  # `_`: compose allows it in service names
_HOST = re.compile(r"(\[[0-9a-f:.]+\]|[^\[\]:\s]+)(?::[0-9]*)?")
MAX_NAME = 253


def of_header(host: str) -> str | None:
    """The name in a Host header in lower case, its port dropped; None when it is not `name`, `name:port`,
    `[IPv6]` or `[IPv6]:port`. A trailing dot stays, so `ddra.` is not `ddra`. An IPv6 address comes back in its short
    form, so every way to write one address is the same name."""
    found = _HOST.fullmatch(host.strip(" \t").lower())
    if found is None:
        return None
    return _short_ipv6(found[1]) if found[1].startswith("[") else found[1]


def exact_names(value: str, setting: str) -> frozenset[str]:
    """The comma list `value` as exact names in lower case. ValueError names `setting` and the entry it refuses."""
    entries = (e.strip().lower() for e in value.split(","))
    return frozenset(_checked(e, setting) for e in entries if e)


def _checked(entry: str, setting: str) -> str:
    if why := _refused(entry):
        raise ValueError(f"{setting}: {entry!r} {why}")
    return _short_ipv6(entry) or entry


def _refused(entry: str) -> str | None:
    if "*" in entry or "?" in entry:
        return "is a wildcard; list each host name in full"
    if "/" in entry:
        return "is a URL or a path; give the host name alone, such as ddra"
    if entry.startswith("["):
        return None if entry.endswith("]") and _is_ip(entry[1:-1], 6) else "is not an IPv6 address in brackets"
    if ":" in entry:
        return "has a port, or is an IPv6 address without brackets; give the name alone (any port is accepted)"
    if entry.startswith(".") or entry.endswith("."):
        return "starts or ends with a dot; suffixes are not matched, so give the exact name"
    labels = entry.split(".")
    if len(entry) > MAX_NAME or not all(_LABEL.fullmatch(label) for label in labels):
        return "is not a host name"
    if labels[-1].isdigit() and not _is_ip(entry, 4):
        return "is not an IPv4 address"
    return None


def _short_ipv6(name: str) -> str | None:
    """`[address]` in the short form, or None when `name` is not an IPv6 address in brackets."""
    try:
        return f"[{ipaddress.IPv6Address(name[1:-1])}]" if name.startswith("[") and name.endswith("]") else None
    except ValueError:
        return None


def _is_ip(text: str, version: int) -> bool:
    try:
        found = ipaddress.ip_address(text)
    except ValueError:
        return False
    return found.version == version and not found.is_unspecified and "%" not in text
