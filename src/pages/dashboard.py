"""Host usage and the container list."""
import json

from nicegui import run, ui

import docker_service
import host_metrics
from components import UsageChart, do_container_action
from theme import CARD, DEFAULT_STATUS_COLOR, MUTED, STATUS_COLORS, frame

COLUMNS = [
    {"name": "name", "label": "Name", "field": "name", "sortable": True, "align": "left"},
    {"name": "status", "label": "Status", "field": "status", "sortable": True, "align": "left"},
    {"name": "image", "label": "Image", "field": "image", "sortable": True, "align": "left"},
    {"name": "ports", "label": "Ports", "field": "ports", "align": "left"},
    {"name": "actions", "label": "Actions", "field": "id", "align": "right"},
]

NAME_CELL = """
<q-td :props="props">
  <a :href="'/container/' + props.row.id" class="text-primary font-medium">{{ props.row.name }}</a>
  <div class="text-xs opacity-70">{{ props.row.project ? 'compose: ' + props.row.project : props.row.id }}</div>
</q-td>"""

STATUS_CELL = f"""
<q-td :props="props">
  <q-badge :color="({json.dumps(STATUS_COLORS).replace('"', "'")})[props.row.status] || '{DEFAULT_STATUS_COLOR}'">
    {{{{ props.row.status }}}}
  </q-badge>
  <div class="text-xs opacity-70 mt-1">{{{{ props.row.detail }}}}</div>
</q-td>"""


def action_button(action: str, icon: str, condition: str, color: str = "primary") -> str:
    label = action.capitalize()
    return f"""
  <q-btn v-if="{condition}" flat round dense icon="{icon}" color="{color}"
         :aria-label="'{label} ' + props.row.name" :disable="props.row.busy"
         @click="() => $parent.$emit('action', {{id: props.row.id, name: props.row.name, action: '{action}'}})">
    <q-tooltip>{label}</q-tooltip>
  </q-btn>"""


ACTIVE = "['running', 'restarting'].includes(props.row.status)"
ACTIONS_CELL = (
    '<q-td :props="props">'
    + action_button("start", "play_arrow", "['created', 'exited', 'dead'].includes(props.row.status)")
    + action_button("unpause", "play_arrow", "props.row.status === 'paused'")
    + action_button("stop", "stop", ACTIVE)
    + action_button("restart", "restart_alt", ACTIVE)
    + action_button("delete", "delete", "true", "negative")
    + "</q-td>"
)


@ui.page("/")
def dashboard_page() -> None:
    containers: list[dict] = []
    busy: set[str] = set()
    paused = False

    with frame("Containers", "/") as dark:
        with ui.row().classes("w-full gap-4 items-stretch"):
            def tile(title: str) -> ui.label:
                with ui.card().classes("flex-1 min-w-36 p-4 gap-1"):
                    ui.label(title).classes(f"text-sm {MUTED}")
                    return ui.label("–").classes("text-3xl font-semibold")

            cpu_label, memory_label = tile("Host CPU"), tile("Host memory")
            running_label, stopped_label = tile("Running"), tile("Not running")

        with ui.card().classes(CARD):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("Host usage").classes("text-base font-medium")
                pause_button = ui.button("Pause", icon="pause").props("flat dense no-caps")
            chart = UsageChart(dark, y_max=100)

        with ui.card().classes(CARD):
            with ui.row().classes("w-full items-center gap-4"):
                search = ui.input(placeholder="Search name, image or status").props("outlined dense clearable") \
                    .classes("w-72 max-w-full")
                running_only = ui.switch("Running only")
                ui.space()
                refresh_button = ui.button("Refresh", icon="refresh").props("flat no-caps")
                ui.button("Deploy", icon="add", on_click=lambda: ui.navigate.to("/deploy")).props("unelevated no-caps")
            error_label = ui.label().classes("text-negative")
            error_label.visible = False
            table = ui.table(columns=COLUMNS, rows=[], row_key="id", pagination=25).classes("w-full").props("flat")
            table.add_slot("body-cell-name", NAME_CELL)
            table.add_slot("body-cell-status", STATUS_CELL)
            table.add_slot("body-cell-actions", ACTIONS_CELL)
            table.add_slot("no-data", '<div class="p-4 opacity-70">No containers to show</div>')

    def show_rows() -> None:
        rows = docker_service.filter_containers(containers, search.value or "", running_only.value)
        table.rows = [{**r, "busy": r["id"] in busy} for r in rows]
        running = sum(c["status"] == "running" for c in containers)
        running_label.set_text(str(running))
        stopped_label.set_text(str(len(containers) - running))

    async def refresh() -> None:
        nonlocal containers
        try:
            containers = await run.io_bound(docker_service.list_containers)
        except docker_service.DOCKER_ERRORS as exc:
            # Shown in place, not as a toast, because this repeats every few seconds.
            error_label.set_text(f"Cannot reach Docker: {docker_service.error_text(exc)}")
            error_label.visible = True
            return
        error_label.visible = False
        show_rows()

    def show_usage() -> None:
        if host_metrics.history:
            _, cpu, memory = host_metrics.history[-1]
            cpu_label.set_text(f"{cpu:.1f}%")
            memory_label.set_text(f"{memory:.1f}%")
            chart.show(list(host_metrics.history))

    async def on_action(event) -> None:
        container_id, action = event.args["id"], event.args["action"]
        if container_id in busy:
            return
        busy.add(container_id)
        show_rows()
        try:
            await do_container_action(container_id, event.args["name"], action)
        finally:
            busy.discard(container_id)
            show_rows()
        await refresh()

    timers = [ui.timer(5.0, refresh), ui.timer(host_metrics.INTERVAL, show_usage)]

    def toggle_pause() -> None:
        nonlocal paused
        paused = not paused
        for timer in timers:
            timer.active = not paused
        pause_button.set_text("Resume" if paused else "Pause")
        pause_button.set_icon("play_arrow" if paused else "pause")

    table.on("action", on_action)
    search.on_value_change(show_rows)
    running_only.on_value_change(show_rows)
    refresh_button.on_click(refresh)
    pause_button.on_click(toggle_pause)
