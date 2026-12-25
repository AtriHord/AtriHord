#!/usr/bin/env bash
# Installs or updates AtriHord's GPU worker on this machine: the server's own, or another one with an NVIDIA card.
# Copy this folder there (scp -r vision gpu-host:) or clone the repository, then:
#
#   ./install.sh                    asks what it should do on a full screen, shows the plan, then installs
#   ./install.sh --plain            the same, asked line by line
#   ./install.sh --dry-run          only shows the plan
#   ./install.sh --help             all options
#
# Run it as yourself. It calls sudo for the few commands that need it, and shows them first. NVIDIA's driver has to be
# there; it is never installed or changed. Running it again updates, and keeps your settings and models.
set -euo pipefail
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is missing. On Ubuntu and Debian: sudo apt-get install python3" >&2
  exit 1
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))'; then
  echo "$(python3 --version) is too old for this script" >&2
  exit 1
fi
exec python3 -B "$(cd "$(dirname "$0")" && pwd)/installer.py" "$@"
