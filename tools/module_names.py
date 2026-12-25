#!/usr/bin/env python3
"""Which global names does a module's server file use that it neither defines nor imports nor asks the server for?

    python3 tools/module_names.py modules/party/server/__init__.py [more files]

A section that moves out of server.py into a module (SERVER_MODULES_PLAN.md) keeps its body, and the names of
server.py it was written against come in through NAMES (core.bind). This lists what is missing from NAMES, and what
NAMES asks for without using it, so a move does not end in a NameError at the first request. A stand-in that waits
for core.bind (`require_admin = module_host.late_decorator(globals(), "require_admin")`) defines nothing: its name must be
in NAMES too. Exit 1 when a name is missing. Reads the files only; nothing is imported.
"""
import ast
import builtins
import dis
import sys


def globals_used(code):
    names = set()
    for ins in dis.get_instructions(code):
        if ins.opname in ("LOAD_GLOBAL", "LOAD_NAME"):
            names.add(ins.argval)
    for const in code.co_consts:
        if hasattr(const, "co_code"):
            names |= globals_used(const)
    return names


def late_name(node):
    """The name N of a top-level `N = module_host.late_decorator(globals(), "N")`, else None."""
    call = node.value if isinstance(node, ast.Assign) else None
    if not isinstance(call, ast.Call) or len(call.args) != 2 or not isinstance(call.args[1], ast.Constant):
        return None
    if getattr(call.func, "attr", getattr(call.func, "id", None)) != "late_decorator":
        return None
    return call.args[1].value


def check(path):
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src, path)
    defined, asked, late = set(), set(), set()
    top = list(tree.body)
    for node in top:                                # with what stands in an if, try or with at the top level
        top += [n for part in ("body", "orelse", "finalbody") if isinstance(node, (ast.If, ast.Try, ast.With, ast.For))
                for n in getattr(node, part, ())] + [n for h in getattr(node, "handlers", ()) for n in h.body]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            defined |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            if late_name(node):
                late.add(late_name(node))
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                defined |= {n.id for n in ast.walk(t) if isinstance(n, ast.Name)}
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "NAMES" for t in node.targets):
                asked = set(ast.literal_eval(node.value))
    for node in ast.walk(tree):                     # names a function declares global and assigns
        if isinstance(node, ast.Global):
            defined |= set(node.names)
    used = globals_used(compile(tree, path, "exec")) | late
    missing = sorted(used - defined - asked - set(dir(builtins)) - {"__name__", "__file__", "__package__"})
    unused = sorted(asked - used)
    return missing, unused


def main():
    bad = False
    for path in sys.argv[1:]:
        missing, unused = check(path)
        print("%s: %s" % (path, "ok" if not missing and not unused else ""))
        if missing:
            bad = True
            print("  used but not defined, imported or in NAMES: " + ", ".join(missing))
        if unused:
            print("  in NAMES but not used: " + ", ".join(unused))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
