# Optional modules

Each folder here is one optional module: browser files (`.js`), plus `module.json`
(`id`, `name`, `version`, `description`, `files`; browser files may be `.js`, `.css`, `.html`, `.webp` and a
licence `.txt`; `pages`, `esm`, `root_pages`, `share_pages`, `hosts` and `public` say what the server's pages get of them, see
SERVER_MODULES_PLAN.md). A module may also carry server code: `.py` files under `server/`,
with `server/__init__.py` holding `register(core)`. Those are installed to `server_modules/<id>/` and loaded by
`server.py` at its next start (`module_host.py`, SERVER_MODULES_PLAN.md). Installing a module copies it to `web_files/js/modules/<id>/`,
which is git-ignored, so `git pull` never installs, updates or removes one.

- At install time: `install.sh` asks which ones to install, on a full screen or with `--plain` line by line
  (or `--modules visualizer,…|all|none`).
- Later: Settings → Server → Modules (admin), or `python3 module_manager.py list|install|update|remove|setup`.

`index2.json` + `index2.json.sig` are the signed list the Settings page installs from; `index.json` + `.sig` is the
same list without the modules that carry server code (all that older installs accept, and what a server reads
from a repo without an `index2.json`). Regenerate them with
`python3 tools/publish_modules.py --key <secret key file>` after changing a module, and raise its `version`.
See MODULE_SYSTEM_PLAN.md.

Without the key, `python3 tools/publish_modules.py --unsigned` writes `index2.json` alone, with no signature. A
server installs from a list that is not signed too, but never by itself: Settings → Modules shows a warning above
the table and asks before every install or update, and `module_manager.py install --online` / `update` print the
warning and want `--unsigned` or a typed yes. Every file is still checked against the list; what is missing is the
proof of who wrote the list, so whoever can change the branch decides what gets installed.

## When a module needs something on the host

Only modules with server code. Say it in `module.json`; the rules are in SERVER_MODULES_PLAN.md ("What a module needs on the
host") and `module_setup.py` checks them.

- `"needs": {"programs": {"smbd": {"apt": "samba"}}}`: a program and its Debian package. `"hint"` says where to get one that has no
  package; `"optional": "<what it is for>"` when the module also runs without it. Call it by `core.program("smbd")`.
  Leave out what AtriHord itself needs (ffmpeg, git, yt-dlp, gallery-dl).
- `"needs": {"pip": ["name==1.2.3"]}`: Python packages, exact versions, available as wheels. They go into the server's own
  environment and may not change a package that is there.
- `"setup": {"user": true}` and `setup/user.py`: anything else that needs no root, in under two minutes, safe to run twice.
- `"setup": {"root": {"does": "...", "undo": "..."}}` and `setup/root.sh`: the last resort. A person reads it and runs it with
  `python3 module_manager.py setup <id>`, so keep it short and safe to run twice. `$1` is the server's user, `$2`
  AtriHord's folder. Plain visible text only, 64 KB at most.

## When a module needs the GPU worker

`"worker": ["interp"]` names the features of the worker it cannot work without, `"worker_extra"` those it can also use (always there:
anything for non-commercial use only). The ids are in `vision/features.json`. Settings → Modules then says what the worker lacks
and shows the command for the GPU machine. The module is loaded all the same, so it has to say itself when its feature is not there.

## When a module adds a view to the media page

A script in the `after` slot of `media.html` (so it runs after `media.js` and before `next-shell.js`) puts the view's markup and its
sidebar row (`button.nx-row[data-nav="<name>"]`) into the page and calls `registerPageView(name, view)`. The comment above that
function in `web_files/js/media.js` lists what `view` can hold.

- A **browse view** (`?view=<name>`, over the folder, like Characters) has `card`, the id of its card in `#nxMain`:
  `registerPageView('review', { card: 'reviewCard', open: () => loadReview(), admin: true })`. Its row needs a click handler that calls
  `setBrowseView('<name>')`. Example: `modules/review/review.js`.
- A **destination** (`#<name>`, a place of its own, like the trash) has no `card`:
  `registerPageView('<name>', { open: () => ..., admin: true })`. The module's styles show it with
  `body[data-dest="<name>"]`, and hide `#foldersPane` the same way; the shell handles the row's click, Back and a reload.

`admin: true` keeps guests out of the view's address; the row needs `data-admin-only` or a place in the admin group, and the
routes check for themselves. A name can be registered once. Without the module a browse view's address opens
the folder, a destination's the Timeline.

## What happens while something is missing on the host

A module never starts with a required part missing. `python3 module_manager.py setup` shows what is missing and asks before
anything runs; `--print` only shows it.
