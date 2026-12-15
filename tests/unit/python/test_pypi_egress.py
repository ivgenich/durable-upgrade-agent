"""A Python install's proxy tunnels to exactly pypi.org and files.pythonhosted.org on 443; npm's stays as it was."""

import pytest

from ddra.sandbox import egress_proxy
from ddra.sandbox.egress.proxy_program import DEFAULT_ALLOWED, refusal
from ddra.sandbox.egress_proxy import PYPI_HOSTS, EgressNames

PYPI = frozenset(PYPI_HOSTS)
RUN = "ddra:v1:acme/app:3:" + "a" * 40


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ("pypi.org:443", None),
        ("files.pythonhosted.org:443", None),
        ("registry.npmjs.org:443", "host"),
        ("upload.pypi.org:443", "host"),
        ("test.pypi.org:443", "host"),
        ("pypi.org.evil.test:443", "host"),
        ("files.pythonhosted.org:80", "port"),
        ("151.101.0.223:443", "ip-literal"),
    ],
)
def test_the_pypi_allowlist_is_exact(target: str, reason: str | None) -> None:
    assert refusal("CONNECT", target, PYPI) == reason


def test_npm_runs_keep_the_registry_only() -> None:
    assert frozenset({"registry.npmjs.org", "registry.yarnpkg.com"}) == DEFAULT_ALLOWED
    assert refusal("CONNECT", "pypi.org:443") == "host"
    assert refusal("CONNECT", "registry.npmjs.org:443") is None


def test_the_hosts_are_passed_after_the_program() -> None:
    names = EgressNames.for_run(RUN)
    argv = egress_proxy.proxy_argv(names, RUN, lifetime_s=60, source="SRC", hosts=PYPI_HOSTS)
    assert argv[-3:] == ["SRC", "pypi.org", "files.pythonhosted.org"]
    assert egress_proxy.proxy_argv(names, RUN, lifetime_s=60, source="SRC")[-1] == "SRC"


@pytest.mark.parametrize("host", ["-c", "pypi.org;id", "", "PyPI.org", "a b"])
def test_odd_host_arguments_are_refused(host: str) -> None:
    with pytest.raises(ValueError, match="invalid allowed host"):
        egress_proxy.proxy_argv(EgressNames.for_run(RUN), RUN, lifetime_s=60, source="S", hosts=(host,))
