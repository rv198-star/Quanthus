#!/bin/sh
set -eu
umask 077
job_root=${QUANTHUS_759_DAILY_ROOT:-"$HOME/quanthus-ops/p11-759-daily-eval"}
export PYTHONPATH="$job_root/code/src"
export PYTHONDONTWRITEBYTECODE=1
if [ "$1" != check ] && [ "$1" != seal ] && [ -f "$job_root/REGISTRATION.json" ] && [ -f "$job_root/P10-INTERFACE.json" ]; then
    set -a
    . "$HOME/.quanthus/decision-api.env" >/dev/null 2>&1
    set +a
fi
exec /usr/bin/python3 -B "$job_root/code/config/sentiment/daily-eval/launch.py" "$1" --root "$job_root"
