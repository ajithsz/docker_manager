"""The frame shared by every page, plus the colours that carry meaning."""
from collections.abc import Iterator
from contextlib import contextmanager

from nicegui import app, ui

NAV = [
    ("/", "Containers", "view_list"),
    ("/deploy", "Deploy", "rocket_launch"),
    ("/images", "Images", "layers"),
    ("/compose", "Compose", "account_tree"),
]
STATUS_COLORS = {
    "running": "green-8",
    "paused": "orange-9",
    "restarting": "orange-9",
    "dead": "red-8",
}
DEFAULT_STATUS_COLOR = "blue-grey-6"
CARD = "w-full p-4 gap-3"
MUTED = "text-gray-600 dark:text-gray-400"


def set_colors(dark: bool) -> None:
    """Lighter accents in dark mode, where the normal ones are too dim to read as text."""
    if dark:
        ui.colors(primary="#4a8af0", negative="#e5484d")
    else:
        ui.colors(primary="#2563c9", negative="#c10015")


@contextmanager
def frame(title: str, active: str = "") -> Iterator[ui.dark_mode]:
    """Header, navigation and page column. Yields the dark mode element."""
    ui.page_title(f"{title} · Docker Manager")
    ui.card.default_props("flat bordered")
    dark = ui.dark_mode(app.storage.general.get("dark", False))
    set_colors(dark.value)

    def toggle() -> None:
        dark.toggle()
        set_colors(dark.value)
        app.storage.general["dark"] = dark.value

    with ui.header().classes("items-center gap-1 px-4 py-2 bg-slate-900 text-white"):
        ui.label("Docker Manager").classes("text-lg font-semibold mr-4 max-sm:hidden")
        for path, label, icon in NAV:
            button = ui.button(label, icon=icon, on_click=lambda p=path: ui.navigate.to(p))
            button.props("flat no-caps color=white").classes("bg-white/15" if path == active else "opacity-80")
        ui.space()
        theme_button = ui.button(on_click=toggle).props('flat round color=white aria-label="Switch light or dark mode"')
        theme_button.bind_icon_from(dark, "value", lambda v: "light_mode" if v else "dark_mode")

    with ui.column().classes("w-full max-w-6xl mx-auto p-4 gap-4"):
        yield dark


def status_color(status: str) -> str:
    return STATUS_COLORS.get(status, DEFAULT_STATUS_COLOR)
