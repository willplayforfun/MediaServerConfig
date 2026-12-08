#!/bin/sh
# Converts PDFs with the newer Calibre, which handles columns better, and everything else with CWA's own.
case "$1" in
    *.[pP][dD][fF])
        export CALIBRE_CONFIG_DIR="/tmp/calibre-pdf-$(id -u)"   # so it never rewrites CWA's config
        exec /app/calibre-pdf/ebook-convert "$@"
        ;;
esac
exec /app/calibre/ebook-convert.bundled "$@"
