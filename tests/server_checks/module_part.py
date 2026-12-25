"""For the harnesses in this folder: load the server part of an optional module (modules/<id>/) the way the server
does, without the server.

    import module_part
    part = module_part.load(SERVER, "stereo3d", exports, base_dir=TMP)
    m = part.names                      the module's own namespace, to call its functions and to put fakes in
    part.host.emit("favorite.changed", ...)      what the server announces
    part.host.get("stereo3d.ready_paths")        what the module provides
    part.schema, part.defaults, part.config      what its core.settings() put there

module_manager installs the module from its source into temp folders and module_host loads it onto a Flask app, both
taken from next to the staged server.py. The source is modules/<id> next to the staged file, else in $LIVE_DIR, else
in the repo this file is in. Nothing it starts by itself runs: the on_start hooks (threads) wait for part.host.start().

`exports` is what server.py exports: a dict of values, or a function (name) -> value that is asked for every name in
the module's NAMES - a harness that has the server's functions out of its AST hands over its lookup.
"""
import ast
import atexit
import json
import os
import shutil
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))


def source(server_py, mid):
    """The folder modules/<mid> to test."""
    places = [os.path.dirname(os.path.abspath(server_py))]
    if os.environ.get("LIVE_DIR"):
        places.append(os.environ["LIVE_DIR"])
    places.append(os.path.dirname(os.path.dirname(HERE)))
    for place in places:
        folder = os.path.join(place, "modules", mid)
        if os.path.isfile(os.path.join(folder, "module.json")):
            return folder
    sys.exit("FAIL no modules/%s in %s" % (mid, ", ".join(places)))


class _Asked(dict):
    """Exports looked up when the module asks for them."""

    def __init__(self, lookup):
        super().__init__()
        self._lookup = lookup

    def __missing__(self, name):
        self[name] = value = self._lookup(name)
        return value


def _stand_in(mm, tmp, mid):
    """A module of this name that only provides what load()'s stand_ins say."""
    folder = os.path.join(tmp, "stand_ins", mid)
    os.makedirs(os.path.join(folder, "server"))
    files = {"module.json": json.dumps({"id": mid, "name": mid, "version": "0.0.1", "description": "stand-in",
                                        "files": ["module.json", "module.js", "server/__init__.py"]}),
             "module.js": "",
             "server/__init__.py": "def register(core):\n"
                                   "    for name, value in core.need('stand_in:' + core.id).items():\n"
                                   "        core.provide(name, value)\n"}
    for name, text in files.items():
        with open(os.path.join(folder, *name.split("/")), "w", encoding="utf-8") as fh:
            fh.write(text)
    mm.install_local(mid, os.path.dirname(folder))


def load(server_py, mid, exports, base_dir, app=None, config=None, schema=None, defaults=None, readers=None,
         checks=None, restart=None, log=None, stand_ins=None):
    """The loaded module; exits with a FAIL line when it does not load. schema, defaults, config, readers and checks
    are the server's own SETTINGS_SCHEMA, DEFAULT_CONFIG, CONFIG, SETTINGS_READERS and SETTINGS_CHECKS when the
    harness has them (filled in place, as in server.py), else empty ones. stand_ins: {id: {name: value}} for the
    modules this one requires: each is there and provides these."""
    folder = source(server_py, mid)
    stage = os.path.dirname(os.path.abspath(server_py))
    if stage not in sys.path:
        sys.path.insert(0, stage)
    write_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True     # no __pycache__ beside the source
    try:
        import flask
        import module_host
        import module_manager as mm
        tmp = tempfile.mkdtemp(prefix="module_part_")
        atexit.register(shutil.rmtree, tmp, ignore_errors=True)
        mm.INSTALL_DIR = os.path.join(tmp, "web_files", "js", "modules")
        mm.PREVIOUS_DIR = os.path.join(mm.INSTALL_DIR, ".previous")
        mm.REMOVED_DIR = os.path.join(mm.INSTALL_DIR, ".removed")
        mm.SERVER_INSTALL_DIR = os.path.join(tmp, "server_modules")
        for other in stand_ins or {}:
            _stand_in(mm, tmp, other)
        mm.install_local(mid, os.path.dirname(folder))
        part = types.SimpleNamespace(
            app=app if app is not None else flask.Flask("module_part"),
            schema=[] if schema is None else schema, defaults={} if defaults is None else defaults,
            config={} if config is None else config, readers={} if readers is None else readers,
            checks=[] if checks is None else checks)
        said = []
        part.host = module_host.Host(
            part.app, base_dir, restart=restart, log=log or said.append, cache_s=0,
            settings=module_host.Settings(part.schema, part.defaults, part.config, part.readers, part.checks))
        part.host.exports = _Asked(exports) if callable(exports) else dict(exports)
        for other, provides in (stand_ins or {}).items():
            part.host.exports["stand_in:" + other] = provides
        part.host.load_all()
    finally:
        sys.dont_write_bytecode = write_bytecode
    if not part.host.running(mid):
        print("\n".join(said))
        sys.exit("FAIL the module %s did not load: %s" % (mid, (part.host.loaded.get(mid) or {}).get("error")))
    part.package = sys.modules[module_host.package_name(mid)]
    part.names = vars(part.package)
    return part


def load_beside(server_py, mid, ns, load_name, base_dir, **fakes):
    """load() for a harness that takes the server's functions out of its AST into `ns`, one at a time with
    load_name(name): the module gets its exports from there, the harness's own fakes among them (`fakes` are put in
    first), and its settings go into that server's own schema, defaults and config. A fake for one of the module's
    NAMES that comes later has to be put into part.names."""
    ns.update(fakes)

    def of_server(name):
        if name not in ns:
            load_name(name)
        return ns[name]
    return load(server_py, mid, of_server, base_dir, app=of_server("app"), config=of_server("CONFIG"),
                schema=of_server("SETTINGS_SCHEMA"), defaults=of_server("DEFAULT_CONFIG"),
                readers=of_server("SETTINGS_READERS"), checks=of_server("SETTINGS_CHECKS"))


def with_module(server_py, mid):
    """The AST of server.py followed by that of the module's server/__init__.py, for a harness that takes single
    functions out of the source text and runs them on fakes: a section that moved into a module is found where it was.
    Of a name both have, only the server's is in it. What the module's register() fills in (paths, queues) is None or
    empty there: the harness puts its own in its place."""
    import ast
    with open(server_py, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), server_py)
    path = os.path.join(source(server_py, mid), "server", "__init__.py")
    with open(path, encoding="utf-8") as fh:
        moved = ast.parse(fh.read(), path)

    def names(node):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            return {node.name}
        return {t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)}
    known = set().union(*(names(node) for node in tree.body))
    tree.body += [node for node in moved.body if not names(node) & known]
    return tree


class Names:
    """For a harness that was written while a feature was still in server.py: the staged server's top-level names, loaded
    from its AST one at a time, with a module's names over them. ns["x"] is the module's x if it has one, else the
    server's; ns["x"] = fake puts the fake where either looks for it. Put fakes for what the module asks of the
    server (its NAMES) in before use_module().

        ns = module_part.Names(SERVER, BASE)
        ns["get_authenticated_user"] = lambda: USER
        ns.use_module("music", tmp)
        ns.resolve(lambda: ns["music_cover"]())        names still missing are loaded on the way
    """

    def __init__(self, server_py, base, tolerate=Exception, beside=None):
        """beside: a second module whose functions are tested with the first one's, as with_module() finds them."""
        self.server_py, self.defs, self.part = server_py, {}, None
        stage = os.path.dirname(os.path.abspath(server_py))
        if stage not in sys.path:
            sys.path.insert(0, stage)           # the server's own imports
        self.server = {"__name__": "harness", "__file__": os.path.join(base, "server.py")}
        with open(server_py, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        if beside:
            tree = with_module(server_py, beside)
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                try:
                    self._run(node)
                except tolerate:
                    pass
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                self.defs[node.name] = node
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        self.defs.setdefault(t.id, node)

    def _run(self, node):
        exec(compile(ast.Module(body=[node], type_ignores=[]), self.server_py, "exec"), self.server)

    def use_module(self, mid, base_dir):
        """Put the module on this server's app. Returns module_part.load()'s result."""
        self.part = load_beside(self.server_py, mid, self.server, self.load, base_dir)
        self.server["MODULES"] = self.part.host
        return self.part

    def file(self, name):
        """One file of the module's server part, the same object its routes use."""
        import importlib
        return importlib.import_module(self.part.package.__name__ + "." + name)

    def load(self, name):
        if name not in self:
            self._load(name)

    def _load(self, name):
        self.resolve(lambda: self._run(self.defs[name]))

    def load_deep(self, name):
        """load() with everything its code mentions, for code that catches its own exceptions: there a name still
        missing would never come up."""
        todo = [name]
        while todo:
            name = todo.pop()
            if name in self or name not in self.defs:
                continue
            self.load(name)
            codes = [compile(ast.Module(body=[self.defs[name]], type_ignores=[]), self.server_py, "exec")]
            while codes:
                code = codes.pop()
                todo += code.co_names
                codes += [c for c in code.co_consts if hasattr(c, "co_names")]

    def resolve(self, thunk):
        for _ in range(400):
            try:
                return thunk()
            except NameError as exc:
                missing = getattr(exc, "name", None) or str(exc).split("'")[1]
                if missing in self.server or missing not in self.defs:
                    raise
                self._load(missing)         # also one the module has too: it was not the module's code that missed it
        raise RuntimeError("names did not resolve")

    def __contains__(self, name):
        return name in self.server or (self.part is not None and name in self.part.names)

    def __getitem__(self, name):
        names = self.part.names if self.part is not None else {}
        return names[name] if name in names else self.server[name]

    def __setitem__(self, name, value):
        if self.part is not None and name in self.part.names:
            self.part.names[name] = value
            if name not in self.server and name not in self.defs:
                return
        self.server[name] = value

    def get(self, name, default=None):
        return self[name] if name in self else default


def files_of(server_py, mid):
    """The .py files of a module's server part as a package, without running its __init__ (no Flask, no server):
    files_of(SERVER, "music")("music_library")."""
    import importlib
    folder = os.path.join(source(server_py, mid), "server")
    stage = os.path.dirname(os.path.abspath(server_py))
    if stage not in sys.path:
        sys.path.insert(0, stage)
    package = types.ModuleType("%s_files" % mid.replace("-", "_"))
    package.__path__ = [folder]
    sys.modules[package.__name__] = package

    def file(name):
        write_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            return importlib.import_module(package.__name__ + "." + name)
        finally:
            sys.dont_write_bytecode = write_bytecode
    return file


def submodule(server_py, mid, name):
    """One file of the server part on its own (modules/<mid>/server/<name>.py), for a harness that needs no Flask."""
    import importlib.util
    path = os.path.join(source(server_py, mid), "server", name + ".py")
    stage = os.path.dirname(os.path.abspath(server_py))
    if stage not in sys.path:
        sys.path.insert(0, stage)
    write_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec = importlib.util.spec_from_file_location("%s_%s" % (mid.replace("-", "_"), name), path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = write_bytecode
    return module


def files(server_py, mid, *names):
    """Files of the server part that import one another (`from . import limits`), for a harness that needs no Flask:
    the folder as a package whose __init__.py is not run. -> the modules, in the order of `names`."""
    import importlib
    folder = os.path.join(source(server_py, mid), "server")
    stage = os.path.dirname(os.path.abspath(server_py))
    if stage not in sys.path:
        sys.path.insert(0, stage)
    package = mid.replace("-", "_") + "_files"
    if package not in sys.modules:
        sys.modules[package] = types.ModuleType(package)
        sys.modules[package].__path__ = [folder]
    write_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        return [importlib.import_module(package + "." + name) for name in names]
    finally:
        sys.dont_write_bytecode = write_bytecode
