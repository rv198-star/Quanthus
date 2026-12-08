#!/bin/sh
# Compose-aware entrypoint: assemble the pinned collector invocation from env.
set -eu

MODE=${1:?usage: collect|tdx}
MARKET_DATE=${2:?usage: collect|tdx YYYY-MM-DD|scheduled}

case "$MODE" in
  collect) EXTRA="" ;;
  tdx) EXTRA="--tdx-only" ;;
  *) echo "FATAL: unknown mode $MODE" >&2; exit 2 ;;
esac

exec python -I -m quanthus.cn01_astock_daily \
  --market-date "$MARKET_DATE" \
  --roster "$ASTOCK_DAILY_ROSTER" \
  --roster-sha256 "$ASTOCK_DAILY_ROSTER_SHA256" \
  --image "$ASTOCK_DAILY_IMAGE" \
  --source-revision "$ASTOCK_DAILY_SOURCE_REVISION" \
  $EXTRA

