# env-setup.sh module (see "Service modules" in env-lib.sh).
register_service cwa "Calibre-Web Automated (ebooks, OPDS for e-readers)" N

CWA_SOURCES="${REPO_DIR}/cwa/feeder/sources.conf"

cwa_defaults() {
    : "${CWA_LOCAL_ROOT:=${MEDIA_ROOT}}"
    : "${CWA_UID:=1000}"
    : "${CWA_GID:=100}"   # OMV's "users" group
    : "${CWA_FEED_INTERVAL:=300}"
    : "${CWA_FEED_BATCH:=25}"
}

# Holds app tokens, so it starts private. cwa-init hands it to CWA_UID.
cwa_init_sources() {
    [ -f "${CWA_SOURCES}" ] || install -m 600 "${CWA_SOURCES}.example" "${CWA_SOURCES}"
}

# Prints the checked sources, one tab-separated line each (feeder/sources.awk).
cwa_parse_sources() {
    awk -f "${REPO_DIR}/cwa/feeder/sources.awk" "${CWA_SOURCES}"
}

# A local source's path on this server. Usage: cwa_local_dir PATH-INSIDE-ROOT
cwa_local_dir() {
    echo "${CWA_LOCAL_ROOT%/}/$1"
}

# Turns what was typed into a path inside CWA_LOCAL_ROOT; a full path to a
# folder inside it works too.
cwa_rel_path() {
    local p="$1" root="${CWA_LOCAL_ROOT%/}"
    [[ $p == "$root"/* ]] && p="${p#"$root"/}"
    p="${p#/}"
    echo "${p%/}"
}

# Usage: cwa_show_sources "$(cwa_parse_sources)"
cwa_show_sources() {
    local name type loc
    if [ -z "$1" ]; then
        echo "    (none yet)"
        return
    fi
    while IFS=$'\t' read -r name type loc _; do
        if [ "$type" = local ]; then
            echo "    ${name}: local $(cwa_local_dir "$loc")"
            if [ ! -d "$(cwa_local_dir "$loc")" ]; then
                echo "      Warning: this folder doesn't exist."
            fi
        else
            echo "    ${name}: ${type} ${loc}"
        fi
    done <<< "$1"
}

# Asks for a new source name. Usage: cwa_ask_name VARNAME "$(cwa_parse_sources)"
cwa_ask_name() {
    local _n
    while true; do
        read -r -p "    Short name for it (a-z, 0-9 and -): " _n
        if [[ ! $_n =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
            echo "    Use only a-z, 0-9 and -, starting with a letter or digit."
        elif grep -q "^${_n}"$'\t' <<< "$2"; then
            echo "    There's already a source called ${_n}."
        else
            printf -v "$1" '%s' "$_n"
            return
        fi
    done
}

# Edits write the file in place: the feeder's mount would keep showing the old
# file if it were replaced.
cwa_add_source() {
    local name="$1"
    shift
    { printf '\n[%s]\n' "$name"; printf '%s\n' "$@"; } >> "${CWA_SOURCES}"
}

cwa_remove_source() {
    local kept
    kept="$(awk -v n="$1" '
        /^[ \t]*\[/ { s = $0; sub(/^[ \t]*\[/, "", s); sub(/\][ \t]*$/, "", s); skip = (s == n) }
        !skip' "${CWA_SOURCES}")"
    printf '%s\n' "$kept" > "${CWA_SOURCES}"
}

cwa_prompt() {
    local parsed="" choice="" name="" path="" url="" user="" token=""
    cwa_init_sources
    echo
    echo "Calibre-Web Automated is enabled. It can source books from multiple locations."
    ask_required CWA_LOCAL_ROOT "  Folder that holds every local source"
    CWA_LOCAL_ROOT="${CWA_LOCAL_ROOT%/}"
    : "${CWA_LOCAL_ROOT:=/}"

    while true; do
        echo
        echo "  Book sources:"
        if ! parsed="$(cwa_parse_sources)"; then
            echo "  Fix the errors above in ${CWA_SOURCES}, then re-run this script."
            return
        fi
        cwa_show_sources "$parsed"
        echo "    1) Done  2) Add a local folder  3) Add an OpenCloud folder  4) Remove one"
        pick choice 4 1 "  Choice"
        case "$choice" in
            1)
                break
                ;;
            2)
                cwa_ask_name name "$parsed"
                read -r -p "    Folder inside ${CWA_LOCAL_ROOT} (e.g. share/Books): " path
                path="$(cwa_rel_path "$path")"
                while [ -z "$path" ] || [[ "/${path}/" == */../* ]] || [ ! -d "$(cwa_local_dir "$path")" ]; do
                    read -r -p "    That isn't a folder inside ${CWA_LOCAL_ROOT}. Path: " path
                    path="$(cwa_rel_path "$path")"
                done
                cwa_add_source "$name" "type = local" "path = ${path}"
                ;;
            3)
                echo "    Use an OpenCloud user with only Viewer access to the folder, and an app"
                echo "    token for that user (docs/CalibreSetupGuide.md)."
                cwa_ask_name name "$parsed"
                read -r -p "    The folder's WebDAV URL: " url
                while [[ $url != https://* ]]; do
                    read -r -p "    It must start with https://. URL: " url
                done
                user=""; token=""
                ask_required user "    OpenCloud user name"
                ask_required token "    App token"
                cwa_add_source "$name" "type = opencloud" "url = ${url}" "user = ${user}" "token = ${token}"
                ;;
            4)
                read -r -p "    Name of the source to remove: " name
                if [[ $name =~ ^[a-z0-9-]+$ ]] && grep -q "^${name}"$'\t' <<< "$parsed"; then
                    cwa_remove_source "$name"
                else
                    echo "    There's no source called ${name}."
                fi
                ;;
        esac
    done
}

cwa_validate() {
    local parsed name type loc v
    cwa_init_sources
    CWA_LOCAL_ROOT="${CWA_LOCAL_ROOT%/}"
    : "${CWA_LOCAL_ROOT:=/}"
    for v in CWA_UID CWA_GID CWA_FEED_INTERVAL CWA_FEED_BATCH; do
        [[ ${!v} =~ ^[0-9]+$ ]] || fail "$v must be a number. Got: '${!v}'."
    done
    parsed="$(cwa_parse_sources)" || fail "Fix the errors above in ${CWA_SOURCES}."
    if [ -z "$parsed" ]; then
        echo "Warning: ${CWA_SOURCES} has no book sources yet." >&2
    fi
    while IFS=$'\t' read -r name type loc _; do
        if [ "$type" = local ] && [ ! -d "$(cwa_local_dir "$loc")" ]; then
            echo "Warning: book source ${name}: $(cwa_local_dir "$loc") doesn't exist." >&2
        fi
    done <<< "$parsed"
}

cwa_env() {
    cat <<EOF
# Calibre-Web Automated. Its book sources are in cwa/feeder/sources.conf.
# Every local source must be inside this folder (mounted read-only).
CWA_LOCAL_ROOT=${CWA_LOCAL_ROOT}
# User and group CWA and its feeder run as. They need to be able to read the
# local sources.
CWA_UID=${CWA_UID}
CWA_GID=${CWA_GID}
# Seconds between feeder runs, and the most books it hands CWA at once.
CWA_FEED_INTERVAL=${CWA_FEED_INTERVAL}
CWA_FEED_BATCH=${CWA_FEED_BATCH}
EOF
}

cwa_summary() {
    echo "Calibre:          https://${DOMAIN}/calibre  (OPDS: /calibre/opds)"
}

# Lists each source once, as the feeder's user, so a wrong path, permission,
# URL or token shows up now instead of in the feeder's log.
cwa_post_setup() {
    local cmd="docker compose run --rm cwa-feeder check"
    echo
    if ! command -v docker >/dev/null 2>&1; then
        echo "  Warning: docker not found on PATH. Check the book sources later with:" >&2
        echo "    ${cmd}" >&2
    elif echo "Checking the Calibre book sources..." \
        && ( cd "${REPO_DIR}" && docker compose run --rm cwa-feeder check ); then
        echo "  Book sources are readable."
    else
        echo "  Warning: a book source can't be read (see above). Fix it, then run:" >&2
        echo "    ${cmd}" >&2
    fi
}
