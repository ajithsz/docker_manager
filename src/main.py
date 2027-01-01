"""Docker Manager v2 entry point: python main.py"""
import os
from pathlib import Path

# Must be set before NiceGUI is imported, so settings do not depend on the working directory.
os.environ.setdefault("NICEGUI_STORAGE_PATH", str(Path(__file__).parent / ".nicegui"))

from nicegui import app, ui  # noqa: E402

import host_metrics  # noqa: E402
from pages import compose, container, dashboard, deploy, images  # noqa: E402, F401  (registers the routes)

if __name__ in {"__main__", "__mp_main__"}:
    app.timer(host_metrics.INTERVAL, host_metrics.sample)
    ui.run(
        title="Docker Manager",
        # Local only by default: this app has no login and controls Docker.
        host=os.environ.get("DOCKER_UI_HOST", "127.0.0.1"),
        port=int(os.environ.get("DOCKER_UI_PORT", "9010")),
        reload=False,
        show=False,
    )
