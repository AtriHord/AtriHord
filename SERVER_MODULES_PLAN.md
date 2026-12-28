# Server-side modules: design (owner's decisions 2026-12-24; phases S1 to S7 and S9 are built)

Owner, 2026-12-24: the next optional modules are **3D upconversion, upscaling, interpolation, auto-removal of bulk
downloaded media, Party and VR**, and modules may carry server code. This replaces "a module never runs code on the
server" in MODULE_SYSTEM_PLAN.md. Everything else there (signed index, `module_manager.py`, install.sh, Settings →
Modules) stays and is extended.

## Where the six features live today

Measured on `main` at 3d78d22 (`server.py`: 19,121 lines, 217 routes).

| Feature | Server code | Routes | Mentions in the rest of server.py | Browser files |
|---|---|---|---|---|
| Party | `party.py` (675) + section at the end of server.py (~370 lines, from 18700) | 13 | 4 | `party.js`, `party-qr.js`, `party-ui.js`, `party-gallery.js`, `party_view.js`, `vr/party-vr.js`; `party.html`, `party_gone.html` |
| 3D upconversion | `stereo3d.py` (1,621) + section 12675-13096 | 9 + 3 on shares | 49 | `stereo3d.js` |
| Interpolation | `interp_redo.py` (254) + section 12066-12675 | 5 + 2 on shares | 60 | `interp.js` (973) |
| Upscaling | section 10623-12066, no file of its own | 6 + 3 on shares + 1 on watch | 129 | `upscale.js` (563) |
| Auto-removal | `media_review.py` (834) + three sections (the setting, the automatic pass, the routes) | 12 | 99 | inside `media.js`, `media.html`, `main.css` |
| VR | `vr_share.py` (593), almost nothing in server.py | 0 | 28 | `js/vr/` (30 files, ~900 KB incl. 6 `.webp`), `vendor/three.module.min.js` (690 KB), `vr-logic.js`, `vr-viewer.js`, `share-vr.js`; `vr.html` |

So Party is nearly a module already; upscaling is the most entangled (shares, the watch site, the GPU setting, the
restart drain and the settings schema all reach into it). The harnesses in `tests/server_checks/` cut these sections
out of a staged `server.py` by marker or AST, so every move also moves its harness.

## What a server module is

`modules/<id>/` gains an optional `server/` folder next to the browser files:

    modules/party/
      module.json        id, name, version, description, files; optional "requires": ["<other module id>"],
                         "pages", "esm", "root_pages" and "public" (below), "install_default" (pre-ticked by
                         install.sh)
      module.js, *.js, *.css, *.html, *.webp, *.txt    browser part (.txt: the licence of a vendored library)
      server/__init__.py def register(core): ...
      server/rooms.py    (today's party.py)
      setup/user.py, setup/root.sh     optional: see "What a module needs on the host"

Files under `server/` must be `.py` and `server/__init__.py` must be among them. `module_manager.py` installs the two
halves apart: browser files to `web_files/js/modules/<id>/` as before, the `server/` folder (with a copy of
`module.json`) to `server_modules/<id>/`, which is git-ignored and outside `web_files`, so it is never served.

**A module with server code is never put in place while the server runs.** Its install, update or removal is
checked and stored in `server_modules/.pending/<id>/` and waits; the starting server puts it in place, both halves
together, before it imports anything (`module_manager.apply_pending()`, called by `Host.load_all()`). So the Python a
running server imported is not replaced or taken away under it, and no page gets browser files of another version
than the server part that answers them. If one half cannot be put in place the other goes back: a module is on one
version or the other, never between. Only a removal's browser half goes at once (the feature disappears from the
pages; its routes answer until the restart). A browser-only module is in place at once, as before.

`module_host.py` loads them: at the end of `server.py`, `MODULES = module_host.Host(...)` imports every installed
server part and calls its `register(core)`. `core` is the only door. Nothing in a module imports `server`; nothing in
`server.py` imports a module. That is a rule for how modules are written, not a sandbox: a module is Python in the
server's process and is trusted like `server.py` itself, which is what the signature on the index is for.

| core.… | For |
|---|---|
| `blueprint()` → Flask blueprint, attached after `register` returned and after it registered cleanly on a scratch app; the same name gives the same blueprint; rooted in the module's `server/` folder | the module's routes |
| `need("require_admin")` | a name `server.py` exports to modules: the `exports` dict where `MODULES` is made. A feature that moves into a module adds the names it needs there; nothing else is reachable |
| `provide(name, value)` / `get(name)` | the places where the core (or another module) calls into a feature: `MODULES.get("upscale.ready")` is `None` when the module is off and the caller skips the feature |
| `on(event, fn)` | what the server announces with `MODULES.emit(event, ...)`, e.g. a finished download. Listeners run in the announcing thread; one that raises is logged and stops nothing. Emit points are added to `server.py` as features need them (`modules_emit`). There are `favorite.changed` (username, root id, path, on, favourited at), `download.finished` (the site, [{"root", "path"}, ...]: the new files, after the library has taken them in), `library.changed` (nothing: files came, went or moved, or the libraries did), `settings.changed` ({key: value} of what was saved) and `gpu.changed` |
| `settings(section, fields, defaults, after, read, check)` | the module's fields on the settings page, in a section of its own or in one that exists; see below |
| `on_start(fn)` | run by the real server only (`__main__`): start worker threads here |
| `on_shutdown(fn)` | run by `handle_shutdown_signal` |
| `restart_probe(label, fn)`, `on_restart_exit(label, fn)`, `hold_while_draining()` | safe restart (`graceful_restart.py`) |
| `data_path("rooms.json")` | a file of the module's own next to `server.py`: `module_<id>_rooms.json` |
| `web_path("party.html")` | one of the module's installed browser files, for a page its own route serves |
| `bind(globals(), NAMES)` | a moved section keeps the names of `server.py` it was written against: each becomes a global of the module file, taken from `need()` |

**How a section of server.py moves.** Its body stays as it is. `@app.route(...)` becomes `@routes.route(...)` with a
module-level `routes = module_host.Routes()`; the names it uses of `server.py` are listed in `NAMES`; `register(core)`
does `core.bind(globals(), NAMES)`, `routes.attach(core.blueprint())` and hands its start, shutdown and restart hooks
to `core`. `tools/module_names.py <file>` lists names the file uses without defining, importing or asking for them.
Each name in `NAMES` is added to the `exports` dict in `server.py`; `modules_server_check.py` fails when one is missing.

A decorator of the server is needed while the module file is still being imported, before `bind()` has run:
`require_admin = module_host.late_decorator(globals(), "require_admin")` at the top stands in for it and looks the
real one up at each request (a view whose guard is not there refuses). The name stays in `NAMES`.

**What `server.py` asks of a module.** `module_running(id)`, `module_feature(name)` (what a running module provides,
else `None`: the caller then goes without the feature) and `modules_emit(event, ...)`. All three look `MODULES` up when
called, so code that runs before the end of the file may use them. The background threads of `server.py` start after
`MODULES.load_all()` (section "background threads"), so no thread asks a module that is not loaded yet.

**Settings of a module.** `core.settings({"id": "stereo3d", "title": "2D to 3D"}, FIELDS, defaults={"stereo3d": {...}})`
adds a section; with the id of an existing section as the first argument the fields go into that one. `after` says
behind which section (or field) they go; one that is not there means last. The fields are drawn, checked and saved like
the server's own (`SETTINGS_SCHEMA`, `DEFAULT_CONFIG` and `CONFIG` are filled in place); `check` may refuse a value that
only the module can judge, `read` gives a value that is not simply in `config.json`. The feature's block leaves
`DEFAULT_CONFIG` and the merge list of `load_config()` in the same edit (`modules_server_check.py` fails when only one of
the two is done: the next start would overwrite `config.json` with defaults). `config.json` keeps the block while the
module is gone.

What a section shows besides its form is the module's own script: it pushes `{id, title, group, about, after,
render(view, kit)}` to `window.AtriSettingsSections` from the `before` slot of `media.html`; `next-settings.js` puts it
into the list and hands `render` its drawing helpers (`KIT`).

**A task on the GPU.** Its row in `gpu_control.TASKS` stays in the core, because the worker needs the whole list; the row
names the module (`"module": "stereo3d"`) and the GPU settings leave it out while that module is not running.

**What stays on the disk.** Removing a module deletes no data. One that keeps something large provides
`"<id>.leaves"`, a function that returns a sentence naming it, its size and its folder; Settings → Modules shows it in
the question before removing.

**What a module needs on the host** (`module_setup.py`). A module with server code can declare it in `module.json`:

    "needs": {"programs": {"smbd": {"apt": "samba"},
                           "deno": {"hint": "deno 2.3 or newer, https://deno.com",
                                    "optional": "all YouTube formats (without it only some)"}},
              "pip": ["name==1.2.3"]}
    "setup": {"user": true, "root": {"does": "Creates ...", "undo": "Delete ..."}}

| | Who supplies it | When |
|---|---|---|
| `needs.pip`: exact versions, wheels only | the server's own user | resolved and downloaded at install, where a conflict refuses the install; installed at the next start without the network |
| `setup/user.py`: anything else that needs no root | the server's own user | at the next start, before the module is put in place; once per version of the script; 120 s at most |
| `needs.programs` | a person: Settings and `setup` name the `apt-get` command | before the module starts; `optional` ones never hold it back |
| `setup/root.sh`: what a package cannot say (a systemd unit, a share) | a person: `module_manager.py setup <id>` | before the module starts; again when the script changes |

- **The server never runs sudo, and must never get a sudoers rule.** A click in a web page must not be able to become
  root, and neither must whoever holds the signing key, without a person at a terminal who agrees.
- **While something is missing, an install or update goes on waiting** (`module_manager.held_back`); the version in place
  keeps running. A failed `user.py` or pip is not tried again by itself: "Try again" in Settings
  (`POST /api/modules/<id>/setup`) marks it for the next start. An installed module whose program or package is gone is
  not loaded, with the reason.
- pip gets every installed package as a constraint, so a module can add packages but not change one that the server or
  another module uses. It may change what only it brought (`server_modules/.setup/pip.json`).
- `setup` asks for the password each time (`sudo -k`). It reads `root.sh` once; that text is hashed, shown and, when the
  person types the module's id, run. The arguments are the server's user and AtriHord's folder. When the script ends
  with 0, root writes its hash to `/var/lib/atrihord-setup/`: that is how the server knows that it ran on this computer.
- **What this cannot prevent:** server parts of modules may write AtriHord's own files, `module_setup.py` too. A malicious
  one could make `setup` show one script and run another. A root script is trusted like anything run with sudo; the
  text above the question says so. A plain `apt-get` command has no such weakness, so prefer `needs`.
- **Finding a program.** A terminal's `PATH` is not the server's (deno sits in `~/.deno/bin`). Each start writes the server's
  `PATH` to `server_modules/.setup/server.json`, and `setup` looks there; before the first start it uses the one in
  `deploy/atrihord.service`. Both also look in the `sbin` folders, which the service's `PATH` lacks: a module calls such a
  program by the path `core.program("smbd")` gives.
- `user.py` gets the prefix of the module's data files and AtriHord's folder as arguments and a small environment. It must be
  safe to run twice, and the old version must work after it. A large download belongs into a thread of the module: the
  site is down while `user.py` runs, and all setup of one start shares 150 s.
- A removal undoes nothing of this. It says what stays and shows the script's `undo` text.
- `install`, `update` and `remove` in a terminal stop for anyone but the owner of AtriHord's folder and print the command to use
  (`--as-me` for a container where the server is root on somebody else's folder).

A manager from before this refuses the **whole** online list when one module has a `setup/` file, so `module_setup.py` has to
be on the servers before the first `modules/index2.json` is published.

**What a module needs from the GPU worker** (`worker_features.py`). Any module can declare it in `module.json`:

    "worker": ["stereo3d"]                    features of the worker it cannot work without
    "worker_extra": ["stereo3d-pictures"]     works without them, does more with them

- The ids are those of `vision/features.json`, the one list that the worker's installer, the worker and the server read. The
  worker says what is really installed there: `GET /v1/features`, with the token.
- Settings → Modules shows per module what of it is there, and one command for a person to type on the GPU machine, e.g.
  `bash vision/install.sh --features +interp`. The server never runs it. While no worker is set up it is a full list, because
  `+` on a new machine also brings the installer's usual choice, for instance upscaling without its module.
- **A module is loaded all the same.** Only what the worker itself reports as missing counts as missing; a worker that is away,
  refuses the token or is too old to say is "not known", and nothing is refused because of that.
- What is for non-commercial use only belongs into `worker_extra`: it is mentioned with that note, never put into the command.
- `check_manifest` checks the shape of the two keys, **not** whether the id is known: it reads the whole online list, and a
  module with a newer feature would take that list away from every older server. `tools/publish_modules.py` and
  `worker_features_check.py` refuse an unknown id. A manager from before this ignores both keys.

**What the pages get of a module.** Features like watch together are wired into pages with plain `<script>` tags, in
an order the page scripts rely on. That stays: a page marks where modules may add files with `<!--modules:head-->`
(styles), `<!--modules:before-->` and `<!--modules:after-->` (scripts before and after the page's own), and the
server fills the marks when it sends the page (`serve_static`, `media_page_response` → `Host.page_html`) with the
files the running modules name for that page in `module.json`:

    "pages":  {"music.html": {"head": ["party.css"], "before": ["party.js", "party-qr.js", "party-ui.js"]}}
    "public": ["party.js", "party_view.js", "party_view.css"]     what a signed-out visitor may load
                                                                   (/api/public/assets/js/modules/<id>/...)

    "esm":        ["watch-entry.js"]      slot scripts that are ES modules (<script type="module">)
    "root_pages": ["vr.html"]             pages of the module the server also serves at /<name>, to every signed-in
                                          account, where web_files has no page of that name (`module_root_page`)
    "hosts":      {"watch": "watch.html"} a root page that is a site: "/" on the hosts of its setting, and /watch on every host
    "share_pages": {"music": "music_share.html"}  the page a shared link of that kind ("view" of the share) opens; without the
                                          module such a link opens the general share page (`module_share_page`)

**Sites.** The setting is `<name>_site.addresses` (`core.site_addresses(section)` puts it on the settings page): full
addresses like `https://films.example.net`, and `watch.*` for every host whose name begins with `watch.`. `watch.*` is
only the default and can be deleted; an empty list stays empty through restarts and updates. A full address goes before
a prefix, and one that is taken (the main address, a sign-in site, another site) is refused. `/watch` is always there,
unless `web_files/` has a file or folder of that name. In a core page `<!--module:watch-->...<!--/module:watch-->` is
there only while the module runs, and a link marked `data-site="watch"` or `data-site="main"` gets the full address when
the page is asked on `MEDIA_PUBLIC_URL`'s host or on a site's own address; on any other host (the home network) links
stay on that host. Scripts read the same addresses from `window.AtriSites`.

A share page (`public_share_page`) fills its marks with public files only, from below `/api/public/`.

A module that is not installed, or whose server part is not running, adds nothing: the marks are comments and the
page scripts find no `AtriPartyUI` / `AtriVr`, which they handle. Guests (role guest) may load a module's `.css` and
`.webp` like its scripts; a module's `.html` is served by the module's own route.

In the browser, `web_files/js/modules.js` is the one loader (`AtriModuleLoader.use(id).probe()` / `.load()`); the music
page and the music share page use it for the visualizer. A module that has server files counts as installed only
while its server part is running: `GET /api/modules/enabled` (any signed-in user) names the running server parts and,
under `off`, the modules whose server part is needed but not running, and the loader shows nothing of those. The
server knows this from the module's `module.json`; nothing has to be declared in `module.js`. A page for signed-out
visitors cannot ask and gets browser-only modules (`use(id, { signedOut: true })`).

**Two signed lists.** `modules/index2.json` (format 2) lists every module. `modules/index.json` (format 1) is the same
list without the modules that have server files: an install from before server modules refuses a whole list that
names a `.py` file, so it keeps reading the old name and keeps its browser-only modules. A current install reads
`index2.json` and falls back to `index.json` where a repo has not published one. `tools/publish_modules.py` writes
both.

## Rules of the conversion

- **Behaviour does not change.** A feature moved into a module keeps its URLs, its files on disk and its settings
  keys. With every module enabled the server answers exactly as before.
- **Installed, updated or removed takes effect at the next safe restart.** No hot loading or unloading of Python.
  Settings → Modules says per module what waits and what is running (`pending`, `server_state`, `restart_needed`),
  and marks an update that brings a module's first server code.
- **All or nothing:** a module that fails - `register` raises, it calls `sys.exit`, a route cannot be registered -
  is left out whole (no route, no hook, nothing provided), shown with its error, and the server starts without it.
  A modules folder that cannot be read means a server without modules, not a server that does not start.
- **Requirements are checked at install and at load:** an install is refused while a module it `requires` is
  missing, a removal while another module needs it; a required module without server code only has to be installed.
- **Not installed means absent:** routes answer 404, no worker thread, no settings section, no button.
- One feature per change, each with its harness moved to load the module instead of cutting server.py.

## Order

| Phase | Content | Why here |
|---|---|---|
| S1 **built**, reviewed | `module_host.py`, server parts in `module_manager.py`, `MODULES` + `/api/modules/enabled` in server.py, `modules.js`; visualizer on the shared loader; Settings → Modules shows server state | foundation, no feature moves |
| S2 **built** | Party: `modules/party/` (server part, `rooms.py`, the client, both guest pages); page slots, `public`, `Routes`, `bind`, `web_path` | 4 outside mentions; proves blueprint, guest pages, restart hook, page slots |
| S3 **built** | VR: `modules/vr/` (the viewer, three.js, `vr.html`, the share page's VR, the watch VR entry), browser-only; `esm`, `root_pages`, public page slots; "View in VR" split out of `stereo3d.js` into `vr-launch.js` (`window.AtriVr`) | VR no longer needs the 3D script; `vr_share.py` (the Samba share for Skybox) is another feature and stays |
| S4 **built** | 3D upconversion: `modules/stereo3d/` (`server/engine.py`, today's `stereo3d.py`; routes, settings, threads; `stereo3d.js`, `settings-3d.js`); core additions: settings of modules, GPU rows per module, events, `late_decorator`, threads after the modules | first GPU task and worker thread; `stereo_names.py` (which file names are 3D by nature) stays in the core |
| Setup **built** | `module_setup.py`: `needs`, `setup/user.py`, `setup/root.sh`, `module_manager.py setup`; Settings → Modules shows what is missing | has to be there before the first `index2.json`; no module uses it yet |
| S5 **built** | Smooth motion (interpolation): `modules/interp/` (`server/__init__.py`, `server/redo.py`, today's `interp_redo.py`; routes, share routes, settings, the redo after a cut; `interp.js`, `settings-interp.js`). First, on its own: `js/player-video.js` split out of `js/interp.js`: playing a video, the gear menu, "Stats for nerds" and the screen's rate belong to every video and stay in the core | first settings `check`; `_share_cached_source` stays in the core, the 3D module uses it too |
| S6 **built** | Upscaling: `modules/upscale/` (routes, share routes, settings, the job loop and the cache; `upscale.js`, `settings-upscale.js`). It provides `upscale.artwork`, `upscale.busy` and `upscale.lacks` to the watch site's artwork job (in the core until S9) and says what stays on removal (`upscale.leaves`) | most entangled; first use of `worker` / `worker_extra` to refuse work the GPU worker cannot do |
| S7 **built** | Auto-removal: `modules/review/` (`server/__init__.py`, `server/media_review.py`: the review queue, the automatic pass, the training queue, "Check my answers", the account profiles, the label export, the setting; `review.js`, `review.css`). `media.js` got a registry, `registerPageView`, for the views and destinations of modules | first module with views inside the media page; the rules themselves are unchanged |
| Downloads **built** | `modules/downloads/` (`server/__init__.py`: the queue, the workers per site, the commands, rate limits, cookie files, the playlist sync of the music page; `server/tool_updater.py`; `server/youtube_music_hook.py` and `server/youtube_rate_limit_guard.py`, which yt-dlp runs; `downloads.js`, `downloads.css`, `music-sync.js`). What the library does with new files stays in the core: `library_intake()` in `server.py`, which then announces `download.finished`. It provides `downloads.queue`, `downloads.tasks`, `downloads.busy`, `downloads.items_last_minutes` and `downloads.stats` | the owner asked for it after the six; the defaults of its settings stay in the core, because the rate limit guard reads `config.json` itself |
| Sync **built** | The library's sync with pixiv: `modules/sync/` (`server/follow.py` and `server/tags.py`, before the programs `pixiv_follow_sync.py` and `pixiv_tag_sync.py` with systemd units of their own; `runner.py`, `limits.py` with the defaults, `settings.py` with what the page can change of them and how far, `pixiv.py` and `pixiv_helper.py`, `downloads.py`; `settings-sync.js`). The server runs both as threads; requests go through one helper process | first module that `requires` another (`downloads`: `downloads.queue`, `downloads.tasks`); nothing of `server.py` moves |
| S8 **built** | Auto-removal: rules as data and the rule designer: `modules/review/` 1.1.0 (`server/rules.py` what a rule is and how it is asked, `server/files.py` what the server knows about files, `server/builtin_rules.py` the ones it comes with, `server/rule_store.py` the rule file, `server/designer.py` dry run, "why" and "trash automatically"; `rules.js`, `rules.css`) | new work; nothing outside the module changes |
| S9 **built** | The watch site: `modules/watch/` (routes, `watch_library.py`, `watch_metadata.py`, `watch_skip.py`; `watch.html` with its script and style; `settings-watch.js`). Core additions: `hosts` (a site's own host names, a setting, and the short path `/watch`), `<!--module:id-->` pieces and `data-site` links in core pages, several sign-in sites, a warning when an old page hides a module's | the first whole site as a module; the music site needs the same additions. `chromaprint.py` (split out of `song_merge.py`) stays in the core, both use it |
| S10 **built** | The music site: `modules/music/` (routes and fourteen files that were next to `server.py`: catalogue, listening, loudness, tempo, genre map, song covers, song merge, Beat Saber levels; `companion.py` for the Spatial app; the music, genre map, share and merge pages; `settings-music.js`). Before it, on its own: `cover_frames.py` and `music_names.py` split out for the downloader, and the core, Party and upscaling ask for `music.catalog`, `music.catalog_now`, `music.sources`, `music.cover_response`, `music.share_preview` instead of reaching into its code. Core additions: `share_pages`; `after` of a settings section may name several | the largest part of `server.py`; uses the site pieces of S9 |

**Deploying S2.** Party is no longer part of `server.py`: a server keeps it only with the module installed. On the
host, before the safe restart that brings the new `server.py`: `venv/bin/python module_manager.py install party` (it
waits and is put in place by that start). `party_rooms.json` stays where it is and the rooms come back. Without the
install, `/party/<token>` and `/api/party*` answer 404 and the pages show no room button. The module can be installed
from the checkout only (Settings → Modules offers it as local) until `tools/publish_modules.py` has written
`modules/index2.json`.

**Deploying S3.** `module_manager.py install vr` on the host, before or after the restart (browser-only: in place at
once). Without it the VR buttons stay hidden, `/vr.html` is a 404 and shared previews offer no VR.

**Deploying S4.** 3D conversion is no longer part of `server.py`. On the host, before the safe restart that brings the
new `server.py`: `venv/bin/python module_manager.py install stereo3d` and `install vr` again (VR 1.1.0 finds the 3D
script at its new place; 1.0.0 shows everything in 2D on `/vr.html`). `stereo_names.py` is a new file next to
`server.py` and is imported at start; the old `stereo3d.py` there is no longer used. The queue
(`stereo3d_queue.json`), the cache and the `stereo3d` block of `config.json` stay where they are. Without the install:
no 3D button, no 3D section, `/api/media/3d/*` is a 404 (a POST a 405), nothing is converted, and the "3D only" filter
finds only the files that are 3D by nature.

**Deploying S5.** Smooth motion is no longer part of `server.py`. On the host, before the safe restart that brings the
new `server.py`: `venv/bin/python module_manager.py install interp`. `server.py`, `gpu_control.py` and `web_files/` go
together (`js/player-video.js` is new and every page with a video needs it); the old `interp_redo.py` and
`web_files/js/interp.js` are no longer used and are deleted. The redo queue (`interp_redo.json`), the `interpolation`
block of `config.json` and the segments on the vision worker stay where they are. Without the install: videos play from
their files, also for a viewer who had Smooth motion on; the gear is gone where its menu would be empty (watch, music
and share pages) and holds only "Turn the picture" on the media page; no settings section, no GPU row,
`/api/media/interp/*` is a 404, and a cut queues nothing for it.

**Deploying S6.** Live upscaling is no longer part of `server.py`. On the host, before the safe restart that brings the
new `server.py`: `venv/bin/python module_manager.py install upscale`. `server.py`, `gpu_control.py` and `web_files/` go
together; the old `web_files/js/upscale.js` is no longer used and is deleted. The cache, the `live_upscale` block of
`config.json`, `upscale_models.json`, `upscale_covers.json` and `upscale_cover_edges.json` stay where they are. An
existing Caddy configuration keeps working (the script now comes from `/api/public/*`). Without the install: pictures and
covers are shown as they are in the library, on the music page and on shared links; no settings section, no GPU row,
`/api/media/upscale*` is a 404 (a POST a 405); the watch site makes no new 4K artwork and shows the copies it has.

**Deploying S7.** The review queue and the automatic trash pass are no longer part of `server.py`. On the host, before the
safe restart that brings the new `server.py`: `venv/bin/python module_manager.py install review`. `server.py` and
`web_files/` go together (`js/next-shell.js` needs the new `js/media.js`); the old `media_review.py` next to `server.py`
is no longer used and can be deleted. `auto_trash_reasons` in `config.json` and the suggestions, answers and profiles
in the AI database stay where they are, as does what is in the trash. Without the install: no Review queue, Training
queue and Check my answers on the media page (`?view=review` opens the folder), no such setting,
`/api/media/review*`, `/api/media/training*`, `/api/media/labels*` and `/api/media/profiles*` are a 404 (a POST a 405),
and nothing is trashed automatically.

**Deploying S8.** Only the module changes: `venv/bin/python module_manager.py install review`, then a safe restart. The checks need
`tests/server_checks/review_rules_before.py` next to `review_check.py`. Nobody has to do anything in the designer: until the first save
there the rules and the setting are as before, except that the automatic pass leaves favourites and shared files in the queue.
Going back to 1.0.0 works as long as nobody has saved in the designer (the new column `labels.facts` in the AI database does not
disturb it). **After a save, first set `auto_trash_reasons` in `config.json` to `[]`** (not: remove the key, that means its two
defaults): 1.0.0 goes by it again and trashes whatever waits in the queue under those reasons, also what a changed rule put
there. Deleting `module_review_rules.json` under 1.1.0 is safe: the pass asks the rules again about each file.

**Deploying S9.** The watch site is no longer part of `server.py`. On the host, before the safe restart that brings the
new `server.py`: `venv/bin/python module_manager.py install watch`, and `install party` again (1.0.1: an invite to a watch
room on a server without the watch page shows the room instead of leading to a 404). `server.py`, `module_host.py`,
`module_manager.py`, `song_merge.py`, the new `chromaprint.py` and `web_files/` go together. **Delete the old
`web_files/watch.html`**, `web_files/js/watch.js` and `web_files/css/watch.css`: the old page would hide the module's
(the server says so at start and in Settings → Modules); `watch_library.py`, `watch_metadata.py` and `watch_skip.py` next
to `server.py` are no longer used. Everything the site has stored (`watch_*.json`, `watch_cache/`, `watch_skip_fp/`)
stays where it is. An existing `watch.` host keeps working without a setting. Without the install: `/watch`,
`/watch.html` and `/api/watch/*` are a 404, a `watch.` host shows the library, no link and no settings section.

**Deploying the setup part.** `module_setup.py` is a new file next to `server.py`; `module_manager.py` and `module_host.py`
import it at start, so the three go together.

**Deploying the worker's features.** `worker_features.py` is a new file next to `server.py`; `server.py` and `module_manager.py`
import it at start. `vision/features.json` and `vision/models.json` have to be in the server's folder too (without them the page
shows ids for names). A worker that was not updated yet answers 404, and the page says to update it.

Every phase changes `server.py` and is a **gated deploy**. S1 needs `module_host.py` deployed together with
`server.py` and `module_manager.py`: `server.py` imports it at start. Before the first module with server code is
published, run `tools/publish_modules.py` once so that `modules/index2.json` exists.

**Deploying the downloads.** The download queue is no longer part of `server.py`. On the host, before the safe restart that
brings the new `server.py`: `venv/bin/python module_manager.py install downloads`. `server.py` and `web_files/` go together;
the old `tool_updater.py`, `youtube_music_hook.py`, `youtube_rate_limit_guard.py`, `web_files/js/next-downloads.js` and
`web_files/css/next-downloads.css` are no longer used afterwards. **Keep `youtube_music_hook.py` and
`youtube_rate_limit_guard.py` on the host until the restart is through**: the old server starts them by their path after
every item of a YouTube download, and a safe restart lets running downloads finish; without them the songs of a running
playlist are not put in place. A `git pull` deletes them, so copy them aside before it and put them back after it, or pull
while no YouTube download is running. Delete them after the restart. `tasks.json`, `pipeline_usage.json`,
`tool_success.json`, `tool_updates.json`, `youtube_download_events.json`, the cookie files and the settings stay where they
are; the queue goes on where it was. Without the install: `/` opens the Timeline, no Downloads page and no Sync on a
playlist, `/api/download`, `/api/tasks`, `/api/pipes`, `/api/downloads/*` and `/api/music/sync` are a 404 (a POST a 405),
the queue file is left alone until the module is back, and yt-dlp and gallery-dl are no longer updated.

**Deploying the sync.** After the `downloads` module is in place and checked. On the host, in this order:

1. Before the `git pull`, which deletes the two old programs (a unit left on would then fail and start again and again):
   `systemctl --user disable --now atrihord-pixiv-follow.service atrihord-pixiv-tags.service`. This can take up to 5 minutes.
   A download the old program queued goes on in the server. `systemctl --user list-units 'atrihord-pixiv-*'` then shows none.
2. Delete both files from `~/.config/systemd/user/`, then `systemctl --user daemon-reload`.
3. `venv/bin/python module_manager.py install sync` and a safe restart. **The sync now stands still.**
4. Settings → Pixiv sync: switch on what is wanted. The follow job goes on from the old `pixiv_follow_sync.json`; it first
   makes sure for 150 s that nobody else writes that file. While an old program still runs, both jobs do nothing and the
   page says so.
5. Watch the page and the server's log (`[pixiv follow]`, `[pixiv tags]`) for the first day.
6. Later: withdraw the API key labelled `pixiv-sync`, if nothing else uses it.

All files next to `server.py` keep name and place (`pixiv_follow_sync.json`, `.settings.json`, `.pause`,
`pixiv_tags.sqlite3`, `pixiv_tag_sync.pause`, `pixiv_tag_priority.json`); `server_url` and `api_user` in the old settings
file are ignored, its other values hold until the page saves its own, and none may be faster than the page allows. Going back: switch the jobs off, restore the two programs and their units from git; the state files fit
both. Without the install nothing is synced; what is here stays.

**Deploying S10.** The music site is no longer part of `server.py`. Needs S9 and the downloads. On the host, in this order:

1. Before the `git pull`, copy `beat_tempo.py`, `music_tempo.py`, `music_loudness.py`, `music_bake.py` and `genre_map.py` aside, and put
   them back after it. **They have to stay until the restart is through**: the old server starts them by their path. Without
   them its tempo job stores "no tempo" for every song still waiting, and a stored answer is not asked for again.
2. `venv/bin/python module_manager.py install music`, and again `install downloads` (1.0.1), `install party` (1.0.2) and
   `install upscale` (1.0.1). All four wait for the same restart.
3. **Delete the old pages if they are still there** (a `git pull` does it, copying does not): in `web_files/`
   `music.html`, `genres.html`, `merges.html`, `music_share.html`, `js/music.js`, `js/genres.js`, `js/music_share.js`,
   `js/listen_time.js`, `css/music.css`, `css/genres.css`. An old page would hide the module's; the server says so at start and in
   Settings → Modules.
4. The safe restart. `server.py`, `module_host.py`, `module_manager.py`, `youtube_music_extractor.py`, the new `cover_frames.py` and
   `music_names.py` and `web_files/` go together.
5. Afterwards delete the five files of step 1; the other nine that moved (`beatsaber_gen.py`, `beatsaber_levels.py`, `genre_categories.py`,
   `music_library.py`, `music_listened.py`, `song_covers.py`, `song_merge.py`, `song_merge_report.py`, `video_offsets.py`) are no longer used either.

If step 2 is forgotten, the older versions do not start: they ask for names this `server.py` no longer exports, the log and
Settings → Modules name the missing one, and none of their routes exist. Without the downloads the sync does not start either
("needs the module(s) downloads"). The queue file is not touched. Install them and restart again.

Everything stored stays where it is, next to `server.py` (`music_*.json`, `music_*.sqlite`, `song_*.json`, `video_offsets.json`,
`genre_categories.json`, `genre_map.json`, `music_cover_cache/`), with the keys `song_merge` and `song_covers` of `config.json`. An existing `music.` host
keeps working without a setting. Settings → Music has the addresses and "Keep one copy of a song downloaded twice", which stood
under Downloads. Without the install: `/music`, `/music.html`, `/genres.html`, `/merges.html` and `/api/music/*` are a 404 (the sync of a
playlist too, with a reason), a `music.` host shows the library, a music link opens the general share page and still plays and
downloads its songs, and downloads store music as before.

## Auto-removal: the move (S7) and what is new (S8)

The review queue with its ten suggestion rules (`modules/review/server/media_review.py`, WHAT_BELONGS_WHERE.md) and the
automatic trash pass for the rules that are trusted (`/api/media/review/auto`, thread `auto-trash`) moved into a
module unchanged (S7). S8 is what the owner asked for on top:

- **A rule is data** (`server/rules.py`): `when` (all or any of its conditions; an entry may be one group of conditions, no
  deeper), `unless` (groups, each an exception) and an outcome: `keep`, `suggest` or `trash`. The conditions are over 24 facts
  (`FACTS`: where a file is from, tags and what else is in the picture, measurements, what people did with it). Rules that keep are
  asked first, then the others in their order; the first that applies decides.
- **Not known is not "no".** A fact the server does not have of a file (no face pass yet, length not measured) makes a condition
  unknown, through `not` and the groups too, and a rule applies only when it certainly does.
- **The ten reasons are eleven built-in rules** (`server/builtin_rules.py`; one reason is said by two). `review_rules_before.py`
  next to the check is the code as it was; `review_check.py` compares the two.
- **The rule file** is `module_review_rules.json` next to `server.py`, written only by a save in the designer. Without it the built-in
  rules apply and `auto_trash_reasons` in `config.json` says which trash by themselves; with it the settings field only shows. A
  file that is not well formed is refused whole and what was in force stays (at start: `module_review_rules_good.json`).
  A change of the format: raise `VERSION` in `server/rule_store.py` and add the step to `UPGRADES`.
- **What no rule can do**: the automatic pass never takes a file somebody decided on, anybody's favourite, or what a working
  share link reaches (`may_trash`); the last two are new. They wait in the queue instead. An unreadable list of shares stops the pass.
- **"Trash automatically" is a step of its own** (`POST /api/media/rules/<id>/arm`, never part of a save): it needs a dry run of
  exactly the saved rules in the last hour whose list of files was opened, and the number of files the person saw. A save that could
  make such a rule catch more (its conditions, a rule in front of it, a rule that keeps) puts it back to "suggest" and says so.
- **The designer** is the page view `rules` (`/media.html?view=rules`, admins). A dry run (`designer.py`) writes nothing. The library is read
  once in the background (thread `review-library`) and stays in memory until 20 minutes after the last question.

## Decisions (owner, 2026-12-24)

1. **How server code reaches an install: from the signed online index, like the browser files** (or from the local
   checkout via `install.sh` / the CLI). The owner's reasoning: whoever holds the signing key and the repo can already
   run anything on a server at its next `git pull`, and `tool_updater.py` (now in the downloads module) already installs code from PyPI. What is
   new, and accepted: an admin's browser session can now bring signed server code in (to run after a restart), and
   `atri_ed25519.py` plus the path checks in `module_manager.py` guard server code, not only browser files. Whoever
   points `MEDIA_MODULES_URL` / `MEDIA_MODULES_PUBKEY` elsewhere takes that source's risk knowingly.
   Kept as conditions: server code starts only with a restart, and Settings → Modules says "runs code on the server"
   before the install.
   **Changed 2026-12-25 (owner): a list that is not signed installs too, under a warning.** A list without a
   signature, or with one that is not the key's, is read and marked (`index["unsigned"]`, the overview's `unsigned`).
   Nothing installs from it by itself: Settings shows a warning above the table and asks before every install or
   update, and the server answers 409 to an install without `"unsigned": true`; the CLI prints the warning and
   wants `--unsigned` or a typed yes. The files are still checked against the list's hashes, and the conditions
   above stay. What is given up: with such a list nothing says who wrote it, so whoever can change the branch the
   installs read from decides what is installed. `tools/publish_modules.py --unsigned` writes such a list
   (`index2.json` alone; `index.json` stays signed for older installs, which refuse an unsigned list).

Still open, with recommendations:

2. **Defaults on an existing install.** When a feature becomes a module, an existing server must keep it.
   Recommendation: the deploy of each phase installs that module from the checkout; `install.sh` asks on new installs.
3. **Module dependencies.** `requires` in `module.json` for hard needs (built: load order, refusal when missing),
   `core.get()` for soft ones (party works without VR).
4. **Vision worker.** 3D, upscaling and interpolation need it. Recommendation: the worker stays one install; a module
   declares its GPU tasks, and without a worker the feature shows as unavailable, as today.

## Checks

- `py -3 tests/server_checks/module_host_check.py`: manifest rules for server files; an install waits and the start
  puts both halves in place or neither; the running code is not touched by an update or a removal; every door of
  `core`; a failing module (exception, `sys.exit`, a taken blueprint name) left out whole; unreadable folders;
  `requires`; events; what `state()` and `overview()` say. No Flask.
- `python tests/server_checks/modules_server_check.py <staged server.py>`: the two module sections of server.py on a
  Flask app of their own: who may ask what, install → restart → routes answer, update and removal wait, a failing
  module does not stop the server and leaves no route attached.
- `python tests/server_checks/party_check.py <staged server.py>`: as before, now against the module: installed into
  temp folders, loaded by `module_host` with the server's names faked, the real `send_media_file`, security headers,
  CSRF guard and write counter from the staged file; plus what the guest pages and the three page slots need.
- `python tests/server_checks/downloads_check.py <staged server.py>`: the whole life of a download on fake tools, with the
  downloads in the module or, on an older `server.py`, in the server: routes and who may use them, commands, rate limits, a
  shutdown in the middle and the queue after it, the settings, what other modules get, a queue file that cannot be read, a
  server without the module. No network, no real tool. The checks that take single functions out of the source text
  (`ytdlp_skips_check`, `task_retention_check`, `state_save_check`, `tool_health_check`, `dual_check`, `dedup_check` and
  others) find the moved ones through `module_part.with_module()`.
- `tests/server_checks/module_part.py` loads one module for a harness as the server would, with what `server.py` exports
  taken from the harness; `stand_ins` provides what a required module would (`sync_module_check.py`). `stereo3d_check.py` and `favorites3d_check.py` run the 3D module that way, `interp_server_check.py` the Smooth motion
  module; `settings_server_check`, `worker_status_check`, `gpu_setting_check` and `trim_redo_check` each also run without them.
- `python tests/server_checks/sync_module_check.py <staged server.py>`: the pixiv sync around its two jobs: switches, errors,
  safe restart, shutdown, what restarts keep of the pace, the settings with their bounds and daily limits, the old programs, the settings route, and the helper process for
  real with a stand-in for `curl_cffi`. No request to pixiv; most of it on a clock of its own. `pixiv_follow_check.py` and
  `pixiv_tag_sync_check.py` check what the jobs decide.
- `py -3 tests/ui/stereo3d_ui_check.py`: the real pages and the VR app in headless Chrome with the 3D module, and once
  without it (`--only without3d`; the other parts have names too and can run side by side).
- `py -3 tests/ui/player_video_ui_check.py`: the video player on the media, music, watch and share pages in headless
  Chrome, with the Smooth motion module (it really plays, from segments ffmpeg makes) and without it.
- `python tests/server_checks/review_check.py <staged server.py>`: the review module (or, on a `server.py` from before the
  move, the sections there) on real AI tables: every route and rule, the automatic pass, the setting, and a server without it.
  Also the general rules: the built-in ones against the code before them (`review_rules_before.py`), every fact, the
  dry run, the rule file, "trash automatically" and the protections against every outcome.
- `py -3 tests/ui/review_ui_check.py`: its three views in headless Chrome, wide and as the phone's deck, for a guest, on a
  server without the module, and `registerPageView` with a made-up module. `--tree DIR --looks FILE` compares two checkouts.
- `python tests/ui/rules_ui_check.py`: the rule designer in headless Chrome on the module's real server part and a made-up library
  of 1,000 files (needs Flask and numpy). `--serve` only starts that server, to look at the page by hand.
- `py -3 tests/server_checks/module_manager_check.py`: now also the two lists, an online install of server code, a
  tampered server file, a `module.json` that disagrees with the signed index, and what `publish_modules.py` writes.
- `python tests/server_checks/module_setup_check.py`: what a module needs on the host. The packages part needs a Python that
  can make a venv (real pip, wheels written by the check), the `setup` command needs Linux and an account that is not
  root (sudo, apt-get and apt-cache are stand-ins); a part that cannot run prints `SKIP`. Real sudo and apt: by hand.
- All of these run under `run_all.sh` (the first two print its `PASS` / `ALL PASS` lines).
- By hand, in a browser: the loader against fake modules (load order, not installed, a server part that runs, one
  that is off, a signed-out page), and Settings → Modules through `tests/ui/modules_settings_stub.py` with a test
  module that has server code (install waits, `/stub/restart`, remove). There is no automated check for these two.
