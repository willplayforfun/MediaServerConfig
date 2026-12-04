#!/bin/sh
# Every CWA_FEED_INTERVAL seconds, copies the books that are new since the last
# run from each source in sources.conf into CWA's ingest folder.
# Runs in the cwa-feeder container.
# Usage: feeder.sh          feed forever
#        feeder.sh check    list each source once, report what it found, exit
set -u

TAB=$(printf '\t')
INGEST=/feed/ingest
STAGING=/feed/staging
# Formats CWA imports. Intentionally ignore txt and html
EXTS='epub,kepub,mobi,azw,azw3,azw4,pdf,cbz,cbr,cb7,cbc,fb2,fbz,djvu,docx,odt,rtf,lit,lrf,pdb,prc,chm,htmlz,txtz'
export RCLONE_CONFIG=/dev/null   # remotes come from sources.conf
CWA_LOCAL_ROOT=${CWA_LOCAL_ROOT%/}

log() { echo "$(date '+%F %T') $*"; }

read_sources() {
    awk -v root="$CWA_LOCAL_ROOT" -f /feeder/sources.awk /feeder/sources.conf > /tmp/sources
}

# Args: one line of read_sources. Sets $remote, and $join to put between it
# and a listed path.
use_source() {
    case $2 in
        local)
            remote="/local${3#"$CWA_LOCAL_ROOT"}"; join=/ ;;
        opencloud)
            export RCLONE_CONFIG_SRC_TYPE=webdav RCLONE_CONFIG_SRC_URL="$3" \
                RCLONE_CONFIG_SRC_VENDOR=infinitescale RCLONE_CONFIG_SRC_USER="$4"
            # rclone only takes the password obscured.
            RCLONE_CONFIG_SRC_PASS=$(printf '%s' "$5" | rclone obscure -) || return 1
            export RCLONE_CONFIG_SRC_PASS
            remote=src:; join= ;;
    esac
}

# Writes "path<TAB>size" for every book in $remote, sorted, to $1.
list_books() {
    rclone lsf -R --files-only --format ps --separator "$TAB" \
        --ignore-case --include "*.{$EXTS}" "$remote" < /dev/null > "$1.raw" || return 1
    sort "$1.raw" > "$1"
}

check() {
    read_sources || exit 1
    [ -s /tmp/sources ] || echo "  No sources in sources.conf yet."
    status=0
    while IFS="$TAB" read -r name type loc user token; do
        if use_source "$name" "$type" "$loc" "$user" "$token" && list_books /tmp/list; then
            echo "  ${name}: OK, $(wc -l < /tmp/list) books"
        else
            echo "  ${name}: FAILED (the error is above)"
            status=1
        fi
    done < /tmp/sources
    exit "$status"
}

feed_once() {
    rm -f "$STAGING"/*   # left over if the container stopped mid-copy
    # One batch at a time, so the first import of a big source doesn't flood CWA.
    if [ -n "$(ls -A "$INGEST")" ]; then
        log "CWA hasn't finished the last batch yet."
        return
    fi
    if ! read_sources; then
        log "sources.conf has errors (above); nothing fed."
        return
    fi
    left=$CWA_FEED_BATCH
    while [ "$left" -gt 0 ] && IFS="$TAB" read -r name type loc user token; do
        seen=/state/$name.seen
        touch "$seen"
        if ! use_source "$name" "$type" "$loc" "$user" "$token" || ! list_books /tmp/list; then
            log "${name}: couldn't list it; trying again next run."
            continue
        fi
        # Keyed on path and size, so a replaced file is imported again.
        awk 'FILENAME == ARGV[1] { seen[$0]; next } !($0 in seen)' "$seen" /tmp/list > /tmp/new
        while [ "$left" -gt 0 ] && IFS="$TAB" read -r path size; do
            base=${path##*/}
            [ -e "$INGEST/$base" ] && continue   # same file name in this batch; next run
            # Copy beside the ingest folder, then move in: CWA never sees half a file.
            if rclone copyto "$remote$join$path" "$STAGING/$base" < /dev/null \
                && mv "$STAGING/$base" "$INGEST/$base"; then
                printf '%s\t%s\n' "$path" "$size" >> "$seen"
                left=$((left - 1))
                log "${name}: queued ${path}"
            else
                log "${name}: copying ${path} failed; trying again next run."
            fi
        done < /tmp/new
    done < /tmp/sources
}

[ "${1:-}" = check ] && check

log "Feeding every ${CWA_FEED_INTERVAL}s, at most ${CWA_FEED_BATCH} books at a time."
while :; do
    feed_once
    sleep "$CWA_FEED_INTERVAL"
done
