#!/bin/sh
set -eu
umask 077
job_root=${QUANTHUS_759_DAILY_ROOT:-"$HOME/quanthus-ops/p11-759-daily-eval"}
export PYTHONPATH="$job_root/code/src"
export PYTHONDONTWRITEBYTECODE=1

if [ "${QUANTHUS_759_LIMITED:-0}" != 1 ] && [ "$1" != check ]; then
    exec 9>"$job_root/.launcher.lock"
    /usr/bin/flock -n 9 || exit 0
    unit="quanthus-p11-759-${1}.service"
    exec /usr/bin/sudo -n /usr/bin/systemd-run \
        --wait --collect --unit="$unit" --uid=agentdock --gid=agentdock \
        --property=MemoryMax=3G --property=MemoryAccounting=yes \
        --setenv=QUANTHUS_759_LIMITED=1 \
        --setenv=QUANTHUS_759_DAILY_ROOT="$job_root" \
        --setenv=HOME="$HOME" \
        /bin/sh "$0" "$1"
fi

if [ "$1" != check ] && [ -f "$job_root/REGISTRATION.json" ] && [ -f "$job_root/P10-INTERFACE.json" ]; then
    set -a
    . "$HOME/.quanthus/decision-api.env" >/dev/null 2>&1
    set +a
fi
if [ "$1" = seal ]; then
    seal_output=$(/usr/bin/python3 -B "$job_root/code/config/sentiment/daily-eval/launch.py" seal --root "$job_root")
    printf '%s\n' "$seal_output"
    case "$seal_output" in
        OUTSIDE_REGISTERED_SESSIONS)
            echo "SEAL_PREFLIGHT_NO_REGISTERED_SESSION $(TZ=Asia/Shanghai /bin/date +%F)" >&2
            exit 1
            ;;
        FIRST_FORMAL_SESSION_NOT_STARTED|PROCESSING_WINDOW_OPEN|SEAL_MARKET_CLOSED|WAIT_*)
            exit 0
            ;;
    esac
    result_date=$(TZ=Asia/Shanghai /bin/date +%F)
    if [ ! -r /srv/agentdock/.config/quanthus-p10/operational-mail.env ]; then
        echo "RESEND_ENV_UNREADABLE" >&2
        exit 1
    fi
    set -a
    . /srv/agentdock/.config/quanthus-p10/operational-mail.env >/dev/null 2>&1
    set +a
    /usr/bin/python3 -B "$job_root/code/config/sentiment/daily-eval/resend_notifier.py" \
        --sealed "$job_root/sealed" --result-date "$result_date" --out "$job_root/operator-mail" \
        --control "$job_root/control/$result_date.json" \
        --watchlist "$job_root/code/config/sentiment/watchlist.v1.json"
    exit 0
fi
exec /usr/bin/python3 -B "$job_root/code/config/sentiment/daily-eval/launch.py" "$1" --root "$job_root"
