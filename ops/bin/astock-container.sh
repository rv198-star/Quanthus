#!/usr/bin/env bash
set -euo pipefail

case "$(hostname -s | tr '[:upper:]' '[:lower:]')" in
    cn01|quanthus-cn01) node=cn01 ;;
    cn02|quanthus-cn02) node=cn02 ;;
    oci-us) node=oci-us ;;
    *) echo 'ASTOCK_NODE_UNKNOWN' >&2; exit 2 ;;
esac
release=$(dirname "$(realpath -- "$0")")
source "/srv/quanthus/config/node/$node/astock/astock.env"
providers=()
network=()
while (( $# )); do
    case "$1" in
        --provider) providers+=(--provider "${2:?provider required}"); shift 2 ;;
        --offline) network=(--network none); shift ;;
        --) shift; break ;;
        *) break ;;
    esac
done
(( $# )) || { echo 'usage: astock-container.sh [--offline] [--provider ID] -- PYTHON_ARGS' >&2; exit 2; }
case "$ASTOCK_IMAGE" in
    gitea.72live.com:666/rv192/astock-daily@sha256:*) ;;
    *) echo 'ASTOCK_IMAGE_DIGEST_REQUIRED' >&2; exit 2 ;;
esac
args=(--rm "${network[@]}" --pull never --user "$(id -u):$(id -g)"
    --mount type=bind,source=/srv/quanthus/work/astock,target=/work)
if (( ${#providers[@]} )); then
    exec /usr/bin/python3 -I "$release/vendor_credentials.py" "${providers[@]}" --docker-env-stdin -- \
        /usr/bin/sudo -n /usr/bin/docker run "${args[@]}" --env-file /dev/stdin "$ASTOCK_IMAGE" "$@"
fi
exec /usr/bin/sudo -n /usr/bin/docker run "${args[@]}" "$ASTOCK_IMAGE" "$@"
