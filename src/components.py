"""Reusable UI pieces."""
from collections import deque
from collections.abc import Callable
from pathlib import Path

from nicegui import run, ui

import docker_service
from theme import MUTED

# Categorical slots 1 and 2 of a colour-blind-checked palette: (light, dark).
CPU_COLOR = ("#257de0", "#338ced")
MEMORY_COLOR = ("#f47230", "#e76624")


async def confirm(title: str, detail: str, action: str) -> bool:
    with ui.dialog() as dialog, ui.card().classes("w-96 gap-3"):
        ui.label(title).classes("text-lg font-medium break-words max-w-full")
        ui.label(detail).classes(f"{MUTED} break-words max-w-full")
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat no-caps autofocus")
            ui.button(action, color="negative", on_click=lambda: dialog.submit(True)).props("unelevated no-caps")
    result = await dialog
    dialog.delete()
    return bool(result)


async def do_container_action(container_id: str, name: str, action: str) -> bool:
    """Confirm if destructive, run without blocking the UI, and report the outcome."""
    if action == "delete" and not await confirm(
        f"Delete {name}?",
        "The container is stopped if running, then removed with any data stored inside it. Named volumes are kept.",
        "Delete",
    ):
        return False
    try:
        message = await run.io_bound(docker_service.container_action, container_id, action)
    except docker_service.DOCKER_ERRORS as exc:
        ui.notify(f"Could not {action} {name}: {docker_service.error_text(exc)}", type="negative", multi_line=True)
        return False
    ui.notify(message, type="positive")
    return True


class UsageChart:
    """CPU and memory percentages on one axis."""

    def __init__(self, dark: ui.dark_mode, y_max: int | None = None) -> None:
        grid_line = {"lineStyle": {"color": "rgba(128,128,128,0.25)"}}
        text = {"color": "#808080"}

        def series(name: str) -> dict:
            return {"name": name, "type": "line", "showSymbol": False, "data": [], "lineStyle": {"width": 2}}

        self.chart = ui.echart({
            "animation": False,
            "tooltip": {"trigger": "axis"},
            "legend": {"data": ["CPU %", "Memory %"], "textStyle": text, "top": 0},
            "grid": {"left": 44, "right": 16, "top": 32, "bottom": 28},
            "xAxis": {"type": "category", "data": [], "axisLabel": text, "axisLine": grid_line},
            "yAxis": {"type": "value", "min": 0, "max": y_max, "axisLabel": text, "splitLine": grid_line},
            "series": [series("CPU %"), series("Memory %")],
        }).classes("w-full h-64")
        self._recolor(dark.value)
        dark.on_value_change(lambda e: self._recolor(e.value))

    def _recolor(self, dark: bool) -> None:
        self.chart.options["color"] = [CPU_COLOR[bool(dark)], MEMORY_COLOR[bool(dark)]]
        self.chart.options["tooltip"].update(
            backgroundColor="#262626" if dark else "#ffffff", textStyle={"color": "#efefef" if dark else "#191919"},
        )
        self.chart.update()

    def show(self, samples: list[tuple[str, float, float]]) -> None:
        times, cpu, memory = zip(*samples) if samples else ((), (), ())
        self.chart.options["xAxis"]["data"] = list(times)
        self.chart.options["series"][0]["data"] = list(cpu)
        self.chart.options["series"][1]["data"] = list(memory)
        self.chart.update()


class LogViewer:
    """A log box that worker threads can write to safely with `write`."""

    def __init__(self, title: str, height: str = "h-96") -> None:
        # Bounded, so a container that logs very fast cannot exhaust memory.
        self._pending: deque[str] = deque(maxlen=1000)
        self._stream: docker_service.LogStream | None = None
        with ui.card().classes("w-full p-4 gap-2"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.label(title).classes("text-base font-medium")
                ui.space()
                self.actions = ui.row().classes("gap-2")
                ui.button("Clear", icon="delete_sweep", on_click=self.clear).props("flat dense no-caps")
            self._log = ui.log(max_lines=1000).classes(f"w-full {height} font-mono text-xs bg-slate-950 text-slate-100")
        ui.timer(0.2, self._flush)
        self._client = ui.context.client
        self._client.on_delete(self.stop)

    def write(self, line: str) -> None:
        self._pending.append(line)

    def _flush(self) -> None:
        # Bounded, because lines may arrive while this loop is running.
        for _ in range(min(len(self._pending), 300)):
            self._log.push(self._pending.popleft() or " ")

    def clear(self) -> None:
        self._pending.clear()
        self._log.clear()

    def follow(self, container_id: str) -> None:
        self.stop()
        if self._client.is_deleted:  # the page was closed, so nothing would ever stop the stream
            return
        self._stream = docker_service.LogStream(container_id, self.write)

    def stop(self) -> None:
        if self._stream:
            self._stream.stop()
            self._stream = None


async def pick_path(
    start: str = "", *, folder: bool = False, accept: Callable[[str], bool] | None = None,
) -> str | None:
    """Browse the server's filesystem for a folder, or for a file whose name passes `accept`.

    Returns None if cancelled.
    """
    current = Path(start.strip()).expanduser() if start.strip() else Path.home()
    while not current.is_dir() and current != current.parent:
        current = current.parent

    def choose(path: Path) -> None:
        dialog.submit(str(path))

    def entry_button(path: Path, icon: str, action: Callable[[Path], None], label: str = "") -> None:
        ui.button(label or path.name, icon=icon, on_click=lambda: action(path)) \
            .props("flat dense no-caps align=left").classes("w-full")

    def show(directory: Path) -> None:
        nonlocal current
        current = directory.resolve()
        location.set_text(str(current))
        entries.clear()
        with entries:
            if current.parent != current:
                entry_button(current.parent, "arrow_upward", show, "Parent folder")
            try:
                items = sorted(((not p.is_dir(), p.name.lower(), p) for p in current.iterdir()), key=lambda i: i[:2])
            except OSError as exc:
                ui.label(f"Cannot open this folder: {exc.strerror}").classes("text-negative")
                return
            for is_file, _, path in items:
                if not is_file:
                    entry_button(path, "folder", show)
                elif not folder and (accept is None or accept(path.name)):
                    entry_button(path, "description", choose)

    with ui.dialog() as dialog, ui.card().classes("w-[38rem] max-w-full gap-3"):
        ui.label("Choose a folder" if folder else "Choose a file").classes("text-lg font-medium")
        location = ui.label().classes("text-sm font-mono break-all")
        entries = ui.column().classes("w-full h-80 overflow-y-auto gap-0 flex-nowrap")
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=dialog.close).props("flat no-caps")
            if folder:
                ui.button("Use this folder", on_click=lambda: choose(current)).props("unelevated no-caps")
    show(current)
    result = await dialog
    dialog.delete()
    return result
