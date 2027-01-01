"""Wrapper around the `docker compose` command. Every function here blocks."""
from collections.abc import Callable
import json
from pathlib import Path
import subprocess

from docker_service import clean_line

ACTIONS = {
    "up": ["up", "-d"],
    "down": ["down"],  # never -v: named volumes hold data
    "restart": ["restart"],
    "logs": ["logs", "--no-color", "--tail", "200"],
}


class ComposeError(Exception):
    pass


def parse_projects(output: str) -> list[dict]:
    """Parse `docker compose ls --format json`."""
    return [
        {"name": p["Name"], "status": p.get("Status", ""),
         "files": [f for f in p.get("ConfigFiles", "").split(",") if f]}
        for p in json.loads(output or "[]") or []
    ]


def merge_projects(known: list[dict], added: dict[str, str]) -> list[dict]:
    """Combine projects Docker reports with files the user added ({path: project name})."""
    names = {p["name"] for p in known}
    projects = [{**p, "added": [f for f, n in added.items() if n == p["name"]]} for p in known]
    for path, name in added.items():
        if name not in names:
            names.add(name)
            projects.append({"name": name, "status": "not created", "files": [path], "added": [path]})
    return sorted(projects, key=lambda p: p["name"])


def command(project: dict, action: str) -> list[str]:
    files = project["files"]
    # Docker can still stop or show a project by name after its file has been moved.
    use_files = bool(files) and all(Path(f).is_file() for f in files)
    if action == "up" and not use_files:
        raise ComposeError(f"Compose file not found: {', '.join(files) or 'unknown'}")
    args = ["docker", "compose", "--ansi", "never", "--progress", "plain", "-p", project["name"]]
    for f in files if use_files else []:
        args += ["-f", f]
    return args + ACTIONS[action]


def _run(args: list[str]) -> str:
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ComposeError(str(exc)) from exc
    if done.returncode:
        raise ComposeError(done.stderr.strip() or f"docker compose exited with code {done.returncode}")
    return done.stdout


def list_projects() -> list[dict]:
    return parse_projects(_run(["docker", "compose", "ls", "-a", "--format", "json"]))


def project_name(path: str) -> str:
    """Check a compose file and return its project name."""
    return json.loads(_run(["docker", "compose", "-f", path, "config", "--format", "json"]))["name"]


def run_action(project: dict, action: str, log: Callable[[str], None]) -> None:
    """Run an action, passing each output line to `log`."""
    args = command(project, action)
    try:
        process = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace",
        )
    except OSError as exc:
        raise ComposeError(str(exc)) from exc
    with process:
        for line in process.stdout:
            log(clean_line(line))
    if process.returncode:
        raise ComposeError(f"docker compose {action} failed; see the output for details")
