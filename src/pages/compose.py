"""Docker Compose projects."""
from nicegui import app, run, ui

import compose_service
from compose_service import ComposeError
import docker_service
from components import LogViewer, confirm, pick_path
from theme import CARD, MUTED, frame, status_color


@ui.page("/compose")
def compose_page() -> None:
    projects: list[dict] = []
    services: dict[str, list[dict]] = {}
    busy = ""  # name of the project an action is running on
    loaded = False

    def added_files() -> dict[str, str]:
        return app.storage.general.setdefault("compose_files", {})

    with frame("Compose", "/compose"), ui.column().classes("w-full gap-4") as page:
        with ui.row().classes("w-full items-center"):
            ui.label("Compose projects").classes("text-xl font-semibold")
            ui.space()
            ui.button("Add compose file", icon="add", on_click=lambda: add_file()).props("unelevated no-caps")
        error_label = ui.label().classes("text-negative break-words max-w-full")
        error_label.visible = False

        @ui.refreshable
        def project_list() -> None:
            if not projects:
                ui.label("No projects yet. Add a compose file to start one." if loaded else "Loading…").classes(MUTED)
            for project in projects:
                show_project(project)

        def show_project(project: dict) -> None:
            containers = services.get(project["name"], [])
            with ui.card().classes(CARD):
                with ui.row().classes("w-full items-center gap-3"):
                    ui.label(project["name"]).classes("text-lg font-medium")
                    ui.label(project["status"]).classes(MUTED)
                    if busy == project["name"]:
                        ui.spinner(size="sm")
                    ui.space()

                    def button(label: str, icon: str, handler, enabled: bool = True, color: str = "primary") -> None:
                        ui.button(label, icon=icon, on_click=handler, color=color).props("flat dense no-caps") \
                            .set_enabled(enabled and not busy)

                    button("Up", "play_arrow", lambda: act(project, "up"))
                    button("Restart", "restart_alt", lambda: act(project, "restart"), bool(containers))
                    button("Logs", "article", lambda: act(project, "logs"), bool(containers))
                    button("Down", "stop", lambda: act(project, "down"), bool(containers), "negative")
                    if project["added"] and not containers:
                        button("Remove from list", "close", lambda: forget(project))
                ui.label(", ".join(project["files"])).classes(f"text-sm font-mono break-all {MUTED}")
                for c in containers:
                    with ui.row().classes("items-center gap-3"):
                        ui.badge(c["status"], color=status_color(c["status"]))
                        ui.link(c["service"] or c["name"], f"/container/{c['id']}")
                        ui.label(c["ports"]).classes(f"text-sm {MUTED}")

        project_list()
        logs = LogViewer("Output", "h-72")

    async def refresh() -> None:
        nonlocal projects, services, loaded
        try:
            known = await run.io_bound(compose_service.list_projects)
            containers = await run.io_bound(docker_service.list_containers)
        except (ComposeError, *docker_service.DOCKER_ERRORS) as exc:
            error_label.set_text(f"Cannot list projects: {docker_service.error_text(exc)}")
            error_label.visible = True
            return
        error_label.visible = False
        latest = compose_service.merge_projects(known, added_files())
        grouped: dict[str, list[dict]] = {}
        for c in containers:
            if c["project"]:
                # Leave out "Up 5 seconds" text, which would redraw the list on every refresh.
                grouped.setdefault(c["project"], []).append({k: v for k, v in c.items() if k != "detail"})
        if loaded and latest == projects and grouped == services:
            return
        projects, services, loaded = latest, grouped, True
        project_list.refresh()

    async def add_file() -> None:
        path = await pick_path(accept=lambda n: n.lower().endswith((".yml", ".yaml")))
        if not path:
            return
        try:
            name = await run.io_bound(compose_service.project_name, path)
        except ComposeError as exc:
            logs.write(f"Cannot use {path}:")
            for line in str(exc).splitlines():
                logs.write(line)
            ui.notify("This is not a valid compose file; see the output", type="negative")
            return
        clash = next((p for p in projects if p["name"] == name and path not in p["files"]), None)
        if clash:
            # Compose identifies projects by name, so running both would mix their containers.
            ui.notify(f"A project named {name} already exists, from {', '.join(clash['files'])}. "
                      "Set a different top-level 'name:' in this file.", type="negative", multi_line=True)
            return
        added_files()[path] = name
        await refresh()

    async def forget(project: dict) -> None:
        for path in project["added"]:
            added_files().pop(path, None)
        await refresh()

    async def act(project: dict, action: str) -> None:
        # The clicked button is deleted whenever the list redraws, so dialogs and
        # notifications must belong to the page instead.
        with page:
            await run_action(project, action)

    async def run_action(project: dict, action: str) -> None:
        nonlocal busy
        if busy:
            return
        name = project["name"]
        if action == "down" and not await confirm(
            f"Take down {name}?", "Its containers and networks are removed. Named volumes and their data are kept.",
            "Take down",
        ):
            return
        busy = name
        project_list.refresh()
        logs.write(f"--- {name}: {action} ---")
        try:
            await run.io_bound(compose_service.run_action, project, action, logs.write)
            if action != "logs":
                ui.notify(f"{name}: {action} finished", type="positive")
        except ComposeError as exc:
            logs.write(f"FAILED: {exc}")
            ui.notify(str(exc), type="negative", multi_line=True)
        finally:
            busy = ""
            project_list.refresh()
        await refresh()

    ui.timer(5.0, refresh)
