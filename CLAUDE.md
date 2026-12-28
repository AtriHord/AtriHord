# Architecture map

`server.py` is one Flask process (systemd unit `atrihord`, `Restart=always`,
`ExecStart=venv/bin/python -u server.py`) that runs the gallery and its background workers, and loads the optional
modules (the download pipelines, the music and watch sites among them). The
other top-level modules are imported by it; `tests/server_checks/` holds the
harnesses (`run_all.sh <stage dir>` on the media VM).

## Restarting the server

Do not `kill -TERM` the MainPID any more when a restart can wait: that cuts
running downloads off (they are requeued and start over). Ask for a **safe
restart** instead - `graceful_restart.py`, wired up in `server.py` next to
`handle_shutdown_signal`:

1. The download pipelines (`worker_loop`, `worker_fallback`), the live
   upscale worker and the 3D dispatcher - all in modules now, which get it
   as `core.hold_while_draining` - call `RESTART.hold_while_draining()`
   before each job: nothing new starts; queued tasks stay Queued in
   `tasks.json` and resume after the restart. New downloads can still be
   queued.
2. It waits until the probes report nothing running: Running downloads (not
   one asleep on a rate limit: it is interrupted, and after the restart waits
   out the rest and goes on from gallery-dl's cursor), working live upscales, one-shot background threads
   (`RESTART_WAITS_FOR_THREADS`), a 3D dispatcher step, the genre map build,
   a tool update, write requests in flight. A module adds its own with
   `core.restart_probe`, `core.on_restart_exit` and `core.on_shutdown`.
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

An ordinary restart needs systemd to start the server again. Only an update of AtriHord itself, or going back,
restarts a server that systemd does not run: `RESTART.request(..., again=True)`, and the last lines of `server.py`
call `core_update.start_again()`. A plain SIGTERM or Ctrl-C always stops it.

## Optional modules

`modules/<id>/` is a module's source; `module_manager.py` installs it (CLI, `install.sh`, Settings → Modules):
browser files to `web_files/js/modules/<id>/`, a `server/` folder of Python to `server_modules/<id>/`. Both are
git-ignored. `module_host.py` loads the server parts at the end of `server.py` (`MODULES`) and hands each
`register(core)` the door into the server: a module uses only what the `exports` dict there names (a rule for
module code, not a sandbox: installed Python can do what Python can).
Server code is put in place and loaded at start only: an install, update or removal of a module with a `server/`
folder waits in `server_modules/.pending/` for a safe restart (browser-only modules are in place at once). Pages
load modules through `web_files/js/modules.js`, or get their files as plain tags: a page marks the places with
`<!--modules:head-->`, `<!--modules:before-->`, `<!--modules:after-->` and the server fills them with what the
running modules name for that page in `module.json` `"pages"` (`MODULES.page_html`). A feature that moved out of
`server.py` is a module like any other and is gone from a server that does not have it installed: watch together is
`modules/party/` (check: `party_check.py`), the VR viewer `modules/vr/` (browser-only; `/vr.html` is a root page of
the module, "View in VR" on the pages is `window.AtriVr` from its `vr-launch.js`), 2D to 3D conversion
`modules/stereo3d/` (engine `server/engine.py`; checks `stereo3d_check.py`, `favorites3d_check.py`; the file-name
rule for files that are 3D by nature stays in core, `stereo_names.py`), Smooth motion `modules/interp/` (its redo
after a cut is `server/redo.py`; check `interp_server_check.py`; plain playback, the gear menu and Stats for nerds
are core, `web_files/js/player-video.js`, check `tests/ui/player_video_ui_check.py`), live upscaling
`modules/upscale/` (checks `upscale_module_check.py`, `cover_server_check.py`, `shareup_server_check.py`; the watch
module's artwork job asks it through `upscale.artwork`, `upscale.busy`, `upscale.lacks`), the review
queue and the automatic trash pass `modules/review/` (rules are data: `server/rules.py` evaluates them,
`server/builtin_rules.py` has the ones it comes with, the owner's are in `module_review_rules.json`, written only by
the rule designer, `/media.html?view=rules`; without that file `auto_trash_reasons` in `config.json` says which trash
by themselves. The automatic pass never takes favourites, shared files or files somebody decided on (`may_trash`),
and "trash automatically" is only switched on by its own route after a dry run was looked at. Checks
`review_check.py`, `tests/ui/review_ui_check.py`, `tests/ui/rules_ui_check.py`; without the module nothing is
trashed automatically). A module's page view on the media page
registers with `registerPageView(name, view)` in `media.js`, which `next-shell.js` reads (how: `modules/README.md`).
Secondary servers (copies of parts of a primary) are `modules/replica/` (check `replica_check.py`): `server/primary.py` lists what a
device chose (one `Selector` class per kind), `server/secondary.py` compares (`plan`, pure), fetches and removes, and only ever
touches files its `module_replica_state.sqlite` names, in libraries `replica-<id>` of their own; the secondary always asks,
`/api/replica/wait` is the wake-up. 3D versions change hands through `stereo3d.finished` / `put_copy` / `drop_copy` / `has_copy`.
The watch site is `modules/watch/` (checks `watch_check.py`, `watch_metadata_check.py`, `watch_skip_check.py`). A module
page can be a site: `"hosts": {"watch": "watch.html"}` in `module.json` makes it the front page of the hosts in the
setting `watch_site.addresses` (default `watch.*`, may be emptied and stays empty) and gives it the short path
`/watch` (`Host.front_page`, `Host.short_page`). Core pages keep a module's piece in
`<!--module:watch-->...<!--/module:watch-->` and mark links between sites with `data-site`. `MEDIA_AUTH_URL` may
list one sign-in site per domain. `chromaprint.py` is shared by `song_merge.py` and the watch module. Downloads are
`modules/downloads/` (the pipelines, the queue in `tasks.json`, the tool updater, the Downloads view; check
`downloads_check.py`, also `tool_updater_check.py`). What happens once files have arrived stays in core:
`library_intake` in `server.py`, which announces `download.finished`. The module provides `downloads.queue`,
`downloads.tasks` and `downloads.busy` to other modules and saves nothing until its queue file has loaded. The pixiv
sync is `modules/sync/` (requires `downloads`): both jobs run as threads of the server, every request through one
helper process on PixivUtil2's Python, each job off until switched on in Settings, schedules and limits in
`server/limits.py` with the settable ones and their bounds in `server/settings.py` (enforced on the server, also for a
hand-edited `config.json`), the pace and daily counts kept across restarts (checks `sync_module_check.py`, `pixiv_follow_check.py`,
`pixiv_tag_sync_check.py`). The old systemd units are gone; "Deploying the sync" in `SERVER_MODULES_PLAN.md` has the
one-time host steps. The music site is `modules/music/` (catalogue, playlists, radios, genre map, song covers and
merges, Beat Saber; checks `music_site_check.py`, `music_check.py`; site addresses as for watch: `music_site.addresses`,
`/music`); it offers the others `music.catalog`, `music.sources` and `music.cover_response`. `cover_frames.py` and
`music_names.py` stay in core for the downloader. The page a share link of some kind opens is `"share_pages"` in
`module.json`. Modules that ask each other for names must be deployed in matching versions: "Deploying S10" in
`SERVER_MODULES_PLAN.md`. A page left in
`web_files/` hides a module's page of the same name (a warning says so): delete the old one on the host. What `server.py` asks of a module goes
through `module_running(id)`, `module_feature(name)` (what a module gave with `core.provide`, or None) and
`modules_emit(event, ...)`; every background thread of `server.py` is started in one block after
`MODULES.load_all()`, because that work calls into modules. What a module needs on the host is declared in
`module.json` (`needs`, `setup`) and handled by `module_setup.py`. The server never runs sudo and must never get a
sudoers rule; only `module_manager.py setup` and `core_update.py setup`, run by a person at a terminal, do. A module with something missing
waits and its old version keeps running (check: `module_setup_check.py`). What a module needs from the GPU worker
is `"worker"` / `"worker_extra"` in `module.json`, with the feature ids of `vision/features.json`; Settings shows
which of them the worker has (`GET /v1/features` there) and the `vision/install.sh --features ...` line for the GPU
machine (`worker_features.py`, check `worker_features_check.py`; the installer's own check is
`tests/vision/install_check.py`). Both installers are full-screen at a terminal: the screens (`install_wizard.py`
for `install.sh`, `vision/worker_wizard.py` for `vision/installer.py`, both on `vision/console_ui.py`, standard
library only) just collect answers and then run the installer itself with them as options, in a pane with a
terminal of its own, so what is installed and how stays in `install.sh` and `installer.py` alone; a new question
needs an option there first, then a screen. `--plain` asks line by line, as does a terminal that cannot draw.
Checks: `tests/vision/console_ui_check.py`, `install_wizard_check.py`. The signed online list is `modules/index2.json`; `modules/index.json`
is the same without modules that have server code, for older installs (`tools/publish_modules.py` writes both).
A list that is not signed is read and marked (`index["unsigned"]`), and an install from it needs a person's yes to
a warning every time: `install_online(..., unsigned_ok=True)`, which only the Settings dialog (`"unsigned": true`,
else 409) and the CLI's `--unsigned` or typed yes may pass; never pass it from code that nobody asked.
Design and phases: `SERVER_MODULES_PLAN.md`. Checks: `module_host_check.py`, `modules_server_check.py`,
`module_manager_check.py`.

The online list follows the channel of the updates (`online_source()` in `module_manager.py`): on `release` it is read
from the commit that the release's `core.json` names, on `latest` from `main`, and `MEDIA_MODULES_URL` wins over both.
The files come from the same place as the list (`index["base"]`). While there is no release, modules install from
the server's own `modules/` folder only.

## Version

`VERSION` (one line) is the server's version; `read_version` in `server.py` reads it once at start, with the commit
from `.git` when there is one, and `/api/me` hands both to the pages (`nxVersion` in `media.html`, top left). Do not raise the last number: `.github/workflows/release.yml` does that on every push to `main` (`tools/release.py`)
and commits `core.json`, the list servers update from. Raise the middle or first number by hand, in the commit of a
feature or a bigger change; the Action keeps it. Pull before the next push. The Action never signs, and the key must
never go to GitHub. Checks: `version_check.py`, `release_check.py`.

## Updates of AtriHord itself

`core_update.py` (Settings → Update, `/api/core/update`, `/api/core/back`, CLI) installs what `core.json` names:
version, commit, and a hash of every file, signed with the modules' key. An unsigned list needs a person's yes every
time (`unsigned_ok`); never pass it from code that nobody asked. `fetch()` verifies everything into
`core_update_files/` while the server runs. `at_start()`, the first lines of `server.py`, swaps the files and starts
the process again; `confirm()`, right before `app.run`, keeps them. A start that finds an unconfirmed update goes
back. Without systemd a second process (`_watch`) gives that start. Keep the top of `core_update.py` free of AtriHord
imports, and `core_update_state.json` readable by the next version.

Two channels (`core_update.channel` in `config.json`): `release`, the default, reads the list on the branch
`release`; `latest` reads the one on `main`. Only a higher version is ever offered. A release is made by hand: sign
what is on `main` (`tools/publish_core.py --key`, commit, push), then `tools/release.py --promote --push`. That moves
`release` forward to a commit whose list describes it. Never commit on that branch or force it.

A new system package goes into `system_packages.txt`, which `install.sh`, its full screen and updates all read. A new
file or folder the server writes goes into `.gitignore` and into `FORBIDDEN_NAMES` or `FORBIDDEN_DIRS`, so that no
update writes over it. Checks: `core_update_check.py`, `modules_server_check.py`, `release_check.py`.

## Where the data goes, and the worker question of the installer

`install_version.py` is the version question of `install.sh` in a folder where AtriHord has not run yet: the channels and file
checks of `core_update.py`, but it may also go back (a fresh clone of `main` to the release). When it changes the files it ends
with 97 and `install.sh` starts again as that version's own, without `--channel`, which that one may not know. Check: `install_version_check.py`.
`install_storage.py` is the storage stage of `install.sh`: its options, `--plain` and the full screen all use it. It
writes `atrihord.env` (which `server.py` loads at start) and `ai_data_dir` in `config.json`, and makes
`web_files/downloads` a link when the library is somewhere else, because the indexer and the Pixiv sync look there.
It moves no data; it prints the command. Updates never touch the link or what it points to. `server.py` does not
start when the link leads nowhere, so that nothing is downloaded beside a drive that is not mounted.

The installer may write `config.json` while the server runs: every write of it in `server.py` goes through
`_save_config()`, which keeps the `ai_data_dir` of the file. A new folder setting is a row of `SETTINGS` there.

The installer also asks whether the GPU worker goes on the same machine (`--worker`, `--no-worker`) and then runs
`vision/install.sh`. Checks: `install_wizard_check.py`, `storage_server_check.py`, `worker_status_check.py`.

## Settings and the GPU

The settings page is a destination of `media.html` (`#settings/<section>`,
`web_files/js/next-settings.js`); `settings.html` only redirects there. Forms
are drawn from `SETTINGS_SCHEMA` in `server.py`; a new `config.json` key needs a
field there (`settings_server_check.py` fails without one). A module adds its
own section or fields with `core.settings(...)` (and draws anything special
through `window.AtriSettingsSections`); its defaults are not in
`DEFAULT_CONFIG` in the file, and a key in `load_config`'s merge list must have
defaults there (`modules_server_check.py` fails otherwise).

All GPU work runs on the vision worker (`vision/`). Whether it may use a GPU,
and which one per task, is `config.json` "gpu" (`gpu_control.py`):

- `server.py` asks `GPU.refusal(task)` before it sends work; `media_indexer.py`
  reads the same file before every batch.
- `Control.sync()` hands the setting to the worker (`PUT /v1/gpu`), about once a
  minute and on every change. The worker keeps it in `gpu_policy.json` and
  enforces it itself (`vision/gpus.py`), a running 3D job included.
- New GPU work needs a task id in both `gpu_control.TASKS` and `gpus.TASKS`, and
  has to go through `gpus.gpu_for()` on the worker. A row of `gpu_control.TASKS`
  that names a `"module"` is shown only while that module runs; the worker
  still gets the whole list.
- A task without its GPU waits or is unavailable. Nothing falls back to another
  GPU or to the CPU.

Checks: `gpu_setting_check.py` (server), `vision_gpu_check.py` (vision host),
`tests/ui/settings_preview_server.py` (the page by hand).
