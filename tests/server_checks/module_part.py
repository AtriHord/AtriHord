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
import atexit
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


def load(server_py, mid, exports, base_dir, app=None, config=None, schema=None, defaults=None, readers=None,
         checks=None, restart=None, log=None):
    """The loaded module; exits with a FAIL line when it does not load. schema, defaults, config, readers and checks
    are the server's own SETTINGS_SCHEMA, DEFAULT_CONFIG, CONFIG, SETTINGS_READERS and SETTINGS_CHECKS when the
    harness has them (filled in place, as in server.py), else empty ones."""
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
