"""Local images."""
from nicegui import run, ui

import docker_service
from components import confirm
from theme import CARD, frame

COLUMNS = [
    {"name": "tag", "label": "Image", "field": "tag", "sortable": True, "align": "left"},
    {"name": "id", "label": "ID", "field": "id", "align": "left"},
    {"name": "size", "label": "Size", "field": "size", "sortable": True, "align": "right",
     ":format": "v => v >= 1e9 ? (v / 1e9).toFixed(2) + ' GB' : (v / 1e6).toFixed(1) + ' MB'"},
    {"name": "created", "label": "Created", "field": "created", "sortable": True, "align": "left",
     ":format": "v => v > 0 ? new Date(v * 1000).toLocaleDateString() : '-'"},
    {"name": "used_by", "label": "Used by", "field": "used_by", "sortable": True, "align": "left",
     ":format": "v => v || '-'"},
    {"name": "actions", "label": "", "field": "key", "align": "right"},
]
ACTIONS_CELL = """
<q-td :props="props">
  <q-btn flat round dense icon="delete" color="negative" :disable="!!props.row.used_by"
         :aria-label="'Delete ' + props.row.tag" @click="() => $parent.$emit('remove', props.row)" />
  <q-tooltip>{{ props.row.used_by ? 'In use by a container' : 'Delete' }}</q-tooltip>
</q-td>"""


@ui.page("/images")
def images_page() -> None:
    images: list[dict] = []

    with frame("Images", "/images"), ui.card().classes(CARD):
        with ui.row().classes("w-full items-center gap-4"):
            ui.label("Images").classes("text-xl font-semibold")
            ui.space()
            search = ui.input(placeholder="Search").props("outlined dense clearable")
            ui.button("Refresh", icon="refresh", on_click=lambda: refresh()).props("flat no-caps")
            prune_button = ui.button("Remove untagged", icon="cleaning_services", on_click=lambda: prune()) \
                .props("outline no-caps")
        table = ui.table(columns=COLUMNS, rows=[], row_key="key", pagination=25).classes("w-full").props("flat")
        table.add_slot("body-cell-actions", ACTIONS_CELL)
        table.add_slot("no-data", '<div class="p-4 opacity-70">No images to show</div>')

    def show_rows() -> None:
        query = (search.value or "").strip().lower()
        table.rows = [i for i in images if query in f"{i['tag']} {i['id']} {i['used_by']}".lower()]
        prune_button.set_enabled(any(i["dangling"] and not i["used_by"] for i in images))

    async def refresh() -> None:
        nonlocal images
        try:
            images = await run.io_bound(docker_service.list_images)
        except docker_service.DOCKER_ERRORS as exc:
            ui.notify(f"Cannot list images: {docker_service.error_text(exc)}", type="negative")
            return
        show_rows()

    async def remove(event) -> None:
        image = event.args
        detail = (
            "Only this tag is removed. The image stays available under its other tags."
            if image["shared"] else "You will need to build or pull it again to use it."
        )
        if not await confirm(f"Delete {image['tag']}?", detail, "Delete"):
            return
        try:
            await run.io_bound(docker_service.delete_image, image["key"])
            ui.notify(f"Deleted {image['tag']}", type="positive")
        except docker_service.DOCKER_ERRORS as exc:
            ui.notify(f"Could not delete: {docker_service.error_text(exc)}", type="negative", multi_line=True)
        await refresh()

    async def prune() -> None:
        if not await confirm(
            "Remove untagged images?",
            "Every image that has no tag and is not used by a container will be deleted.", "Remove",
        ):
            return
        try:
            count, freed = await run.io_bound(docker_service.prune_dangling)
            ui.notify(f"Removed {count} image layers, freeing {freed / 1e6:,.1f} MB", type="positive")
        except docker_service.DOCKER_ERRORS as exc:
            ui.notify(f"Could not remove images: {docker_service.error_text(exc)}", type="negative", multi_line=True)
        await refresh()

    table.on("remove", remove)
    search.on_value_change(show_rows)
    ui.timer(0, refresh, once=True)
