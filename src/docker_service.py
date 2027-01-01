"""Docker SDK access. Every function here blocks: call it through nicegui.run.io_bound."""
from collections.abc import Callable, Iterable
from functools import lru_cache
import re
import threading

import docker
from docker.errors import DockerException, NotFound
from requests.exceptions import RequestException

# docker-py lets some requests errors (such as timeouts) escape unwrapped.
DOCKER_ERRORS = (DockerException, RequestException)

COMPOSE_PROJECT_LABEL = "com.docker.compose.project"
COMPOSE_SERVICE_LABEL = "com.docker.compose.service"
UNTAGGED = "<none>:<none>"
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


@lru_cache(maxsize=1)
def client() -> docker.DockerClient:
    return docker.from_env()


@lru_cache(maxsize=1)
def stream_client() -> docker.DockerClient:
    """No read timeout: a quiet container must not end its log stream."""
    return docker.from_env(timeout=None)


def error_text(exc: BaseException) -> str:
    return str(getattr(exc, "explanation", None) or exc)


# --- containers ---------------------------------------------------------------

def format_ports(ports: Iterable[dict]) -> str:
    """Format the port list of the containers API, merging IPv4/IPv6 duplicates."""
    seen: dict[str, None] = {}
    for p in sorted(ports, key=lambda p: (p.get("PrivatePort", 0), p.get("PublicPort", 0))):
        target = f"{p.get('PrivatePort')}/{p.get('Type', 'tcp')}"
        seen[f"{p['PublicPort']}→{target}" if p.get("PublicPort") else target] = None
    return ", ".join(seen) or "-"


def list_containers() -> list[dict]:
    """All containers, using one API call rather than one per container."""
    rows = []
    for c in client().api.containers(all=True):
        labels = c.get("Labels") or {}
        ports = c.get("Ports") or []
        rows.append({
            "id": c["Id"][:12],
            "name": (c.get("Names") or ["/" + c["Id"][:12]])[0].lstrip("/"),
            "image": c.get("Image", ""),
            "image_id": c.get("ImageID", ""),
            "status": c.get("State", "unknown"),
            "detail": c.get("Status", ""),
            "ports": format_ports(ports),
            "host_ports": sorted({(p["PublicPort"], p.get("Type", "tcp")) for p in ports if p.get("PublicPort")}),
            "project": labels.get(COMPOSE_PROJECT_LABEL, ""),
            "service": labels.get(COMPOSE_SERVICE_LABEL, ""),
        })
    return sorted(rows, key=lambda r: r["name"].lower())


def filter_containers(rows: list[dict], query: str = "", running_only: bool = False) -> list[dict]:
    query = query.strip().lower()
    return [
        r for r in rows
        if (not running_only or r["status"] == "running")
        and query in f"{r['name']} {r['id']} {r['image']} {r['status']} {r['project']}".lower()
    ]


def container_action(container_id: str, action: str) -> str:
    """Run start/stop/restart/unpause/delete and return a message for the user."""
    c = client().containers.get(container_id)
    if action == "start":
        c.start()
        return f"Started {c.name}"
    if action == "stop":
        c.stop(timeout=10)
        return f"Stopped {c.name}"
    if action == "restart":
        c.restart(timeout=10)
        return f"Restarted {c.name}"
    if action == "unpause":
        c.unpause()
        return f"Resumed {c.name}"
    if action == "delete":
        c.remove(force=c.status in ("running", "paused", "restarting"))
        return f"Deleted {c.name}"
    raise ValueError(f"Unknown action: {action}")


def inspect_container(container_id: str) -> dict:
    a = client().api.inspect_container(container_id)
    state, config, host = a.get("State", {}), a.get("Config", {}), a.get("HostConfig", {})
    ports = []
    for target, bindings in ((a.get("NetworkSettings") or {}).get("Ports") or {}).items():
        ports += [f"{b.get('HostIp') or '*'}:{b.get('HostPort')} → {target}" for b in bindings or []] or [target]
    return {
        "id": a["Id"][:12],
        "name": a["Name"].lstrip("/"),
        "image": config.get("Image", ""),
        "status": state.get("Status", "unknown"),
        "exit_code": state.get("ExitCode"),
        "error": state.get("Error", ""),
        "created": a.get("Created", ""),
        "started": state.get("StartedAt", ""),
        "command": " ".join([a.get("Path", ""), *(a.get("Args") or [])]).strip(),
        "restart_policy": (host.get("RestartPolicy") or {}).get("Name") or "no",
        "ports": ports,
        "mounts": [
            f"{m.get('Name') or m.get('Source')} → {m.get('Destination')}{'' if m.get('RW', True) else ' (read-only)'}"
            for m in a.get("Mounts") or []
        ],
        "networks": list(((a.get("NetworkSettings") or {}).get("Networks") or {})),
        "env": [tuple(e.partition("=")[::2]) for e in config.get("Env") or []],
    }


def compute_usage(stats: dict) -> dict:
    """CPU %, memory % and memory MB from a stats sample, matching the Docker CLI."""
    cpu, pre = stats.get("cpu_stats") or {}, stats.get("precpu_stats") or {}
    cpu_usage, pre_usage = cpu.get("cpu_usage") or {}, pre.get("cpu_usage") or {}
    cpu_delta = cpu_usage.get("total_usage", 0) - pre_usage.get("total_usage", 0)
    system_delta = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
    cpus = cpu.get("online_cpus") or len(cpu_usage.get("percpu_usage") or []) or 1
    cpu_pct = cpu_delta / system_delta * cpus * 100 if system_delta > 0 and cpu_delta > 0 else 0.0

    mem = stats.get("memory_stats") or {}
    used, limit = mem.get("usage", 0), mem.get("limit", 0)
    detail = mem.get("stats") or {}
    # Page cache is reclaimable, so it does not count as used: cgroup v2 key, then v1 keys.
    cache = detail.get("inactive_file") or detail.get("total_inactive_file") or detail.get("cache") or 0
    if cache < used:
        used -= cache
    return {
        "cpu_pct": round(cpu_pct, 1),
        "mem_pct": round(used / limit * 100, 1) if limit else 0.0,
        "mem_used_mb": round(used / 1024**2, 1),
        "mem_limit_mb": round(limit / 1024**2, 1),
    }


def container_usage(container_id: str) -> dict:
    """Takes 1-2 seconds: Docker waits for a second sample to work out CPU use."""
    return compute_usage(client().api.stats(container_id, stream=False))


# --- images -------------------------------------------------------------------

def image_rows(images: list[dict], containers: list[dict]) -> list[dict]:
    """One row per tag, because deleting removes a tag when an image has several."""
    used_by: dict[str, list[str]] = {}
    for c in containers:
        used_by.setdefault(c["image_id"], []).append(c["name"])
    rows = []
    for i in images:
        tags = [t for t in i.get("RepoTags") or [] if t != UNTAGGED]
        for tag in tags or [None]:
            rows.append({
                "key": tag or i["Id"],
                "tag": tag or "(untagged)",
                "id": i["Id"].removeprefix("sha256:")[:12],
                "size": i.get("Size", 0),
                "created": i.get("Created", 0),
                "used_by": ", ".join(used_by.get(i["Id"], [])),
                "shared": len(tags) > 1,
                "dangling": not tags,
            })
    return sorted(rows, key=lambda r: (r["dangling"], r["tag"].lower()))


def list_images() -> list[dict]:
    return image_rows(client().api.images(), list_containers())


def delete_image(key: str) -> None:
    client().images.remove(key)


def prune_dangling() -> tuple[int, int]:
    """Remove untagged, unused images. Returns (layers deleted, bytes freed)."""
    result = client().images.prune(filters={"dangling": True})
    return len(result.get("ImagesDeleted") or []), result.get("SpaceReclaimed") or 0


# --- log streaming ------------------------------------------------------------

class LogStream:
    """Follows a container's logs on its own thread, passing whole lines to `on_line`."""

    def __init__(self, container_id: str, on_line: Callable[[str], None], tail: int = 200) -> None:
        self._id, self._on_line, self._tail = container_id, on_line, tail
        self._stopped = threading.Event()
        self._stream = None
        # A dedicated thread: a followed log can last for hours and must not
        # occupy the pool that serves every other Docker call.
        threading.Thread(target=self._run, daemon=True, name=f"logs-{container_id}").start()

    def stop(self) -> None:
        self._stopped.set()
        if self._stream is not None:
            try:
                self._stream.close()
            except Exception:  # noqa: BLE001  the socket may already be gone
                pass

    def _run(self) -> None:
        try:
            self._stream = stream_client().containers.get(self._id).logs(stream=True, follow=True, tail=self._tail)
            if self._stopped.is_set():
                self._stream.close()
                return
            for line in split_lines(self._stream):
                if self._stopped.is_set():
                    return
                self._on_line(line)
            if not self._stopped.is_set():
                self._on_line("--- Log ended (container stopped) ---")
        except NotFound:
            self._report("--- Container no longer exists ---")
        except Exception as exc:  # noqa: BLE001  closing the socket raises various errors
            self._report(f"--- Log stream failed: {error_text(exc)} ---")

    def _report(self, message: str) -> None:
        if not self._stopped.is_set():
            self._on_line(message)


def split_lines(chunks: Iterable[bytes]) -> Iterable[str]:
    """Reassemble lines: Docker may split a line, or a UTF-8 character, across chunks."""
    buffer = b""
    for chunk in chunks:
        *lines, buffer = (buffer + chunk).split(b"\n")
        for line in lines:
            yield clean_line(line)
    if buffer:
        yield clean_line(buffer)


def clean_line(line: bytes | str) -> str:
    text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else line
    # A progress bar redraws itself with carriage returns; keep only its last state.
    return ANSI.sub("", text.rstrip("\r\n")).rsplit("\r", 1)[-1]
