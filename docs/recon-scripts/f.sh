#!/bin/sh
# usage: f.sh URL OUTFILE [extra curl args]
D="${RECON_DIR:-./rbi-recon}"  # where fetched pages are written
u="$1"; o="$2"; shift 2
sleep 1
r=$(curl -sS -L --max-time 60 -A "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36" -H "Accept: text/html,application/xhtml+xml,*/*;q=0.8" -H "Accept-Language: en-US,en;q=0.9" -D "$D/raw/$o.hdr" -o "$D/raw/$o" -w "%{http_code} %{size_download} %{content_type} %{url_effective}" "$@" "$u" 2>&1)
echo "$u -> $r" | tee -a $D/requests.log
