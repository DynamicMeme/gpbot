"""Host and Docker information for /status and alerts.

Docker access is optional: mount /var/run/docker.sock into the container (or point DOCKER_HOST
at a docker-socket-proxy, e.g. tcp://docker-socket-proxy:2375). Only read-only GET requests are made.

Disks are configured with STATUS_DISKS="Array=/host/user,Cache=/host/cache", where each path is a
host directory mounted read-only into the container.
"""
import os
from dataclasses import dataclass
from urllib.parse import urlparse

import aiohttp


@dataclass
class Container:
    name: str
    state: str          # running, exited, restarting, paused, created, dead
    status: str         # human text, e.g. "Up 2 hours (healthy)"

    @property
    def running(self) -> bool:
        return self.state == "running"

    @property
    def unhealthy(self) -> bool:
        return "(unhealthy)" in self.status


@dataclass
class Disk:
    label: str
    total: int
    used: int

    @property
    def percent(self) -> float:
        return 100 * self.used / self.total if self.total else 0.0


class DockerUnavailable(Exception):
    pass


def docker_configured() -> bool:
    host = os.getenv("DOCKER_HOST", "")
    if host:
        return True
    return os.path.exists("/var/run/docker.sock")


async def list_containers() -> list[Container]:
    host = os.getenv("DOCKER_HOST", "") or "unix:///var/run/docker.sock"
    parsed = urlparse(host)
    if parsed.scheme == "unix":
        if not os.path.exists(parsed.path):
            raise DockerUnavailable("Docker socket not mounted")
        connector = aiohttp.UnixConnector(path=parsed.path)
        base = "http://docker"
    elif parsed.scheme in ("tcp", "http"):
        connector = None
        base = f"http://{parsed.netloc}"
    else:
        raise DockerUnavailable(f"Unsupported DOCKER_HOST {host!r}")
    try:
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(f"{base}/containers/json", params={"all": "1"},
                                   timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status != 200:
                    raise DockerUnavailable(f"Docker API returned {resp.status}")
                data = await resp.json()
    except aiohttp.ClientError as e:
        raise DockerUnavailable(str(e)) from e
    containers = [
        Container(name=(c.get("Names") or ["/?"])[0].lstrip("/"), state=c.get("State", "?"), status=c.get("Status", ""))
        for c in data
    ]
    return sorted(containers, key=lambda c: c.name.lower())


def configured_disks() -> list[tuple[str, str]]:
    spec = os.getenv("STATUS_DISKS", "").strip()
    out = []
    for part in spec.split(","):
        if "=" in part:
            label, path = part.split("=", 1)
            out.append((label.strip(), path.strip()))
    return out


def disk_usage() -> list[Disk]:
    disks = []
    for label, path in configured_disks():
        try:
            st = os.statvfs(path)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        disks.append(Disk(label=label, total=total, used=total - free))
    return disks


def host_uptime_seconds() -> float | None:
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError):
        return None


def load_average() -> tuple[float, float, float] | None:
    try:
        return os.getloadavg()
    except OSError:
        return None


def memory() -> tuple[int, int] | None:
    """(used_bytes, total_bytes) for the host."""
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                key, value = line.split(":", 1)
                info[key] = int(value.split()[0]) * 1024
        return info["MemTotal"] - info["MemAvailable"], info["MemTotal"]
    except (OSError, KeyError, ValueError):
        return None


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(n) < 1024 or unit == "PB":
            return f"{n:.1f} {unit}" if unit not in ("B", "KB") else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"
