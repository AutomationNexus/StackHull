#!/bin/sh
# Managed by Stackhull: qBittorrent's "run on torrent finished" program. Rendered from the linked webhook
# sinks; edits are overwritten. Always exits 0, and never prints a key.
set -u
if [ "$#" -ne 6 ]; then
  echo "usage: ext_webhooks.sh <F> <L> <N> <T> <I> <Z>" >&2
  exit 0
fi
[ -r /scripts/webhooks.env ] && . /scripts/webhooks.env
# a failed delivery leaves "<epoch> <exit code>" in <sink>.failed (read by the doctor); a success removes it
DELIVERY_DIR=/config/webhook-delivery
delivered() {
  if [ "$2" -eq 0 ]; then
    rm -f "$DELIVERY_DIR/$1.failed" 2>/dev/null
  else
    echo "hull-webhook: $1 failed" >&2
    { mkdir -p "$DELIVERY_DIR" && printf '%s %s\n' "$(date +%s)" "$2" > "$DELIVERY_DIR/$1.failed"; } 2>/dev/null
  fi
  return 0
}

curl --silent --show-error --fail --max-time 30 \
  --header "X-Api-Key: ${HULL_SINK_CROSSSEED_KEY:-}" \
  --data-urlencode "infoHash=$5" \
  "http://crossseed:2468/api/webhook" >/dev/null
delivered "crossseed" "$?"

if [ -n "$2" ]; then
  curl --silent --show-error --fail --max-time 30 \
    --header "X-Api-Key: ${HULL_SINK_SINKBOX_KEY:-}" \
    --data-urlencode "source_path=$1" \
    --data-urlencode "category=$2" \
    "http://sinkbox:2470/api/webhook" >/dev/null
  delivered "sinkbox" "$?"
else
  echo "hull-webhook: sinkbox skipped (missing required field)" >&2
fi

exit 0
