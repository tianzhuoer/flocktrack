#!/bin/zsh
root=${0:A:h}
exec "$root/.venv/bin/python" "$root/launcher.py" "$@"
