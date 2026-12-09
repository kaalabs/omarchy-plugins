#!/usr/bin/env bash
set -euo pipefail
SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if (( EUID == 0 )); then
  echo 'Run this installer as your normal desktop user, not with sudo.' >&2
  exit 1
fi
skip_deps=0
for arg in "$@"; do
  case "$arg" in --skip-deps|--uninstall|--help|-h) skip_deps=1;; esac
done
if (( ! skip_deps )); then
  packages=()
  command -v python3 >/dev/null || packages+=(python)
  command -v mpv >/dev/null || packages+=(mpv)
  command -v notify-send >/dev/null || packages+=(libnotify)
  if ((${#packages[@]})); then
    if ! command -v pacman >/dev/null; then
      echo 'Install Python 3.10+, mpv and libnotify, then run ./install.sh --skip-deps.' >&2
      exit 1
    fi
    echo "Installing missing Arch packages: ${packages[*]}"
    sudo pacman -S --needed "${packages[@]}"
  fi
fi
command -v python3 >/dev/null || { echo 'Python 3.10+ is required.' >&2; exit 1; }
exec python3 "$SOURCE_DIR/install.py" "$@"
