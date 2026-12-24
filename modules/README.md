# Optional modules

Each folder here is one optional module: browser files (`.js`), plus `module.json`
(`id`, `name`, `version`, `description`, `files`; browser files may be `.js`, `.css`, `.html`, `.webp` and a
licence `.txt`; `pages`, `esm`, `root_pages` and `public` say what the server's pages get of them, see
SERVER_MODULES_PLAN.md). A module may also carry server code: `.py` files under `server/`,
with `server/__init__.py` holding `register(core)`. Those are installed to `server_modules/<id>/` and loaded by
`server.py` at its next start (`module_host.py`, SERVER_MODULES_PLAN.md). Installing a module copies it to `web_files/js/modules/<id>/`,
which is git-ignored, so `git pull` never installs, updates or removes one.

- At install time: `install.sh` asks which ones to install (or `--modules visualizer,…|all|none`).
- Later: Settings → Server → Modules (admin), or `python3 module_manager.py list|install|update|remove`.

`index2.json` + `index2.json.sig` are the signed list the Settings page installs from; `index.json` + `.sig` is the
same list without the modules that carry server code (all that older installs accept, and what a server reads
from a repo without an `index2.json`). Regenerate them with
`python3 tools/publish_modules.py --key <secret key file>` after changing a module, and raise its `version`.
See MODULE_SYSTEM_PLAN.md.
