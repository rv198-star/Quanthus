#!/bin/sh
set -eu

DAY=${1:?market date required}
CONFIG=/srv/quanthus/config/node/cn01/astock-daily/astock-daily.env
set -a
. "$CONFIG"
set +a
exec "$ASTOCK_DAILY_PYTHON" -I \
  /srv/quanthus/code/current/astock-daily/cn01_astock_daily.py \
  --market-date "$DAY" \
  --roster "$ASTOCK_DAILY_ROSTER" \
  --roster-sha256 "$ASTOCK_DAILY_ROSTER_SHA256" \
  --image "$ASTOCK_DAILY_IMAGE" \
  --source-revision "$ASTOCK_DAILY_SOURCE_REVISION" \
  --tdx-only
