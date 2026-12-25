"""Server side of the optional modules: loads their server parts into server.py (SERVER_MODULES_PLAN.md).

module_manager.py keeps a module's server/ folder in server_modules/<id>/. At start-up server.py makes one Host
and calls load_all(): what module_manager had waiting (installs, updates, removals of modules with server code) is
put in place first, then every server part is imported and its

    def register(core): ...

in server/__init__.py is called with a Core, the door between a module and the server. Nothing in a module imports
server.py and nothing in server.py imports a module:

    core.need("require_admin")             a name server.py exports to modules (a clear error if it does not)
    bp = core.blueprint()                  a Flask blueprint for the module's routes; its root path is the module's
                                           server/ folder. Asking again for the same name gives the same blueprint
    core.provide("party.rooms", fn)        offer something to the core or to other modules
    core.get("upscale.ready")              ... and ask for it: None when no loaded module provides it
    core.on("download.finished", fn)       hear what the server announces with MODULES.emit(name, ...)
    core.on_start(fn)                      run once the real server starts (not in a harness that only imports)
    core.on_shutdown(fn)                   run when the server is told to stop
    core.restart_probe(label, fn)          safe restart waits while fn() returns a non-empty list (graceful_restart)
    core.on_restart_exit(label, fn)        flushed right before a safe restart exits
    core.hold_while_draining()             call before starting a job: blocks while a safe restart drains
    core.data_path("rooms.json")           a file of the module's own, next to server.py: module_<id>_rooms.json
    core.web_path("party.html")            one of the module's installed browser files (a page its own route serves)
    core.site_addresses(section)           the setting for the host names of the module's site ("hosts" below)
    core.site_url("watch")                 the address an admin gave a site, or "": for links that leave the page
    core.page_there("watch.html")          does the server have this page now, of its own or of a running module?
    core.program("smbd")                   where a program of module.json's "needs" is, or None. A daemon is found in an
                                           sbin folder, which is not on the server's PATH: call it by this path
    core.bind(globals(), NAMES)            a moved section keeps the names it was written against: each of NAMES
                                           becomes a global of the module file, taken from core.need()
    core.settings(section, fields, ...)    fields for the settings page: a section of the module's own, or more
                                           fields in one the server has (see Core.settings)

A section of server.py that moves into a module keeps its body: its routes are collected with a module-level
`routes = module_host.Routes()` and `@routes.route(...)` in place of `@app.route(...)`, and register(core) does
`core.bind(globals(), NAMES)` and `routes.attach(core.blueprint())`. A decorator of the server's that the section uses
(`@require_admin`) is needed while the file is still being imported, before bind() has run: the file says
`require_admin = module_host.late_decorator(globals(), "require_admin")` at its top.

What the server announces (core.on): "favorite.changed" (username, root id, path, on, favourited at),
"settings.changed" ({key: value} of what was saved), "gpu.changed" (the GPU setting or the vision worker is another
one: what was cached about it is out of date).

What the pages get of a module (its browser half, web_files/js/modules/<id>/), from its module.json:
    "pages":  {"music.html": {"head": [...css], "before": [...js], "after": [...js]}}
              the server puts these into the page where it says <!--modules:head-->, <!--modules:before--> and
              <!--modules:after--> (Host.page_html): plain tags in the page's own order, so a page script finds a
              module's globals the way it found them when the feature was part of the page
    "public": [...]   the files a signed-out visitor may load (Host.public_files, /api/public/assets/)
    "hosts":  {"watch": "watch.html"}      a root page that is a site: "/" on the hosts of its setting (<name>_site in
              config.json; the default, watch.*, is every host whose name starts with "watch."), and /watch everywhere
    "share_pages": {"music": "music_share.html"}      the page a shared link of that kind opens (Host.share_page). Without
              the module such a link opens the general share page
A core page keeps a piece of a module's in <!--module:watch-->...<!--/module:watch-->: it is there while the module
is. A link marked data-site="watch" or data-site="main" gets the full address when the site has a host of its own;
scripts find the same in window.AtriSites (Host.site_links).
Only modules that are in place and - if they have server code - running count: a module that is off adds nothing.

Rules this file keeps:
- Loaded at start, never while running. module_manager changes nothing in server_modules/<id>/ while a server may be
  running (it lets the change wait), so what a module imports later, inside a request, is still its own version.
  state() says which modules wait for a restart.
- All or nothing: what register() asked for is attached only after it returned and its blueprints were tried on a
  scratch app. A module that fails - an exception, a sys.exit, a route that does not register - is left out whole,
  reported with its error, and the server starts without it.
- "requires" in module.json: a module is loaded after the server parts it names; a required module without server
  code only has to be installed. One whose requirement is missing is refused.
- load_all() does not raise: a modules folder that cannot be read means a server without modules, and a line in
  the log.

Standalone on purpose: no import of server.py or Flask at module level, so a harness can drive it with a fake app
(tests/server_checks/module_host_check.py).
"""
import copy
import functools
import html as html_text
import importlib.util
import json
import os
import re
import sys
import threading
import time
import traceback
import urllib.parse

import module_manager
import module_setup

PACKAGE_PREFIX = "atri_module_"
BLUEPRINT_NAME_RE = re.compile(r"^[a-z0-9]{1,24}$")
SLOT_RE = re.compile(r"<!--modules:(%s)-->" % "|".join(module_manager.PAGE_SLOTS))
PIECE_RE = re.compile(r"<!--module:([a-z0-9-]{1,32})-->(.*?)<!--/module:\1-->", re.S)
SITE_LINK_RE = re.compile(r'<a\b[^>]*\sdata-site="([a-z0-9-]+)"[^>]*>')
HOST_NAME_RE = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")


def host_key(host):
    """A Host header or the host part of an address, in the form two of them are compared in: lower case, without
    the port a browser leaves out."""
    return re.sub(r":(80|443)$", "", (host or "").strip().lower())


def site_address(text):
    """The address of a site in its one form, https://films.example.net, or ValueError with what is wrong with it."""
    text = str(text or "").strip()
    try:
        parts = urllib.parse.urlsplit(text)
        port = parts.port
    except ValueError:
        raise ValueError("not an address: %s" % text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("write the whole address, like https://films.example.net, not: %s" % text)
    if parts.path not in ("", "/"):
        raise ValueError("only a host name, without a path: %s" % text)
    if parts.username is not None or parts.password is not None or "?" in text or "#" in text:
        raise ValueError("only https:// and a host name: %s" % text)
    try:
        host = parts.hostname.encode("idna").decode("ascii").lower()
    except UnicodeError:
        host = ""
    if not HOST_NAME_RE.fullmatch(host):
        raise ValueError("not a host name: %s" % text)
    return "%s://%s%s" % (parts.scheme, host, "" if port in (None, {"http": 80, "https": 443}[parts.scheme]) else ":%d" % port)


class Routes:
    """The routes of a module file, collected at import and put on its blueprint in register():

        routes = module_host.Routes()

        @routes.route("/api/party", methods=["GET", "POST"])
        def party_rooms(): ...

        def register(core):
            routes.attach(core.blueprint())
    """

    def __init__(self):
        self.rules = []

    def route(self, rule, **options):
        def remember(view_fn):
            self.rules.append((rule, dict(options), view_fn))
            return view_fn
        return remember

    def attach(self, blueprint):
        for rule, options, view_fn in self.rules:
            blueprint.add_url_rule(rule, options.pop("endpoint", view_fn.__name__), view_fn, **options)


class ModuleHostError(Exception):
    """A module asked for something the server does not offer."""


def late_decorator(module_globals, name):
    """A stand-in for a decorator of server.py that a moved section uses on its views, until core.bind() puts the real
    one in its place:

        require_admin = module_host.late_decorator(globals(), "require_admin")

    A view decorated with it looks the name up when it is called. The name belongs in NAMES like any other: one that
    is never bound makes every such view fail (RecursionError, a 500), it never lets a request through."""
    def decorate(fn):
        @functools.wraps(fn)
        def call(*args, **kwargs):
            return module_globals[name](fn)(*args, **kwargs)
        return call
    return decorate


class Settings:
    """What the settings page knows, for modules to add to: server.py's own SETTINGS_SCHEMA, DEFAULT_CONFIG and
    CONFIG, SETTINGS_READERS ({key: function}: a value that is not simply what config.json holds) and SETTINGS_CHECKS
    ([(keys, function)], asked when one of the keys is saved). They are filled in place, so server.py's settings
    functions read one list and know nothing of modules."""

    def __init__(self, schema, defaults, config, readers, checks):
        self.schema, self.defaults, self.config = schema, defaults, config
        self.readers, self.checks = readers, checks

    def section(self, sid):
        return next((s for s in self.schema if s["id"] == sid), None)

    def keys(self):
        return {f["key"] for s in self.schema for f in s["fields"]}

    @staticmethod
    def _place(items, new, after, name):
        """Put `new` behind the item called `after`; "" = first, None or a name that is not there = last. Of several
        names (a tuple) the first one that is there."""
        for one in after if isinstance(after, (tuple, list)) else (after,):
            at = next((i + 1 for i, item in enumerate(items) if item[name] == one), len(items))
            if at < len(items) or (items and items[-1][name] == one):
                break
        items[0 if after == "" else at:0 if after == "" else at] = new

    def apply(self, ask):
        if ask["title"] is not None:
            self._place(self.schema, [{"id": ask["section"], "title": ask["title"], "fields": list(ask["fields"])}],
                        ask["after"], "id")
        else:
            self._place(self.section(ask["section"])["fields"], ask["fields"], ask["after"], "key")
        for key, value in ask["defaults"].items():
            self.defaults[key] = value
            # The way load_config merges a block: config.json wins, what it lacks is filled in. In memory only; the
            # next save writes it.
            if key not in self.config:
                self.config[key] = copy.deepcopy(value)
            elif isinstance(value, dict) and isinstance(self.config[key], dict):
                for part, default in value.items():
                    self.config[key].setdefault(part, copy.deepcopy(default))
        self.readers.update(ask["read"])
        if ask["check"]:
            self.checks.append((tuple(f["key"] for f in ask["fields"]), ask["check"]))


def package_name(mid):
    return PACKAGE_PREFIX + mid.replace("-", "_")


class Core:
    """What one module sees of the server. Everything it asks for is kept here until register() has returned."""

    def __init__(self, host, manifest):
        self._host = host
        self.id = manifest["id"]
        self.version = manifest["version"]
        self.manifest = manifest
        self.base_dir = host.base_dir
        self._blueprints = {}
        self._provided = {}
        self._on_start = []
        self._on_shutdown = []
        self._probes = []
        self._exits = []
        self._listeners = []
        self._settings = []

    def on(self, event, fn):
        self._listeners.append((event, fn))

    def need(self, name):
        try:
            return self._host.exports[name]
        except KeyError:
            raise ModuleHostError("the server does not export %r to modules" % (name,))

    def blueprint(self, name="main", **kwargs):
        if not isinstance(name, str) or not BLUEPRINT_NAME_RE.match(name):
            raise ModuleHostError("bad blueprint name %r (lower-case letters and digits)" % (name,))
        if name in self._blueprints:
            if kwargs:
                raise ModuleHostError("the blueprint %r exists already: its options are set where it is made" % name)
            return self._blueprints[name]
        # The id's "-" becomes "_" and the name has none, so the name after the last "_" is the blueprint's and no
        # two modules can make the same one.
        bp = self._host.blueprint_factory("module_%s_%s" % (self.id.replace("-", "_"), name),
                                          package_name(self.id), **kwargs)
        self._blueprints[name] = bp
        return bp

    def provide(self, name, value):
        if name in self._host.provided or name in self._provided:
            raise ModuleHostError("%r is already provided" % (name,))
        self._provided[name] = value

    def get(self, name, default=None):
        return self._host.get(name, default)

    def on_start(self, fn):
        self._on_start.append(fn)

    def on_shutdown(self, fn):
        self._on_shutdown.append(fn)

    def restart_probe(self, label, fn):
        self._probes.append((label, fn))

    def on_restart_exit(self, label, fn):
        self._exits.append((label, fn))

    def hold_while_draining(self):
        if self._host.restart is not None:
            self._host.restart.hold_while_draining()

    def data_path(self, name):
        if not name or os.path.basename(name) != name or name.startswith("."):
            raise ModuleHostError("bad data file name %r" % (name,))
        return os.path.join(self.base_dir, "module_%s_%s" % (self.id, name))

    def web_path(self, name=""):
        """The module's installed browser folder (web_files/js/modules/<id>/), or one of its files."""
        folder = os.path.join(module_manager.INSTALL_DIR, self.id)
        if not name:
            return folder
        if name not in self.manifest["files"] or module_manager.server_side(name):
            raise ModuleHostError("%r is not a browser file of this module" % (name,))
        return os.path.join(folder, *name.split("/"))

    def program(self, name):
        if name not in ((self.manifest.get("needs") or {}).get("programs") or {}):
            raise ModuleHostError("%r is not among the programs in this module's needs" % (name,))
        return module_setup.find_program(name, module_setup.search_path(module_manager.SERVER_INSTALL_DIR, self.base_dir))

    def bind(self, module_globals, names):
        for name in names:
            module_globals[name] = self.need(name)

    def settings(self, section, fields, defaults=None, after=None, read=None, check=None):
        """Fields on the settings page, drawn, checked and saved like the server's own.

        section   {"id", "title"} for a section of the module's own, or the id of one that exists (the server's, or
                  one this module made before: a call per field gives a field its own `check`)
        fields    [{"key", "type", "label", ...}] as in SETTINGS_SCHEMA
        defaults  {top-level config.json key: value}: what holds until somebody saves another value
        after     where it goes: the id of the section (or, in an existing section, the key of the field) it follows, or a
                  tuple of them: the first that is there (another module's section may not be);
                  "" = first; None, or one that is not there because its module is not installed = last
        read      {key: fn()} for a value that is not simply what config.json holds
        check     fn({key: new value of everything being saved}) -> {key: what is wrong}, asked when one of these
                  fields is saved; anything it returns refuses the whole save

        The values stay in config.json when the module goes, and are used again when it comes back."""
        book = self._host.settings
        if book is None:
            raise ModuleHostError("this server takes no settings from modules")
        own = [a for a in self._settings if a["title"] is not None]
        taken_ids = {s["id"] for s in book.schema} | {a["section"] for a in own}
        title = None
        if isinstance(section, dict):
            if set(section) != {"id", "title"} or not all(isinstance(v, str) and v for v in section.values()):
                raise ModuleHostError("a new settings section is {\"id\": ..., \"title\": ...}, not %r" % (section,))
            section, title = section["id"], section["title"]
            if section in taken_ids:
                raise ModuleHostError("there is a settings section %r already" % section)
        elif section not in taken_ids:
            raise ModuleHostError("there is no settings section %r" % (section,))
        fields = copy.deepcopy(list(fields))
        defaults, read = copy.deepcopy(dict(defaults or {})), dict(read or {})
        keys = [f.get("key") for f in fields]
        if not fields or any(not isinstance(f.get(k), str) or not f[k] for f in fields for k in ("key", "type", "label")):
            raise ModuleHostError("a settings field needs a key, a type and a label")
        taken = book.keys() | {f["key"] for a in self._settings for f in a["fields"]}
        twice = sorted({k for k in keys if k in taken or keys.count(k) > 1})
        if twice:
            raise ModuleHostError("settings that exist already: %s" % ", ".join(twice))
        known = dict(book.defaults)
        for ask in self._settings:
            known.update(ask["defaults"])
        clash = sorted(set(defaults) & set(known))
        if clash:
            raise ModuleHostError("defaults that exist already: %s" % ", ".join(clash))
        known.update(defaults)
        if set(read) - set(keys):
            raise ModuleHostError("read names no field of this call: %s" % ", ".join(sorted(set(read) - set(keys))))
        for key in keys:
            node = known
            for part in key.split("."):
                node = node.get(part, KeyError) if isinstance(node, dict) else KeyError
            if node is KeyError and key not in read:
                raise ModuleHostError("the setting %r has no default" % key)
        try:
            json.dumps([fields, defaults])
        except (TypeError, ValueError) as exc:
            raise ModuleHostError("settings fields and defaults must be plain JSON: %s" % exc)
        self._settings.append({"section": section, "title": title, "fields": fields, "defaults": defaults,
                               "after": after, "read": read, "check": check})

    def site_addresses(self, section, after=None):
        """The setting for the host names of this module's site ("hosts" in module.json): a list, one per line, with
        "<name>.*" as its default. An emptied list is a value like any other: the site then has no host of its own."""
        for name in self.manifest.get("hosts") or {}:
            key = name + "_site.addresses"
            text = ("Hosts whose front page this site is, one per line, like https://films.example.net. \"%s.*\" is every host whose "
                    "name begins with \"%s.\"; it can be deleted, the site is always at /%s too. A new address also needs DNS, the "
                    "reverse proxy and the sign-in site (README)." % (name, name, name))
            if not self._host.exports.get("PUBLIC_URL"):
                text += " MEDIA_PUBLIC_URL is not set, so the pages do not link to these addresses."
            self.settings(section, [{"key": key, "type": "lines", "label": "Addresses of its own", "help": text}],
                          defaults={name + "_site": {"addresses": [name + ".*"]}}, after=after,
                          check=lambda new, name=name, key=key: self._host.site_problems(name, key, new.get(key)))

    def site_url(self, name):
        return self._host.site_url(name)

    def page_there(self, name):
        return name in self._host.root_pages() or os.path.isfile(os.path.join(self._host.web_dir(), name))

    def log(self, text):
        self._host.log("[module %s] %s" % (self.id, text))


class Host:
    def __init__(self, app, base_dir, exports=None, restart=None, blueprint_factory=None, dry_run=None, log=None,
                 settings=None, cache_s=5.0):
        self.app = app
        self.base_dir = base_dir
        self.exports = dict(exports or {})
        self.restart = restart
        self.settings = settings    # a Settings, or None: modules cannot add any
        # With the real Flask (no factory given) the blueprints of a module are first registered on a scratch app:
        # a route that cannot be registered is found there, before anything touches the real one.
        self.dry_run = dry_run if dry_run is not None else (_flask_dry_run if blueprint_factory is None else None)
        self.blueprint_factory = blueprint_factory or _flask_blueprint
        self.log = log or (lambda text: print(text, flush=True))
        self.provided = {}
        self.loaded = {}            # id -> {"version", "fingerprint", "error"}; error None = running
        self.notes = {}             # id -> what went wrong putting a waiting change in place at this start
        self._on_start = []
        self._on_shutdown = []
        self._listeners = {}        # event name -> [fn]
        self._lock = threading.Lock()
        self._started = False
        self.cache_s = cache_s      # how long active() is reused: pages and public files ask it on every request
        self._active = (0.0, {})

    # ---- loading ------------------------------------------------------------------------------------------------
    def load_all(self):
        """Put in place what waited, then import and register every server part, dependencies first. Never raises."""
        module_setup.IN_SERVER = True
        try:
            module_setup.remember_path(module_manager.SERVER_INSTALL_DIR)
        except OSError as exc:                     # only `module_manager.py setup` misses it
            self.log("[Warning] modules: the server's PATH could not be stored (%s)" % exc)
        try:
            for mid, error in module_manager.apply_pending().items():
                if error:
                    self.notes[mid] = "the change that waited was not put in place: " + error
                    self.log("[Warning] module %s: %s" % (mid, self.notes[mid]))
                else:
                    self.log("[Info] module %s: the change that waited is in place" % mid)
            found = module_manager.server_installed()
            # Installed modules that have no server code at all: requiring one of those is met by its being there.
            browser_only = {mid for mid, m in module_manager.installed().items()
                            if "error" not in m and not module_manager.has_server(m)} - set(found)
        except OSError as exc:
            self.log("[Warning] no modules loaded: the modules folders cannot be read (%s)" % exc)
            return self.loaded

        def lacks(manifest):
            return sorted(r for r in manifest.get("requires", [])
                          if r not in browser_only and not self.running(r))

        waiting = {}
        for mid, manifest in found.items():
            if "error" in manifest:
                self._failed(mid, None, manifest["error"])
            else:
                waiting[mid] = manifest
        while waiting:
            ready = sorted(mid for mid, m in waiting.items() if not lacks(m))
            if not ready:
                for mid, m in waiting.items():
                    self._failed(mid, m, "needs the module(s) %s, which are not running" % ", ".join(lacks(m)))
                break
            for mid in ready:
                self._load(waiting.pop(mid))
        for mid, text in self.hidden_pages().items():
            self.notes[mid] = "; ".join(filter(None, [self.notes.get(mid), text]))
            self.log("[Warning] module %s: %s" % (mid, text))
        return self.loaded

    def _failed(self, mid, manifest, error):
        self.loaded[mid] = {"version": (manifest or {}).get("version"), "error": error,
                            "fingerprint": module_manager.server_fingerprint(mid)}
        self.log("[Warning] module %s not loaded: %s" % (mid, error))

    def _load(self, manifest):
        mid = manifest["id"]
        fingerprint = module_manager.server_fingerprint(mid)
        folder = os.path.join(module_manager.SERVER_INSTALL_DIR, mid, "server")
        name = package_name(mid)
        core = Core(self, manifest)
        try:
            unmet = module_manager.unmet(mid, manifest)
        except (module_manager.ModuleError, OSError) as exc:
            unmet = "what it needs could not be looked up (%s)" % exc
        if unmet:
            self._failed(mid, manifest, unmet)
            self.loaded[mid]["unmet"] = True
            return
        try:
            spec = importlib.util.spec_from_file_location(name, os.path.join(folder, "__init__.py"),
                                                          submodule_search_locations=[folder])
            package = importlib.util.module_from_spec(spec)
            sys.modules[name] = package
            spec.loader.exec_module(package)
            package.register(core)
            blueprints = list(core._blueprints.values())
            taken = [bp.name for bp in blueprints if bp.name in getattr(self.app, "blueprints", {})]
            if taken:
                raise ModuleHostError("blueprint name(s) already in use: %s" % ", ".join(taken))
            if self.dry_run is not None:
                self.dry_run(self.app, blueprints)
            # Nothing of the module is attached before this line; from here on nothing is expected to fail (the
            # names are free and every route registered on the scratch app).
            for bp in blueprints:
                self.app.register_blueprint(bp)
        except BaseException as exc:            # a module that calls sys.exit must not stop the server either
            if isinstance(exc, KeyboardInterrupt):
                raise
            for key in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
                del sys.modules[key]
            self.log(traceback.format_exc().rstrip())
            self._failed(mid, manifest, "%s: %s" % (type(exc).__name__, exc))
            return
        self.provided.update(core._provided)
        self._on_start += core._on_start
        self._on_shutdown += core._on_shutdown
        for event, fn in core._listeners:
            self._listeners.setdefault(event, []).append(fn)
        for ask in core._settings:
            self.settings.apply(ask)
        if self.restart is not None:
            for label, fn in core._probes:
                self.restart.add_probe(label, fn)
            for label, fn in core._exits:
                self.restart.on_exit(label, fn)
        self.loaded[mid] = {"version": manifest["version"], "error": None, "fingerprint": fingerprint}
        self.log("[Info] module %s %s loaded" % (mid, manifest["version"]))

    # ---- what the core asks ---------------------------------------------------------------------------------------
    def get(self, name, default=None):
        return self.provided.get(name, default)

    def emit(self, event, *args, **kwargs):
        """Announce something to the modules that asked to hear it (core.on). Runs the listeners in the caller's
        thread, one after the other; one that raises is logged and does not stop the others or the caller. With no
        listener this costs a dictionary lookup, so the server may announce freely."""
        for fn in self._listeners.get(event, ()):
            try:
                fn(*args, **kwargs)
            except Exception as exc:
                self.log("[Warning] a module's %s listener failed: %s: %s" % (event, type(exc).__name__, exc))

    def running(self, mid):
        entry = self.loaded.get(mid)
        return bool(entry) and not entry["error"]

    def start(self):
        """The real server is starting (server.py's __main__): run the modules' on_start hooks, once."""
        with self._lock:
            if self._started:
                return
            self._started = True
        self._run(self._on_start, "start")

    def shutdown(self):
        """The server was told to stop: run the on_shutdown hooks, last registered first."""
        self._run(list(reversed(self._on_shutdown)), "shutdown")

    def _run(self, hooks, what):
        for fn in hooks:
            try:
                fn()
            except Exception as exc:
                self.log("[Warning] a module's %s hook failed: %s: %s" % (what, type(exc).__name__, exc))

    # ---- what the pages ask ---------------------------------------------------------------------------------------
    def state(self):
        """{id: {"version", "running", "error", "restart", "note"}} for every module with a server part: loaded, in
        place, or waiting. "restart" is what the next start will do with the server part: "load" it for the first
        time, "update" it, "unload" it, or None (also while a waiting install lacks something a restart does not bring)."""
        try:
            on_disk = module_manager.server_installed()
            waits = module_manager.pending()
        except OSError:
            on_disk, waits = {}, {}
        ids = set(self.loaded) | set(on_disk) | {mid for mid, w in waits.items() if w["server"]}
        out = {}
        for mid in sorted(ids):
            entry, w = self.loaded.get(mid), waits.get(mid)
            here = entry is not None or mid in on_disk
            if w and module_manager.held_back(mid, waits):
                restart = None                   # it needs something else first; see the row's "needs"
            elif w and (w["action"] == "remove" or not w["server"]):
                restart = "unload" if here else None
            elif w:
                restart = "update" if here else "load"
            elif entry is None:
                restart = "load"                 # in place but not loaded: put there by hand since the start
            elif mid not in on_disk or module_manager.server_fingerprint(mid) != entry["fingerprint"]:
                restart = "update" if mid in on_disk else "unload"      # changed by hand since the start
            elif entry.get("unmet") and not self._unmet_now(mid, on_disk[mid]):
                restart = "load"                 # what it needed is there now
            else:
                restart = None
            out[mid] = {"version": (entry or {}).get("version"), "running": self.running(mid),
                        "error": (entry or {}).get("error"), "restart": restart, "note": self.notes.get(mid)}
        return out

    @staticmethod
    def _unmet_now(mid, manifest):
        try:
            return "error" in manifest or module_manager.unmet(mid, manifest)
        except (module_manager.ModuleError, OSError):
            return True

    def enabled(self):
        """{id: version} of the server parts that are running: what any signed-in page may know."""
        return {mid: e["version"] for mid, e in self.loaded.items() if not e["error"]}

    def active(self):
        """{id: manifest} of the modules whose browser files the pages may use: in place, and - if the module has
        server code - with its server part running."""
        at, found = self._active
        if time.monotonic() - at < self.cache_s and at:
            return found
        try:
            found = {mid: m for mid, m in module_manager.installed().items()
                     if "error" not in m and (not module_manager.has_server(m) or self.running(mid))}
        except OSError:
            found = {}
        self._active = (time.monotonic(), found)
        return found

    def page_html(self, page, html, public=False, host=None):
        """A page's HTML with its slots filled: the tags of the active modules that name this page. public: the page
        is one a signed-out visitor gets (a share page), so the tags point below /api/public/ and only files a
        module lists as "public" are put in. host: the one the page was asked on, for the links between the sites."""
        if "<!--module" not in html:
            return html
        active = self.active()
        html = PIECE_RE.sub(lambda m: m.group(2) if m.group(1) in active else "", html)
        links = {} if public else self.site_links(host)
        if links:
            html = SITE_LINK_RE.sub(lambda m: self._site_link(m, links), html)
        base = "/api/public/assets/js/modules/" if public else "/js/modules/"

        def tags(match):
            slot, out = match.group(1), []
            if slot == "head" and links:
                out.append("<script>window.AtriSites = %s;</script>" % json.dumps(links).replace("<", "\\u003c"))
            for mid in sorted(active):
                manifest = active[mid]
                for name in ((manifest.get("pages") or {}).get(page) or {}).get(slot, ()):
                    if public and name not in manifest.get("public", ()):
                        continue
                    url = "%s%s/%s?v=%s" % (base, mid, name, manifest["version"])
                    if slot == "head":
                        out.append('<link rel="stylesheet" href="%s">' % url)
                    else:
                        kind = ' type="module"' if name in manifest.get("esm", ()) else ""
                        out.append('<script%s src="%s"></script>' % (kind, url))
            return "\n  ".join(out)
        return SLOT_RE.sub(tags, html)

    @staticmethod
    def _site_link(match, links):
        """An <a data-site="..."> with the full address in its href, when there is one."""
        to = links.get(match.group(1))
        if not to:
            return match.group(0)
        return re.sub(r'(\shref=")([^"]*)', lambda m: m.group(1) + html_text.escape(to) + (m.group(2) if match.group(1) == "main" else ""),
                      match.group(0), count=1)

    def web_dir(self):
        return self.exports.get("WEB_FILES_DIR") or os.path.dirname(os.path.dirname(module_manager.INSTALL_DIR))

    def sites(self):
        """{"watch": (page, [entries])} of the active modules; an entry is a full address or "watch.*". Where two
        modules bring the same name, the one whose id sorts first has it."""
        out, config = {}, self.settings.config if self.settings is not None else {}
        for mid in sorted(self.active()):
            for name, page in (self.active()[mid].get("hosts") or {}).items():
                block = config.get(name + "_site")
                lines = block.get("addresses") if isinstance(block, dict) else None
                if not isinstance(lines, list):           # never set. An empty list is set: no host of its own
                    lines = [name + ".*"]
                entries = []
                for line in lines:
                    try:
                        entries.append(line if line == name + ".*" else site_address(line))
                    except ValueError:                    # edited into config.json by hand
                        continue
                out.setdefault(name, (page, entries))
        return out

    def site_problems(self, name, key, lines):
        """The check of the setting (core.site_addresses): {key: what is wrong}, or {}."""
        taken = {host_key(urllib.parse.urlsplit(u).netloc): what
                 for urls, what in (([self.exports.get("PUBLIC_URL")], "the main address"), (self.exports.get("AUTH_URLS") or (), "the sign-in site"))
                 for u in urls if u}
        for other, (_, entries) in self.sites().items():
            if other != name:
                taken.update({host_key(e.split("://")[1]): "the site \"%s\"" % other for e in entries if "://" in e})
        for line in lines or ():
            if line == name + ".*":
                continue
            try:
                host = host_key(site_address(line).split("://")[1])
            except ValueError as exc:
                return {key: str(exc)}
            if host in taken:
                return {key: "that is %s already: %s" % (taken[host], line)}
        return {}

    def front_page(self, host):
        """The page that is "/" on this host, or None. A full address of any site goes before the "watch.*" entries."""
        sites = self.sites()
        for page, entries in sites.values():
            if any("://" in e and host_key(e.split("://")[1]) == host_key(host) for e in entries):
                return page
        for name, (page, entries) in sites.items():
            if name + ".*" in entries and (host or "").split(":")[0].lower().startswith(name + "."):
                return page
        return None

    def short_page(self, path):
        """The page for "watch" or "watch/" (the address without its first slash), or None. A file or folder of that
        name in web_files goes first; so does any route, as this is asked by the route that catches the rest."""
        name = path[:-1] if path.endswith("/") else path
        if "/" in name or "." in name:                    # every script and picture is asked about
            return None
        page = self.sites().get(name, (None,))[0]
        return page if page and not os.path.exists(os.path.join(self.web_dir(), name)) else None

    def site_url(self, name):
        """The first full address of a site, or "" when it has none."""
        return next((e for e in self.sites().get(name, (None, ()))[1] if "://" in e), "")

    def site_home(self, host):
        """The address of the site that has this host as a full address, or ""."""
        return next((e for _, entries in self.sites().values() for e in entries
                     if "://" in e and host_key(e.split("://")[1]) == host_key(host)), "")

    def site_links(self, host):
        """{"main": "https://media.example.org", "watch": "https://films.example.net/"}: the addresses a page asked on
        this host needs in full, because they are on another one. Empty when the host is not known - the main address
        or one of a site - so that somebody in the home network is not sent out to the public name."""
        main, here = self.exports.get("PUBLIC_URL") or "", host_key(host)
        at_main = bool(main) and here == host_key(urllib.parse.urlsplit(main).netloc)
        if not main or not (at_main or self.site_home(host)):
            return {}
        out = {} if at_main else {"main": main}
        for name, (_, entries) in self.sites().items():
            if any("://" in e and host_key(e.split("://")[1]) == here for e in entries):
                continue                                  # already there
            url = self.site_url(name)
            if url or not at_main:
                out[name] = url + "/" if url else "%s/%s" % (main, name)
        return out

    def hidden_pages(self):
        """{id: text} for the modules whose page nobody sees, because web_files has something of that name: most likely
        the page from before the feature became a module."""
        out = {}
        for mid, manifest in self.active().items():
            names = [n for n in list(manifest.get("root_pages", ())) + list(manifest.get("hosts") or ())
                     if os.path.exists(os.path.join(self.web_dir(), n))]
            if names:
                out[mid] = "web_files/%s hides what this module brings under that name; delete it" % ", web_files/".join(names)
        return out

    def share_page(self, view):
        """The file of the page a shared link of this kind opens, or None. Of two modules the one whose id sorts first."""
        for mid, manifest in sorted(self.active().items()):
            name = (manifest.get("share_pages") or {}).get(view)
            if name:
                return os.path.join(module_manager.INSTALL_DIR, mid, name)
        return None

    def root_pages(self):
        """{"vr.html": path}: the pages the active modules bring that the server also serves at /<name>. Where two
        modules bring the same name, the one whose id sorts first has it."""
        out = {}
        for mid in sorted(self.active()):
            for name in self.active()[mid].get("root_pages", ()):
                out.setdefault(name, os.path.join(module_manager.INSTALL_DIR, mid, name))
        return out

    def public_files(self):
        """Paths under web_files that a signed-out visitor may load: what the active modules list as "public"."""
        return frozenset("js/modules/%s/%s" % (mid, name)
                         for mid, manifest in self.active().items() for name in manifest.get("public", ()))

    def off(self):
        """The modules that need a server part which is not running - it failed to load, or the browser files are
        in place without it: pages show nothing of those, whatever the module's own module.js says."""
        out = {mid for mid, e in self.loaded.items() if e["error"]}
        try:
            out |= {mid for mid, m in module_manager.installed().items()
                    if "error" not in m and module_manager.has_server(m) and not self.running(mid)}
        except OSError:
            pass
        return sorted(out)


def _flask_blueprint(name, import_name, **kwargs):
    # import_name is the module's package: Flask takes the blueprint's root path (static and template folders)
    # from it, so that is the module's server/ folder and not the server's working directory.
    from flask import Blueprint
    return Blueprint(name, import_name, **kwargs)


def _flask_dry_run(app, blueprints):
    from flask import Flask
    scratch = Flask(app.import_name)
    scratch.url_map.converters.update(app.url_map.converters)      # a route may use one of the server's own
    for bp in blueprints:
        scratch.register_blueprint(bp)
