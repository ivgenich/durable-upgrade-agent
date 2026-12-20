"""The machine the burst ran on: Mac model, CPU, RAM, Docker version and the Docker VM's share."""

import platform
import subprocess


def _out(*argv: str) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False)
    except OSError, subprocess.TimeoutExpired:
        return None
    return done.stdout.strip() or None


def describe() -> dict[str, object]:
    mem = _out("sysctl", "-n", "hw.memsize")
    vm = _out("docker", "info", "--format", "{{.NCPU}} {{.MemTotal}}")
    vm_cpus, vm_mem = [*vm.split(), None, None][:2] if vm else (None, None)
    return {
        "model": _out("sysctl", "-n", "hw.model"),
        "cpu": _out("sysctl", "-n", "machdep.cpu.brand_string"),
        "cpus": _out("sysctl", "-n", "hw.ncpu"),
        "ram_gib": round(int(mem) / 1024**3, 1) if mem and mem.isdigit() else None,
        "os": f"macOS {platform.mac_ver()[0]}" if platform.mac_ver()[0] else platform.platform(),
        "python": platform.python_version(),
        "docker_server": _out("docker", "version", "--format", "{{.Server.Version}}"),
        "docker_platform": _out("docker", "version", "--format", "{{.Server.Platform.Name}}"),
        "docker_vm_cpus": vm_cpus,
        "docker_vm_mem_gib": round(int(vm_mem) / 1024**3, 1) if vm_mem and vm_mem.isdigit() else None,
        "postgres": _out("docker", "exec", "ddra-spike-pg", "postgres", "--version"),
    }
