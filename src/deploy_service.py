"""Validate a deployment, build its image and start its container."""
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import tempfile

from docker.errors import BuildError

import docker_service

TEMPLATES = Path(__file__).parent / "templates"
APP_TYPES = {
    "python": "Python app (project folder)",
    "jar": "Java (.jar file)",
    "angular": "Angular output (dist folder)",
}
DEFAULT_TAGS = {
    "python": "my-python-app:latest",
    "jar": "my-java-app:latest",
    "angular": "my-angular-app:latest",
}
PORT_EXAMPLES = {"python": "8000:8000", "jar": "8080:8080", "angular": "8080:80"}

NAME_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]+")
TAG_RE = re.compile(
    r"(?:[a-zA-Z0-9.-]+(?::\d+)?/)?"  # registry
    r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*"
    r"(?::[\w][\w.-]{0,127})?"
)
IGNORED = shutil.ignore_patterns("__pycache__", ".venv", "venv", ".git", "*.pyc", "node_modules")

PortMap = dict[str, list[int | tuple[str, int]]]


@dataclass
class DeployForm:
    app_type: str
    source: str
    tag: str
    entry_script: str = ""
    env_file: str = ""
    dockerfile: str = ""  # empty means the built-in template
    name: str = ""
    ports: str = ""


def to_path(text: str) -> Path:
    return Path(text.strip()).expanduser()


def parse_env_file(path_text: str) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path_text.strip():
        return env
    for raw in to_path(path_text).read_text(encoding="utf-8").splitlines():
        line = raw.strip().removeprefix("export ").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        env[key] = value
    return env


def parse_ports(spec: str) -> PortMap:
    """Parse '8080:80, 127.0.0.1:9000:9000/udp' into the Docker SDK's port mapping."""
    result: PortMap = {}
    for item in filter(None, (part.strip() for part in spec.split(","))):
        mapping, _, proto = item.partition("/")
        proto = proto.lower() or "tcp"
        parts = mapping.split(":")
        if len(parts) not in (2, 3) or proto not in ("tcp", "udp"):
            raise ValueError(f"'{item}' is not HOST:CONTAINER, e.g. 8080:80")
        try:
            host, target = int(parts[-2]), int(parts[-1])
        except ValueError:
            raise ValueError(f"'{item}' has a port that is not a number") from None
        if not (1 <= host <= 65535 and 1 <= target <= 65535):
            raise ValueError(f"'{item}' has a port outside 1-65535")
        if (host, proto) in host_ports(result):
            raise ValueError(f"Host port {host}/{proto} is listed twice")
        result.setdefault(f"{target}/{proto}", []).append((parts[0], host) if len(parts) == 3 else host)
    return result


def host_ports(ports: PortMap) -> set[tuple[int, str]]:
    return {
        (b[1] if isinstance(b, tuple) else b, target.split("/")[1])
        for target, bindings in ports.items() for b in bindings
    }


def validate(form: DeployForm, containers: list[dict]) -> dict[str, str]:
    """Return {field name: problem}; empty when the form can be deployed."""
    errors: dict[str, str] = {}

    source = to_path(form.source)
    if not form.source.strip():
        errors["source"] = "Choose what to deploy"
    elif not source.exists():
        errors["source"] = "This path does not exist"
    elif form.app_type == "jar" and not (source.is_file() and source.suffix.lower() == ".jar"):
        errors["source"] = "Choose a .jar file"
    elif form.app_type != "jar" and not source.is_dir():
        errors["source"] = "Choose a folder"
    elif form.app_type == "python":
        entry = form.entry_script.strip()
        if not entry:
            errors["entry_script"] = "Enter the script to run"
        elif not (source / entry).resolve().is_relative_to(source.resolve()):
            errors["entry_script"] = "The script must be inside the source folder"
        elif not (source / entry).is_file():
            errors["entry_script"] = "Not found in the source folder"

    if form.dockerfile.strip() and not to_path(form.dockerfile).is_file():
        errors["dockerfile"] = "This file does not exist"

    if form.env_file.strip():
        try:
            parse_env_file(form.env_file)
        except (OSError, UnicodeDecodeError):
            errors["env_file"] = "This file cannot be read"

    if not TAG_RE.fullmatch(form.tag.strip()):
        errors["tag"] = "Use lowercase name:tag, e.g. my-app:latest"

    name = form.name.strip()
    if name and not NAME_RE.fullmatch(name):
        errors["name"] = "Use at least 2 letters, digits, '_', '.' or '-'"
    elif name and any(c["name"] == name for c in containers):
        errors["name"] = "A container with this name already exists"

    try:
        wanted = host_ports(parse_ports(form.ports))
    except ValueError as exc:
        errors["ports"] = str(exc)
    else:
        for c in containers:
            clash = wanted & set(c["host_ports"])
            if clash:
                errors["ports"] = f"Host port {min(clash)[0]} is already used by {c['name']}"
                break
    return errors


def ignore_files(directory: str, names: list[str]) -> set[str]:
    """Skip caches and virtual environments, whatever the environment is called."""
    return set(IGNORED(directory, names)) | {n for n in names if (Path(directory) / n / "pyvenv.cfg").is_file()}


def prepare_context(form: DeployForm, context: Path) -> dict[str, str]:
    """Fill the build context and return the build arguments."""
    source = to_path(form.source)
    if form.app_type == "jar":
        shutil.copy2(source, context / source.name)
        buildargs = {"JAR_FILE": source.name}
    elif form.app_type == "angular":
        shutil.copytree(source, context / "dist_output")
        buildargs = {"DIST_DIR": "dist_output"}
    elif form.app_type == "python":
        shutil.copytree(source, context, dirs_exist_ok=True, ignore=ignore_files, ignore_dangling_symlinks=True)
        buildargs = {"ENTRY_SCRIPT": form.entry_script.strip()}
    else:
        raise ValueError(f"Unsupported app type: {form.app_type}")
    dockerfile = to_path(form.dockerfile) if form.dockerfile.strip() else TEMPLATES / f"Dockerfile.{form.app_type}"
    shutil.copy2(dockerfile, context / "Dockerfile")  # last, so it wins over one in the source
    return buildargs


def build_image(context: Path, tag: str, buildargs: dict[str, str], log: Callable[[str], None]) -> None:
    for chunk in docker_service.client().api.build(
        path=str(context), dockerfile="Dockerfile", tag=tag, buildargs=buildargs, rm=True, forcerm=True, decode=True,
    ):
        if "error" in chunk:
            raise BuildError(chunk["error"].strip(), build_log=[chunk])
        if "stream" in chunk:
            for line in chunk["stream"].splitlines():
                if line.strip():
                    log(docker_service.clean_line(line))
        elif "status" in chunk and not chunk.get("progressDetail"):  # skip per-layer download ticks
            log(" ".join(filter(None, (chunk.get("id"), chunk["status"].strip()))))


def deploy(form: DeployForm, log: Callable[[str], None]) -> tuple[str, str]:
    """Build and start. Returns (container id, container name)."""
    tag = form.tag.strip()
    environment, ports = parse_env_file(form.env_file), parse_ports(form.ports)

    with tempfile.TemporaryDirectory(prefix="docker-ui-build-") as tmp:
        context = Path(tmp)
        log("--- Copying source ---")
        buildargs = prepare_context(form, context)
        if form.app_type == "python" and (context / ".env").is_file():
            log("WARNING: the source folder's .env file is being copied into the image")
        log(f"--- Building image {tag} ---")
        build_image(context, tag, buildargs, log)

    log("--- Starting container ---")
    container = docker_service.client().containers.create(
        tag, name=form.name.strip() or None, environment=environment, ports=ports, detach=True,
    )
    try:
        container.start()
    except docker_service.DOCKER_ERRORS:
        # Typically a host port taken by another program. Remove the container just
        # created, or its name would block the next attempt.
        container.remove(force=True)
        raise
    log(f"--- Started {container.name} ({container.short_id}) ---")
    return container.short_id, container.name
