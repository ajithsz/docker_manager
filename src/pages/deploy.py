"""Build an image from local files and run it."""
from nicegui import run, ui

import deploy_service
from deploy_service import APP_TYPES, DEFAULT_TAGS, PORT_EXAMPLES, DeployForm
import docker_service
from components import LogViewer, pick_path
from theme import CARD, MUTED, frame


@ui.page("/deploy")
def deploy_page() -> None:
    with frame("Deploy", "/deploy"):
        with ui.card().classes(CARD):
            ui.label("Deploy an app").classes("text-xl font-semibold")
            app_type = ui.toggle(APP_TYPES, value="python").props("no-caps unelevated spread").classes("w-full")

            def text_input(label: str, **kwargs) -> ui.input:
                return ui.input(label, **kwargs).props("outlined dense").classes("flex-1 min-w-56")

            def path_input(label: str, **picker) -> ui.input:
                async def browse() -> None:
                    options = {key: value() if key == "folder" else value for key, value in picker.items()}
                    path = await pick_path(field.value or "", **options)
                    if path:
                        field.set_value(path)

                with ui.row().classes("w-full items-start gap-2 flex-nowrap"):
                    field = text_input(label)
                    ui.button("Browse", icon="folder_open", on_click=browse).props("outline no-caps").classes("h-10")
                return field

            source = path_input(
                "Source", folder=lambda: app_type.value != "jar", accept=lambda n: n.lower().endswith(".jar"),
            )
            with ui.row().classes("w-full") as entry_row:
                entry_script = text_input("Script to run, relative to the source folder", value="src/app/main.py")
            entry_row.bind_visibility_from(app_type, "value", value="python")

            with ui.row().classes("w-full gap-4 items-start"):
                tag = text_input("Image tag", value=DEFAULT_TAGS["python"])
                name = text_input("Container name (optional)")
                ports = text_input("Ports, HOST:CONTAINER (optional)")
            ports_hint = ui.label().classes(f"text-sm {MUTED}")

            env_file = path_input("Environment file (optional)", accept=lambda n: ".env" in n.lower())
            custom = ui.switch("Use my own Dockerfile")
            with ui.column().classes("w-full") as dockerfile_row:
                dockerfile = path_input("Dockerfile", accept=lambda n: "docker" in n.lower())
            dockerfile_row.bind_visibility_from(custom, "value")
            with ui.expansion("View the built-in Dockerfile", icon="description").classes("w-full") as template_box:
                template = ui.code("", language="dockerfile").classes("w-full")
            template_box.bind_visibility_from(custom, "value", backward=lambda v: not v)

            with ui.row().classes("w-full items-center gap-4"):
                deploy_button = ui.button("Build and run", icon="rocket_launch").props("unelevated no-caps")
                spinner = ui.spinner(size="sm")
                spinner.visible = False
                status = ui.label("").classes("break-words flex-1")
                open_button = ui.button("Open container", icon="open_in_new").props("outline no-caps")
                open_button.visible = False

        logs = LogViewer("Build and container output")

    fields = {
        "source": source, "entry_script": entry_script, "tag": tag, "name": name,
        "ports": ports, "env_file": env_file, "dockerfile": dockerfile,
    }
    deployed_id = ""

    def clear_error(field: ui.input) -> None:
        field.error = None

    for field in fields.values():
        field.on_value_change(lambda e: clear_error(e.sender))

    def show_type() -> None:
        kind = app_type.value
        if tag.value in DEFAULT_TAGS.values():
            tag.set_value(DEFAULT_TAGS[kind])
        ports_hint.set_text(
            f"Example: {PORT_EXAMPLES[kind]}. Separate several with commas. "
            "Prefix with 127.0.0.1: to allow access from this machine only."
        )
        template.set_content((deploy_service.TEMPLATES / f"Dockerfile.{kind}").read_text())
        clear_error(source)
        clear_error(entry_script)

    async def deploy() -> None:
        nonlocal deployed_id
        form = DeployForm(
            app_type=app_type.value, source=source.value or "", tag=tag.value or "",
            entry_script=entry_script.value or "", env_file=env_file.value or "",
            dockerfile=(dockerfile.value or "") if custom.value else "",
            name=name.value or "", ports=ports.value or "",
        )
        deploy_button.disable()
        spinner.visible = True
        try:
            status.set_text("Checking…")
            containers = await run.io_bound(docker_service.list_containers)
            errors = await run.io_bound(deploy_service.validate, form, containers)
            if custom.value and not form.dockerfile.strip():
                errors["dockerfile"] = "Choose a Dockerfile"
            for key, field in fields.items():
                field.error = errors.get(key)
            if errors:
                status.set_text("Fix the highlighted fields and try again.")
                return
            open_button.visible = False
            logs.stop()
            logs.clear()
            status.set_text("Building… leaving this page does not cancel the build.")
            deployed_id, container_name = await run.io_bound(deploy_service.deploy, form, logs.write)
            # A container can start and exit at once, so say only what is known.
            status.set_text(f"Started {container_name}. Its output follows below.")
            open_button.visible = True
            logs.follow(deployed_id)
        except (*docker_service.DOCKER_ERRORS, OSError, ValueError) as exc:
            message = docker_service.error_text(exc)
            logs.write(f"FAILED: {message}")
            status.set_text(f"Failed: {message}")
        finally:
            spinner.visible = False
            deploy_button.enable()

    app_type.on_value_change(show_type)
    deploy_button.on_click(deploy)
    open_button.on_click(lambda: ui.navigate.to(f"/container/{deployed_id}"))
    show_type()
