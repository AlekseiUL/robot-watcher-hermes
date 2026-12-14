#!/usr/bin/env bash
# One entry point for a private installation and its saved, local commands.
set -eu
umask 077
cd "$(dirname "$0")"
for py in python3.13 python3.12 python3; do
    if command -v "$py" >/dev/null && "$py" -I -B -c 'import sys; sys.exit(sys.version_info[:2] not in [(3, 12), (3, 13)])'; then
        exec "$py" -I -B scripts/setup_host.py "$@"
    fi
done
echo "Python 3.12 or 3.13 required. On macOS with Homebrew run: brew install python@3.13" >&2
echo "Установите Python 3.12 или 3.13 и повторите запуск." >&2
exit 1
