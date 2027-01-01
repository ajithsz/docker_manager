"""One container: details, live usage and logs."""
from collections import deque
from datetime import datetime

from docker.errors import NotFound
from nicegui import run, ui

import docker_service
from components import LogViewer, UsageChart, do_container_action
from theme import CARD, MUTED, frame, status_color

ACTIONS = [  # action, icon, statuses it applies to (None: all)
    ("start", "play_arrow", {"created", "exited", "dead"}),
    ("unpause", "play_arrow", {"paused"}),
    ("stop", "stop", {"running", "restarting"}),
    ("restart", "restart_alt", {"running", "restarting"}),
    ("delete", "delete", None),
]


def format_time(value: str) -> str:
    if not value or value.startswith("0001"):
        return "-"
    return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M:%S")


@ui.page("/container/{container_id}")
def container_page(container_id: str) -> None:
    info: dict = {}
    samples: deque[tuple[str, float, float]] = deque(maxlen=60)
    reveal_env = False
    following = False
    action_running = False

    with frame("Container") as dark:
        missing = ui.label("This container no longer exists.").classes("text-lg")
        missing.visible = False
        body = ui.column().classes("w-full gap-4")
        with body:
            with ui.row().classes("w-full items-center gap-3"):
                title = ui.label("Loading…").classes("text-2xl font-semibold break-all")
                badge = ui.badge("")
                ui.space()
                buttons = {}
                for action, icon, _ in ACTIONS:
                    buttons[action] = ui.button(
                        action.capitalize(), icon=icon, color="negative" if action == "delete" else "primary",
                        on_click=lambda a=action: act(a),
                    ).props("outline no-caps")
                    buttons[action].visible = False
            error_label = ui.label().classes("text-negative break-words max-w-full")
            error_label.visible = False

            with ui.card().classes(CARD):
                ui.label("Usage").classes("text-base font-medium")
                usage_label = ui.label("Waiting for the first reading…").classes(MUTED)
                chart = UsageChart(dark)

            logs = LogViewer("Logs")
            with logs.actions:
                follow_button = ui.button(on_click=lambda: toggle_follow()).props("flat dense no-caps")

            @ui.refreshable
            def details() -> None:
                if not info:
                    return
                with ui.card().classes(CARD):
                    ui.label("Details").classes("text-base font-medium")
                    with ui.grid(columns="minmax(7rem, auto) 1fr").classes("w-full gap-x-6 gap-y-2"):
                        for label, value in [
                            ("ID", info["id"]),
                            ("Image", info["image"]),
                            ("Command", info["command"] or "-"),
                            ("Created", format_time(info["created"])),
                            ("Started", format_time(info["started"])),
                            ("Exit code", info["exit_code"] if info["status"] in ("exited", "dead") else "-"),
                            ("Restart policy", info["restart_policy"]),
                            ("Ports", "\n".join(info["ports"]) or "-"),
                            ("Mounts", "\n".join(info["mounts"]) or "-"),
                            ("Networks", ", ".join(info["networks"]) or "-"),
                        ]:
                            ui.label(label).classes(MUTED)
                            ui.label(str(value)).classes("break-all whitespace-pre-line")
                with ui.card().classes(CARD):
                    with ui.row().classes("w-full items-center justify-between"):
                        ui.label(f"Environment ({len(info['env'])})").classes("text-base font-medium")
                        ui.button(
                            "Hide values" if reveal_env else "Show values",
                            icon="visibility_off" if reveal_env else "visibility", on_click=toggle_env,
                        ).props("flat dense no-caps")
                    with ui.grid(columns="minmax(7rem, auto) 1fr").classes("w-full gap-x-6 gap-y-1 font-mono text-sm"):
                        for key, value in info["env"]:
                            ui.label(key).classes("break-all")
                            # Hidden values never leave the server.
                            ui.label(value if reveal_env else "••••••••").classes("break-all")

            details()

    def toggle_env() -> None:
        nonlocal reveal_env
        reveal_env = not reveal_env
        details.refresh()

    def set_following(value: bool) -> None:
        nonlocal following
        following = value
        follow_button.set_text("Stop following" if value else "Follow")
        follow_button.set_icon("stop_circle" if value else "play_circle")

    def toggle_follow() -> None:
        if following:
            logs.stop()
        else:
            logs.clear()
            logs.follow(container_id)
        set_following(not following)

    def show_missing() -> None:
        body.visible = False
        missing.visible = True
        logs.stop()
        for timer in timers:
            timer.cancel()

    def show_error(exc: Exception) -> None:
        error_label.set_text(f"Cannot read this container: {docker_service.error_text(exc)}")
        error_label.visible = True

    async def refresh() -> None:
        nonlocal info
        try:
            latest = await run.io_bound(docker_service.inspect_container, container_id)
        except NotFound:
            show_missing()
            return
        except docker_service.DOCKER_ERRORS as exc:
            show_error(exc)
            return
        error_label.set_text(latest["error"])
        error_label.visible = bool(latest["error"])
        if latest == info:
            return
        restarted = bool(info) and latest["started"] != info["started"]
        info = latest
        title.set_text(info["name"])
        badge.set_text(info["status"])
        badge.props(f"color={status_color(info['status'])}")
        for action, _, statuses in ACTIONS:
            buttons[action].visible = statuses is None or info["status"] in statuses
        details.refresh()
        if restarted and following:  # the old stream ended when the container stopped
            logs.clear()
            logs.follow(container_id)

    async def update_usage() -> None:
        if info.get("status") != "running":
            if info:
                usage_label.set_text("Not running")
            return
        try:
            usage = await run.io_bound(docker_service.container_usage, container_id)
        except NotFound:
            return  # refresh() handles removal
        except docker_service.DOCKER_ERRORS as exc:
            show_error(exc)
            return
        samples.append((datetime.now().strftime("%H:%M:%S"), usage["cpu_pct"], usage["mem_pct"]))
        usage_label.set_text(
            f"CPU {usage['cpu_pct']}% (100% = one core) · "
            f"Memory {usage['mem_used_mb']:,.1f} of {usage['mem_limit_mb']:,.0f} MB ({usage['mem_pct']}%)"
        )
        chart.show(list(samples))

    async def act(action: str) -> None:
        nonlocal action_running
        if action_running or not info:
            return
        action_running = True
        for button in buttons.values():
            button.disable()
        try:
            done = await do_container_action(container_id, info["name"], action)
        finally:
            action_running = False
            for button in buttons.values():
                button.enable()
        if done and action == "delete":
            ui.navigate.to("/")
        else:
            await refresh()

    timers = [ui.timer(3.0, refresh), ui.timer(3.0, update_usage)]
    logs.follow(container_id)
    set_following(True)
