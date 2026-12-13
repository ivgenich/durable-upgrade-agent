"""GET /repos/{o}/{r}/tarball/{ref}: a gzip tar of the files at a commit, under one top folder like GitHub's.

Real GitHub answers 302 to codeload.github.com; the fake answers 200 directly (the client follows redirects).
"""

import io
import re
import tarfile

import httpx

from tests.fakes.wire import Ctx, Handler, not_found

_REPO = r"/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)"


def tarball(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = ctx.state.repo(f"{p['owner']}/{p['repo']}")
    if repo is None:
        return not_found()
    sha = repo.branches.get(p["ref"], p["ref"])
    commit = repo.commits.get(sha)
    if commit is None:
        return not_found()
    top = f"{p['owner']}-{p['repo']}-{sha[:7]}"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        root = tarfile.TarInfo(top)
        root.type = tarfile.DIRTYPE
        tar.addfile(root)
        for path, text in sorted(commit.files.items()):
            data = text.encode()
            info = tarfile.TarInfo(f"{top}/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return httpx.Response(200, content=buf.getvalue(), headers={"content-type": "application/x-gzip"})


ROUTES: list[tuple[str, str, re.Pattern[str], Handler]] = [
    ("GET", "rest.tarball", re.compile(rf"{_REPO}/tarball/(?P<ref>.+)"), tarball),
]
