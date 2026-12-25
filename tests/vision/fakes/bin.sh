#!/bin/bash
# Every program install_check.py must not really run: the name it is called by decides. All calls are logged.
name=$(basename "$0")
[ "$name" = python3 ] || printf '%s' "$name" >> "$FAKE/calls"
[ "$name" = python3 ] || { printf ' %q' "$@" >> "$FAKE/calls"; echo >> "$FAKE/calls"; }
unitdir=$FAKE/etc/systemd/system
case $name in
  sudo)
    [ -e "$FAKE/no-sudo" ] && { echo "sudo: a password is required" >&2; exit 1; }
    while [ $# -gt 0 ]; do case $1 in -u) shift 2 ;; -H) shift ;; --) shift; break ;; *) break ;; esac; done
    exec "$@" ;;
  nvidia-smi) [ -s "$FAKE/gpus" ] || { echo "NVIDIA-SMI has failed"; exit 9; }; cat "$FAKE/gpus" ;;
  apt-get) if [ "$1" = install ]; then touch "$FAKE/venv"; fi ;;
  loginctl) ;;
  dpkg-query) cat "$FAKE/dpkg" 2>/dev/null ;;
  ldconfig) cat "$FAKE/libs" 2>/dev/null ;;
  ip) echo '2: eth0    inet 192.168.7.20/24 brd 192.168.7.255 scope global eth0'; echo '3: docker0    inet 172.17.0.1/16 scope global docker0' ;;
  useradd) touch "$FAKE/user" ;;
  id) [ -e "$FAKE/user" ] && echo 997 || exit 1 ;;
  install)
    args=(); while [ $# -gt 0 ]; do case $1 in -o) shift 2 ;; /etc/systemd/system/*) mkdir -p "$unitdir"; args+=("$FAKE$1"); shift ;; *) args+=("$1"); shift ;; esac; done
    exec /usr/bin/install "${args[@]}" ;;
  git)
    while [ "$1" = -C ] || [ "$1" = -c ]; do [ "$1" = -C ] && dir=$2; shift 2; done
    case $1 in
      init) mkdir -p "${@: -1}/.git" ;;
      fetch) echo "${@: -1}" > "$dir/.git/want" ;;
      rev-parse) cat "$dir/.git/want" ;;
    esac ;;
  systemctl)
    scope=system; [ "$1" = --user ] && { scope=user; shift; }
    case $1 in
      show) u=$2; f=$unitdir/$u; [ $scope = user ] && f=$FAKE/user-units/$u
            if [ -f "$f" ]; then echo LoadState=loaded; echo "ExecStart={ argv[]=$(sed -n 's/^ExecStart=//p' "$f") }"
              echo "Environment=$(sed -n 's/^Environment=//p' "$f" | paste -sd' ')"; echo "User=$(sed -n 's/^User=//p' "$f")"
            else echo LoadState=not-found; fi ;;
      restart) f=$unitdir/$2; [ $scope = user ] && f=$FAKE/user-units/$2
            [ -f "$FAKE/pid" ] && kill "$(cat "$FAKE/pid")" 2>/dev/null
            env $(sed -n 's/^Environment=//p' "$f") "$REAL_PYTHON" "$FAKES/fake_worker.py" >/dev/null 2>&1 &
            echo $! > "$FAKE/pid" ;;
    esac ;;
  python3)     # the system Python, with a venv module that makes stubs
    if [ "$1 $2" = "-m venv" ]; then
      echo "venv $3" >> "$FAKE/calls"; mkdir -p "$3/bin"
      ln -s "$FAKES/venv_python.sh" "$3/bin/python"
    elif [[ "$2" == *ensurepip* ]]; then echo "3 12 $([ -e "$FAKE/venv" ] && echo 1 || echo 0)"
    else exec "$REAL_PYTHON" "$@"; fi ;;
esac
