"""One host CPU/memory sampler for the whole app.

psutil measures CPU since the previous call, so sampling per browser tab would
make tabs distort each other's readings.
"""
from collections import deque
from datetime import datetime

import psutil

INTERVAL = 2.0
history: deque[tuple[str, float, float]] = deque(maxlen=60)

psutil.cpu_percent(interval=None)  # the first reading is meaningless; discard it


def sample() -> None:
    history.append((
        datetime.now().strftime("%H:%M:%S"),
        psutil.cpu_percent(interval=None),
        psutil.virtual_memory().percent,
    ))
