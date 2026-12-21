#!/bin/bash
# Called only by the qualified operator wire under env -i; stdin is cookie LF binary metainfo.
set -euo pipefail

[[ $# == 1 && $1 =~ ^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$ ]] || exit 64
IFS= read -r -n 541 -t 3 cookie || exit 64
# Alpine's regex repetition bound is smaller than the protocol's 512-byte limit.
[[ $cookie =~ ^(SID|QBT_SID_[0-9]{1,5})=([a-zA-Z0-9_~.+/=-]+)$ ]] || exit 64
(( ${#BASH_REMATCH[2]} <= 512 )) || exit 64

# Preserve the binary pipe, then move the configuration pipe to descriptor 3 in curl.
[[ -d /proc/self/fd && -L /dev/fd && /dev/fd -ef /proc/self/fd ]] || exit 64
exec 4<&0

builtin printf 'cookie = "%s"\n' "$cookie" |
  /usr/bin/curl --disable --silent --show-error --fail --http1.1 \
  --noproxy '*' --proxy '' --proto '=http' --max-redirs 0 \
  --connect-timeout 3 --max-time 8 --dump-header - \
  --config /proc/self/fd/3 \
  --header 'Referer: http://127.0.0.1:8080/' \
  --header 'Expect:' \
  --url 'http://127.0.0.1:8080/api/v2/torrents/add' \
  --form 'torrents=@-;filename=source.torrent;type=application/x-bittorrent' \
  --form-string "savepath=/data/$1" \
  --form-string "tags=pctv-attempt-$1" \
  --form-string 'stopped=true' --form-string 'seedMode=false' \
  --form-string 'forced=false' --form-string 'autoTMM=false' \
  --form-string 'useDownloadPath=false' --form-string 'contentLayout=NoSubfolder' \
  --form-string 'sequentialDownload=true' --form-string 'firstLastPiecePrio=false' \
  --form-string 'dlLimit=1' --form-string 'upLimit=16384' 3<&0 0<&4 4<&-
