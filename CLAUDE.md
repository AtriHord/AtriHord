# Architecture map

`server.py` is one Flask process (systemd unit `atrihord`, `Restart=always`,
`ExecStart=venv/bin/python -u server.py`) that runs the download pipelines,
the gallery, the music and watch sites and their background workers. The
other top-level modules are imported by it; `tests/server_checks/` holds the
harnesses (`run_all.sh <stage dir>` on the media VM).

## Restarting the server

Do not `kill -TERM` the MainPID any more when a restart can wait: that cuts
running downloads off (they are requeued and start over). Ask for a **safe
restart** instead - `graceful_restart.py`, wired up in `server.py` next to
`handle_shutdown_signal`:

1. The download pipelines (`worker_loop`, `worker_fallback`), the live
   upscale worker and the 3D dispatcher call `RESTART.hold_while_draining()`
   before each job: nothing new starts; queued tasks stay Queued in
   `tasks.json` and resume after the restart. New downloads can still be
   queued.
2. It waits until the probes report nothing running: Running downloads (not
   one asleep on a rate limit: it is interrupted, and after the restart waits
   out the rest and goes on from gallery-dl's cursor), working live upscales, one-shot background threads
   (`RESTART_WAITS_FOR_THREADS`), a 3D dispatcher step, the genre map build,
   a tool update, write requests in flight.
3. Then (or at the deadline, or at once with `force`) it flushes share stats,
   the upscale index and the 3D queue, and sends itself SIGTERM: the normal
   shutdown handler requeues anything still running and exits; systemd
   starts it again.

How to ask:

- On the host, no key: `venv/bin/python safe_restart.py [--timeout 1200]
  [--force] [--reason TEXT]` - prints what it waits on, then waits for the
  new process to answer (exit 0) and says how the restart ended. `--status`,
  `--cancel`, `--no-wait`. Under the hood: `restart_request.json` + SIGUSR1
  (SIGUSR2 calls it off).
- Over HTTP, admin or API key: `POST /api/admin/restart`
  `{"timeout_s", "force", "reason"}`, `GET` for the status (state,
  `waiting_on`, `seconds_left`, `last_restart`), `DELETE` to call it off.

`restart_status.json` (next to `server.py`) is the status; the next process
reads it at start-up and reports it as `last_restart` (outcome `drained`,
`deadline` or `forced`, and what was cut off). Check:
`tests/server_checks/restart_check.py`.

## Settings and the GPU

The settings page is a destination of `media.html` (`#settings/<section>`,
`web_files/js/next-settings.js`); `settings.html` only redirects there. Forms
are drawn from `SETTINGS_SCHEMA` in `server.py`; a new `config.json` key needs a
field there (`settings_server_check.py` fails without one).

All GPU work runs on the vision worker (`vision/`). Whether it may use a GPU,
and which one per task, is `config.json` "gpu" (`gpu_control.py`):

- `server.py` asks `GPU.refusal(task)` before it sends work; `media_indexer.py`
  reads the same file before every batch.
- `Control.sync()` hands the setting to the worker (`PUT /v1/gpu`), about once a
  minute and on every change. The worker keeps it in `gpu_policy.json` and
  enforces it itself (`vision/gpus.py`), a running 3D job included.
- New GPU work needs a task id in both `gpu_control.TASKS` and `gpus.TASKS`, and
  has to go through `gpus.gpu_for()` on the worker.
- A task without its GPU waits or is unavailable. Nothing falls back to another
  GPU or to the CPU.

Checks: `gpu_setting_check.py` (server), `vision_gpu_check.py` (vision host),
`tests/ui/settings_preview_server.py` (the page by hand).
