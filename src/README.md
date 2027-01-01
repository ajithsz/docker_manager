# Docker Manager v2

An improved version of `../ui`, which is unchanged.

## Run

From this folder, using the existing virtual environment:

```bash
../ui/nicegui-env/bin/python main.py
```

Then open <http://localhost:9010>. For a fresh environment, run `pip install -r requirements.txt`.

| Variable | Default | Purpose |
|---|---|---|
| `DOCKER_UI_HOST` | `127.0.0.1` | Address to listen on |
| `DOCKER_UI_PORT` | `9010` | Port |

**There is no login.** Anyone who can reach the app controls Docker, which amounts to root
access on this machine. Set `DOCKER_UI_HOST=0.0.0.0` only on a network you trust.

## Pages

- **Containers**: host usage, search, and start, stop, restart and delete.
- **Container details** (click a name): live usage, logs, settings and environment.
- **Deploy**: build and run a Python folder, a `.jar` or an Angular `dist` folder. Uses the
  Dockerfiles in `templates/` unless you choose your own.
- **Images**: delete images or remove untagged ones.
- **Compose**: up, down, restart and logs. Down never deletes named volumes.

## Code

`*_service.py` do the Docker work and know nothing about the UI. They block, so pages call them
through `run.io_bound`. `components.py` and `theme.py` hold shared UI. Settings are saved in `.nicegui/`.

## Tests

```bash
../ui/nicegui-env/bin/python -m unittest discover tests
```
