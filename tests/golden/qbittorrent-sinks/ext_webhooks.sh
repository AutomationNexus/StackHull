#!/bin/sh
# Managed by Stackhull: qBittorrent's "run on torrent finished" program. Rendered from the linked webhook
# sinks; edits are overwritten. Always exits 0, and never prints a key.
set -u
if [ "$#" -ne 6 ]; then
  echo "usage: ext_webhooks.sh <F> <L> <N> <T> <I> <Z>" >&2
  exit 0
fi
[ -r /scripts/webhooks.env ] && . /scripts/webhooks.env

curl --silent --show-error --fail --max-time 30 \
  --header "X-Api-Key: ${CS_SINK_CROSSSEED_KEY:-}" \
  --data-urlencode "infoHash=$5" \
  "http://crossseed:2468/api/webhook" >/dev/null || echo "cs-webhook: crossseed failed" >&2

if [ -n "$2" ]; then
  curl --silent --show-error --fail --max-time 30 \
    --header "X-Api-Key: ${CS_SINK_SINKBOX_KEY:-}" \
    --data-urlencode "source_path=$1" \
    --data-urlencode "category=$2" \
    "http://sinkbox:2470/api/webhook" >/dev/null || echo "cs-webhook: sinkbox failed" >&2
else
  echo "cs-webhook: sinkbox skipped (missing required field)" >&2
fi

exit 0
