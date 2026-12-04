# Checks sources.conf and prints one tab-separated line per source:
#   name, local, path            or   name, opencloud, url, user, token
# A local path is relative to CWA_LOCAL_ROOT ("." for the root itself).
# Problems go to stderr, and the exit status is 1 if there were any.
# Used by feeder.sh and cwa/env.sh. Usage: awk -f sources.awk sources.conf

function trim(s) { sub(/^[ \t]+/, "", s); sub(/[ \t\r]+$/, "", s); return s }
function err(msg) { print "sources.conf: " msg > "/dev/stderr"; bad = 1 }

function flush() {
    if (name == "") return
    sub(/\/+$/, "", path)
    if (type == "local") {
        if (path == "") err("[" name "] needs path = <folder inside CWA_LOCAL_ROOT>")
        else if (path ~ /^\//) err("[" name "] path is relative to CWA_LOCAL_ROOT, e.g. share/Books, not " path)
        else if (("/" path "/") ~ /\/\.\.\//) err("[" name "] path can't use ..")
        else if (url user token != "") err("[" name "] a local source only takes path")
        else print name "\t" type "\t" path
    } else if (type == "opencloud") {
        if (url !~ /^https:\/\//) err("[" name "] needs url = https://...")
        else if (user == "" || token == "") err("[" name "] needs user and token")
        else if (path != "") err("[" name "] an opencloud source takes url, not path")
        else print name "\t" type "\t" url "\t" user "\t" token
    } else {
        err("[" name "] needs type = local or type = opencloud")
    }
}

{ line = trim($0) }

line == "" || line ~ /^[#;]/ { next }

line ~ /^\[.*\]$/ {
    flush()
    name = trim(substr(line, 2, length(line) - 2))
    type = path = url = user = token = ""
    # The name is also the feeder's state file name.
    if (name !~ /^[a-z0-9][a-z0-9-]*$/) {
        err("line " NR ": [" name "] may only use a-z, 0-9 and -")
        name = ""; skipping = 1
        next
    }
    if (name in names) err("line " NR ": [" name "] is listed twice")
    names[name]; skipping = 0
    next
}

{
    if (skipping) next
    i = index(line, "=")
    if (name == "" || i == 0) { err("line " NR ": expected [name] or key = value"); next }
    key = trim(substr(line, 1, i - 1)); value = trim(substr(line, i + 1))
    if (key == "type") type = value
    else if (key == "path") path = value
    else if (key == "url") url = value
    else if (key == "user") user = value
    else if (key == "token") token = value
    else err("line " NR ": unknown setting '" key "'")
}

END { flush(); exit bad }
