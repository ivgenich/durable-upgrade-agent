"""A registry for sandbox tests that runs inside the test container on 127.0.0.1:8080, so they need no network.

`publish` writes a package's tarball and packument under `www`; SERVER serves any file there by its base name.
`run_in_node` copies `repo` into a hardened container (`--network none`, read-only, no capabilities), starts the
server, then runs a script there.
"""

import base64
import hashlib
import io
import json
import subprocess
import tarfile
import uuid
from pathlib import Path

URL = "http://127.0.0.1:8080"
SERVER = """
const http = require('http'), fs = require('fs'), path = require('path');
http.createServer((req, res) => {
  const file = path.join('/src/www', path.basename(req.url.split('?')[0]));
  if (!fs.existsSync(file)) { res.writeHead(404); return res.end(); }
  res.writeHead(200); res.end(fs.readFileSync(file));
}).listen(8080, '127.0.0.1', () => fs.writeFileSync('/tmp/up', ''));
"""


def tgz(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def sri(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


def manifest(name: str, version: str, **extra: object) -> str:
    return json.dumps({"name": name, "version": version, **extra})


def publish(www: Path, name: str, version: str, files: dict[str, str]) -> tuple[str, str]:
    """Write the tarball and add the version to the package's packument; returns (tarball URL, integrity)."""
    data = tgz(files)
    www.mkdir(parents=True, exist_ok=True)
    (www / f"{name}-{version}.tgz").write_bytes(data)
    url = f"{URL}/{name}-{version}.tgz"
    doc = json.loads(files["package/package.json"])
    path = www / name
    versions: dict[str, object] = json.loads(path.read_text())["versions"] if path.exists() else {}
    versions[version] = {**doc, "dist": {"tarball": url, "integrity": sri(data)}}
    path.write_text(json.dumps({"name": name, "versions": versions, "dist-tags": {"latest": version}}))
    return url, sri(data)


def run_in_node(
    src: Path, image: str, script: str, env: tuple[tuple[str, str], ...] = (), volume: str | None = None
) -> tuple[int, str]:
    """Run `script` in /sandbox/repo with the registry up; returns (its exit code, output). /sandbox is a tmpfs
    holding a copy of src/repo, or `volume` (a deps volume already filled, as sandbox.volumes.fill does)."""
    (src / "server.js").write_text(SERVER)
    copy = "" if volume else "cp -a /src/repo /sandbox/repo && "
    unpack = "tar -xf - -C /src && "  # no bind mount: the same on a local and a remote engine (docs/REMOTE-SANDBOX.md)
    full = (
        f"{unpack}{copy}cd /sandbox/repo && (node /src/server.js &) &&"
        " for i in $(seq 50); do [ -f /tmp/up ] && break; sleep 0.1; done;"
        f" ( {script} ); rc=$?; echo ddra-rc=$rc"
    )
    flags = ["--rm", "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    sandbox = ["-v", f"{volume}:/sandbox"] if volume else ["--tmpfs", "/sandbox:exec,uid=10001"]
    flags += ["--user", "10001:10001", *sandbox, "--tmpfs", "/tmp:exec,uid=10001"]  # noqa: S108 (the container's own tmpfs)
    flags += ["--name", f"ddra-test-localreg-{uuid.uuid4().hex[:8]}", "-e", "HOME=/sandbox"]
    flags += ["-i", "--tmpfs", "/src:exec,uid=10001"]  # src arrives as a tar on stdin
    for key, value in env:
        flags += ["-e", f"{key}={value}"]
    argv = ["docker", "run", *flags, image, "sh", "-c", full]
    proc = subprocess.run(argv, input=_tar(src), capture_output=True, timeout=300)
    out = proc.stdout.decode(errors="replace") + proc.stderr.decode(errors="replace")
    rc = int(out.rsplit("ddra-rc=", 1)[1].split()[0]) if "ddra-rc=" in out else -1
    return rc, out


def dump_installed(after: str = "") -> str:
    """Shell that prints `ddra-json=` and a JSON map (path -> text) of every node_modules package.json, plus the
    installer's record (node_modules/.package-lock.json or .yarn-integrity) when there is one."""
    js = (
        "const fs=require('fs'),p=require('path'),o={};"
        "(function w(d){for(const e of fs.readdirSync(d,{withFileTypes:true})){const f=p.join(d,e.name);"
        "if(e.isDirectory())w(f);else if(e.name==='package.json'&&f.includes('node_modules/'))"
        "o[f]=fs.readFileSync(f,'utf8');}})('node_modules');"
        "for(const r of ['node_modules/.package-lock.json','node_modules/.yarn-integrity'])"
        "if(fs.existsSync(r))o[r]=fs.readFileSync(r,'utf8');"
        "process.stdout.write('ddra-json='+JSON.stringify(o)+'\\n')"
    )
    return f'{after}node -e "{js}"'


def installed_from(out: str) -> dict[str, bytes]:
    line = out.split("ddra-json=", 1)[1].split("\n", 1)[0]
    return {k: v.encode() for k, v in json.loads(line).items()}


def _tar(src: Path) -> bytes:
    """`src` as a tar for the container's own /src, sent on stdin."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        tar.add(src, arcname=".")
    return buf.getvalue()
