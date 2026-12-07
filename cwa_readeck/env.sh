# env-setup.sh module (see "Service modules" in env-lib.sh).
register_service cwa_readeck "Readeck PDFs for Calibre-Web Automated (needs Calibre-Web Automated)" N

cwa_readeck_defaults() {
    : "${CWA_READECK_URL:=}"
    : "${CWA_READECK_TOKEN:=}"
    : "${CWA_READECK_LABEL:=koreader}"
    : "${CWA_READECK_INTERVAL:=600}"
}

cwa_readeck_prompt() {
    echo
    echo "Readeck PDFs: saves PDFs bookmarked in Readeck into Calibre-Web Automated."
    profile_enabled cwa || echo "  Warning: Calibre-Web Automated is off, so nothing will import the PDFs." >&2
    ask_required CWA_READECK_URL "  Readeck's address, as this server reaches it (https://...)"
    while [[ $CWA_READECK_URL != https://* ]]; do
        read -r -p "  It must start with https://, because the token goes over it. Address: " CWA_READECK_URL
    done
    echo "  Create the API token in Readeck's profile, with read and write access to bookmarks."
    ask_required CWA_READECK_TOKEN "  Readeck API token"
    echo "  Only bookmarks with this label are fetched. Set it as KOReader's Readeck plugin"
    echo "  \"Tags to add to new articles\" too."
    ask_required CWA_READECK_LABEL "  Label"
}

# Warns only: with the address, token or label missing, cwa_readeck does nothing.
cwa_readeck_validate() {
    if [ -z "${CWA_READECK_URL}" ] || [ -z "${CWA_READECK_TOKEN}" ] || [ -z "${CWA_READECK_LABEL}" ]; then
        echo "Warning: cwa_readeck does nothing until CWA_READECK_URL, CWA_READECK_TOKEN and CWA_READECK_LABEL are set." >&2
    elif [[ $CWA_READECK_URL != https://* ]]; then
        echo "Warning: cwa_readeck does nothing unless CWA_READECK_URL starts with https://." >&2
    fi
    profile_enabled cwa || echo "Warning: Calibre-Web Automated is off, so nothing will import the PDFs." >&2
}

cwa_readeck_env() {
    cat <<EOF
# Readeck PDFs for Calibre-Web Automated (cwa_readeck/fetch.py). The API token
# needs read and write access to bookmarks. Without the address, token and
# label the service does nothing.
CWA_READECK_URL=${CWA_READECK_URL}
CWA_READECK_TOKEN=${CWA_READECK_TOKEN}
# Only bookmarks with this label are fetched.
CWA_READECK_LABEL=${CWA_READECK_LABEL}
# Seconds between checks of Readeck (minimum 60).
CWA_READECK_INTERVAL=${CWA_READECK_INTERVAL}
EOF
}

# Asks Readeck what it would fetch, so a wrong address, token or label shows up
# now instead of in the container's log.
cwa_readeck_post_setup() {
    local cmd="docker compose run --rm cwa_readeck python3 /fetch.py --probe"
    echo
    if ! command -v docker >/dev/null 2>&1; then
        echo "  Warning: docker not found on PATH. Check Readeck later with:" >&2
        echo "    ${cmd}" >&2
    elif echo "Checking Readeck..." && ( cd "${REPO_DIR}" && ${cmd} ); then
        :
    else
        echo "  Warning: couldn't check Readeck (see above). Fix it, then run:" >&2
        echo "    ${cmd}" >&2
    fi
}
