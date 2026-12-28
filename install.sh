#!/usr/bin/env bash
# AtriHord installer: the README's quick-start steps, then the optional modules (MODULE_SYSTEM_PLAN.md).
# Safe to run again: it only adds what is missing and (re)installs the modules you pick.
#
#   ./install.sh                         at a terminal: a full screen that shows the plan and lets you tick the modules
#   ./install.sh --plain                 the same, asked line by line
#   ./install.sh --modules visualizer    unattended: exactly these (comma-separated), or "all" / "none" / "default"
#   ./install.sh --channel release       a new install gets the last release; "latest" is what main has now. At a
#                                        terminal it asks; else it is what is in this folder. Updates follow the choice.
#                                        --unsigned: also when the list of its files is not properly signed
#   ./install.sh --no-apt                skip the apt packages (system_packages.txt; what modules need is only named)
#   ./install.sh --worker / --no-worker  install the GPU worker on this machine too, or not, without asking.
#                                        Without a terminal and without one of these: not.
#   ./install.sh --bulk-dir D            where the downloads and big rebuildable files go (not moved if already there)
#   ./install.sh --fast-dir D            where thumbnails and the AI index go; best on an SSD
#                                        One folder each: --library-dir --cache-dir --preview-dir --ai-dir
#                                        --music-originals-dir --3d-cache-dir. "default" = back inside the app folder.
#
# Modules can be added or removed later in Settings -> Server -> Modules, or with module_manager.py.
set -euo pipefail
cd "$(dirname "$0")"

# What to start again with once this folder has the chosen version, whose installer may not know these two options.
ARGS=(); value=0
for a in "$@"; do
  if [ "$value" = 1 ]; then value=0; continue; fi
  case "$a" in --channel) value=1 ;; --channel=*|--unsigned) ;; *) ARGS+=("$a") ;; esac
done

MODULES="ask"
CHANNEL=""
UNSIGNED=()
APT=1
PLAIN=0
WORKER=ask
STORAGE=()
say() { printf '\n== %s\n' "$*"; }
die() { printf '\ninstall.sh: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --modules) MODULES="${2:?--modules needs a list, all, none or default}"; shift 2 ;;
    --modules=*) MODULES="${1#*=}"; shift ;;
    --channel) CHANNEL="${2:?--channel needs release or latest}"; shift 2 ;;
    --channel=*) CHANNEL="${1#*=}"; shift ;;
    --unsigned) UNSIGNED=(--unsigned); shift ;;
    --no-apt) APT=0; shift ;;
    --plain) PLAIN=1; shift ;;
    --worker) WORKER=1; shift ;;
    --bulk-dir|--fast-dir|--library-dir|--cache-dir|--preview-dir|--ai-dir|--music-originals-dir|--3d-cache-dir)
      [ -n "${2:-}" ] || die "$1 needs a folder"
      STORAGE+=("$1" "$2"); shift 2 ;;
    --no-worker) WORKER=0; shift ;;
    -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
case "$CHANNEL" in ''|release|latest) ;; *) die "--channel is release or latest" ;; esac
# Folders given as options are checked before anything is installed (a module's own folder again, once it is picked).
if [ ${#STORAGE[@]} -gt 0 ] && command -v python3 >/dev/null 2>&1; then
  found=$(python3 -B install_storage.py check "${STORAGE[@]}") || { printf '%s\n' "$found" >&2; die "the folders were refused; nothing was changed"; }
fi
# Which version (install_version.py): 97 means that this folder has another one now, and that one's installer goes on.
version() {
  local rc=0
  "$@" || rc=$?
  if [ "$rc" = 97 ]; then ATRIHORD_VERSION_CHOSEN=1 exec bash "$PWD/install.sh" ${ARGS[@]+"${ARGS[@]}"}; fi
  return "$rc"
}
if [ -n "$CHANNEL" ]; then
  command -v python3 >/dev/null 2>&1 || die "--channel needs python3"
  version python3 -B install_version.py take "$CHANNEL" ${UNSIGNED[@]+"${UNSIGNED[@]}"} || die "nothing was installed"
  export ATRIHORD_VERSION_CHOSEN=1
fi
# The full screen (install_wizard.py): it asks, then runs this script again with --plain --modules. 98 means it could
# not draw here (a small window, a dumb terminal), and the questions below are asked instead.
if [ "$PLAIN" = 0 ] && [ "$MODULES" = ask ] && [ -t 0 ] && [ -t 1 ] && command -v python3 >/dev/null 2>&1; then
  rc=0
  version python3 -B install_wizard.py $([ "$APT" = 0 ] && echo --no-apt) $([ "$WORKER" = 1 ] && echo --worker) $([ "$WORKER" = 0 ] && echo --no-worker) ${STORAGE[@]+"${STORAGE[@]}"} || rc=$?
  [ "$rc" = 98 ] || exit "$rc"
fi
if [ -z "${ATRIHORD_VERSION_CHOSEN:-}" ] && [ "$MODULES" = ask ] && [ -t 0 ] && command -v python3 >/dev/null 2>&1; then
  version python3 -B install_version.py ask || die "nothing was installed"
fi

if [ "$APT" = 1 ] && command -v apt-get >/dev/null 2>&1; then
  missing=()
  while read -r pkg how name _; do               # system_packages.txt says what its lines mean
    case "$pkg" in ''|'#'*) continue ;; esac
    if [ "$how" = command ]; then
      command -v "$name" >/dev/null 2>&1 || missing+=("$pkg")
    else
      dpkg -s "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
    fi
  done < system_packages.txt
  if [ ${#missing[@]} -gt 0 ]; then
    say "Installing system packages: ${missing[*]}"
    sudo apt-get install -y "${missing[@]}"
  fi
fi

say "Python environment (venv/)"
[ -x venv/bin/python ] || python3 -m venv venv
venv/bin/pip install --quiet -r requirements.txt
PY=venv/bin/python

# ---- optional modules ---------------------------------------------------------------------------------------------
# one line per module in modules/: id <TAB> default (1/0) <TAB> name <TAB> description
mapfile -t ROWS < <("$PY" - <<'EOF'
import module_manager as mm
for mid, m in mm.local_sources().items():
    if "error" in m:
        continue
    print("\t".join([mid, "1" if m.get("install_default") else "0", m["name"], m["description"].replace("\t", " ")]))
EOF
)

# --modules without --plain is unattended: the worker is not asked about then.
ASK_WORKER=0
if [ "$WORKER" = ask ] && [ -t 0 ] && { [ "$PLAIN" = 1 ] || [ "$MODULES" = ask ]; }; then ASK_WORKER=1; fi

PICK=()
if [ ${#ROWS[@]} -eq 0 ]; then
  say "No optional modules in this checkout"
elif [ "$MODULES" = "ask" ] && [ ! -t 0 ]; then
  MODULES="default"                       # no terminal to ask on: the pre-ticked ones
fi

if [ ${#ROWS[@]} -gt 0 ]; then
  case "$MODULES" in
    all)     for r in "${ROWS[@]}"; do PICK+=("${r%%$'\t'*}"); done ;;
    none)    ;;
    default) for r in "${ROWS[@]}"; do IFS=$'\t' read -r id def _ _ <<<"$r"; [ "$def" = 1 ] && PICK+=("$id"); done ;;
    ask)
      if command -v whiptail >/dev/null 2>&1; then
        items=()
        for r in "${ROWS[@]}"; do IFS=$'\t' read -r id def name desc <<<"$r"; items+=("$id" "$name - $desc" "$([ "$def" = 1 ] && echo ON || echo OFF)"); done
        if out=$(whiptail --title "AtriHord" --separate-output --checklist \
              "Optional modules (space toggles, enter confirms).\nYou can change this later in Settings -> Modules." \
              20 100 10 "${items[@]}" 3>&1 1>&2 2>&3); then
          mapfile -t PICK <<<"$out"
        fi
      else
        say "Optional modules (you can change this later in Settings -> Modules)"
        for r in "${ROWS[@]}"; do
          IFS=$'\t' read -r id def name desc <<<"$r"
          hint=$([ "$def" = 1 ] && echo "Y/n" || echo "y/N")
          read -r -p "  $name - $desc [$hint] " ans </dev/tty || ans=""
          ans=${ans:-$([ "$def" = 1 ] && echo y || echo n)}
          case "$ans" in [yY]*) PICK+=("$id") ;; esac
        done
      fi ;;
    *)       IFS=',' read -r -a PICK <<<"$MODULES" ;;
  esac
  CLEAN=()
  for id in "${PICK[@]}"; do [ -n "$id" ] && CLEAN+=("$id"); done   # whiptail can leave an empty line
  PICK=("${CLEAN[@]+"${CLEAN[@]}"}")
fi

# The GPU worker here as well? Whether it can be is for its own installer to say (install_wizard.py asks it).
if [ "$ASK_WORKER" = 1 ]; then
  say "The GPU worker (tags, captions, faces, upscaling, Smooth motion, 2D to 3D)"
  if found=$(python3 -B install_wizard.py --check-worker); then hint="Y/n"; def=y; else hint="y/N"; def=n; fi
  printf '  %s\n' "$found"
  read -r -p "  Install it on this machine too? [$hint] " ans </dev/tty || ans=""
  case "${ans:-$def}" in [yY]*) WORKER=1 ;; *) WORKER=0 ;; esac
fi

# Where the data goes: asked where a person is there to answer; checked before anything is installed.
if [ ${#STORAGE[@]} -eq 0 ] && [ -t 0 ] && { [ "$PLAIN" = 1 ] && [ "$MODULES" = ask ]; }; then
  answers=$(python3 -B install_storage.py ask --modules "$(IFS=,; echo "${PICK[*]-}")") || die "the folders could not be asked for"
  if [ -n "$answers" ]; then mapfile -t STORAGE <<<"$answers"; fi
fi
if [ ${#STORAGE[@]} -gt 0 ]; then
  say "Folders"
  python3 -B install_storage.py check --modules "$(IFS=,; echo "${PICK[*]-}")" "${STORAGE[@]}" || die "the folders were refused; nothing was changed"
fi

if [ ${#ROWS[@]} -gt 0 ]; then
  if [ ${#PICK[@]} -gt 0 ]; then
    say "Installing modules: ${PICK[*]}"
    "$PY" module_manager.py install "${PICK[@]}"
    # What they need from root (module_setup.py): asks at a terminal; without one, or with --no-apt, it only says what
    # to type. Something left to do is no reason to stop here: such a module waits.
    SETUP=(setup)
    if [ "$APT" = 0 ] || [ ! -t 0 ] || [ ! -t 1 ]; then SETUP+=(--print); fi
    "$PY" module_manager.py "${SETUP[@]}" || true
  else
    say "No optional modules installed"
  fi
fi

if [ ${#STORAGE[@]} -gt 0 ]; then
  say "Writing down the folders"
  python3 -B install_storage.py apply --modules "$(IFS=,; echo "${PICK[*]-}")" "${STORAGE[@]}" || die "the folders were not set"
fi

say "Done"
cat <<'EOF'
Start a private trial (no login, localhost only):
    MEDIA_SINGLE_USER=me venv/bin/python server.py      ->  http://127.0.0.1:8000/
For a real service with sign-in, Pixiv and the GPU vision worker see README.md.
EOF

if [ "$WORKER" = 1 ]; then
  say "The GPU worker"
  rc=0
  python3 -B install_wizard.py --worker-plain $([ "$APT" = 0 ] && echo --no-apt) || rc=$?
  case "$rc" in
    0) say "AtriHord: installed. GPU worker: installed on this machine." ;;
    3) say "AtriHord: installed. GPU worker: installed, but a feature failed its test." ;;
    *) say "AtriHord: installed. GPU worker: not installed (exit code $rc). To try again: bash vision/install.sh"; exit "$rc" ;;
  esac
fi
