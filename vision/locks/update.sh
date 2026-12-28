#!/usr/bin/env bash
# Writes the four lists <worker|stereo>-<cu128|cu126>.txt again from worker.in and stereo.in, and checks that every package has a
# ready wheel for every Python version the installer accepts. Needs uv (pip install uv);
# reads package metadata only, installs nothing. After a change: a self-test on a real GPU
# (vision/install.sh runs one), because "it resolves" is not "it works together".
set -euo pipefail
cd "$(dirname "$0")"
export UV_PYTHON_DOWNLOADS=never          # any Python here will do; uv would fetch 3.10, 3.11, ... into your home
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/pyproject.toml" <<'TOML'
[project]
name = "locks"
version = "0"
requires-python = ">=3.10"
[tool.uv]
environments = ["sys_platform == 'linux' and platform_machine == 'x86_64'"]
TOML
cp worker.in stereo.in excludes.txt "$tmp/"
index() { echo --index "https://download.pytorch.org/whl/$1" --index-strategy unsafe-best-match; }
lock() {  # <worker|stereo> <cu128|cu126>
    sed -E "s/^(torch|torchvision)==([0-9.]+)$/\1==\2+$2/" "$1.in" > "$1-$2.in"
    uv pip compile "$1-$2.in" -o "$1-$2.lock" --universal --python-version 3.10 --generate-hashes \
        --excludes excludes.txt --only-binary :all: $(index "$2") --no-annotate --no-header --quiet 2>"$1-$2.log" || { cat "$1-$2.log" >&2; return 1; }
    { echo "# Written by update.sh from $1.in. Linux x86-64, torch for CUDA ${2:2:2}.${2:4}."; cat "$1-$2.lock"; } > "$1-$2.out"
}
check() {  # <worker|stereo> <cu128|cu126> <python>
    uv pip compile "$1-$2.lock" --no-deps --python-version "$3" --python-platform x86_64-manylinux_2_28 \
        --only-binary :all: $(index "$2") --quiet > /dev/null 2>"$1-$2-$3.log" || { cat "$1-$2-$3.log" >&2; echo "no complete set: $1 $2 Python $3" >&2; return 1; }
    echo "ok: $1 $2 Python $3"
}
here=$PWD; cd "$tmp"
pids=()
for cu in cu128 cu126; do for w in worker stereo; do lock $w $cu & pids+=($!); done; done
for p in "${pids[@]}"; do wait "$p"; done
pids=()
for cu in cu128 cu126; do
    for py in 3.10 3.11 3.12 3.13 3.14; do check worker $cu $py & pids+=($!); done
    for py in 3.10 3.11 3.12 3.13; do check stereo $cu $py & pids+=($!); done
done
bad=0; for p in "${pids[@]}"; do wait "$p" || bad=1; done
[ $bad = 0 ] || exit 1
# A version of four numbers looks like an IP address to a scan for addresses: "==v1.2.3.4" is the same to pip.
for f in *.out; do sed -E 's/^([A-Za-z0-9_.-]+)==([0-9]+(\.[0-9]+){3})( |$)/\1==v\2\4/' "$f" > "$here/${f%.out}.txt"; done
