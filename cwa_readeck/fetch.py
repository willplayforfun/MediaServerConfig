#!/usr/bin/env python3
"""Downloads PDFs that Readeck saved as bookmarks with an extraction error into CWA's ingest folder.

Setup and behaviour: docs/CalibreSetupGuide.md.
Usage: fetch.py            fetch every INTERVAL seconds
       fetch.py --once     one pass, then exit
       fetch.py --probe    list the bookmarks a pass would look at; change nothing
       fetch.py --check    exit 0 if the last pass was recent (container healthcheck)
"""
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

from pypdf import PdfReader, PdfWriter

READECK_URL = os.environ.get("READECK_URL", "").rstrip("/")
TOKEN = os.environ.get("READECK_TOKEN", "")
KEYWORD = os.environ.get("KEYWORD", "pdf")
try:
    INTERVAL = max(60, int(os.environ.get("INTERVAL", "600")))
except ValueError:
    INTERVAL = 600
# Same filesystem, so a file can be linked from one to the other.
INGEST_DIR = Path(os.environ.get("INGEST_DIR", "/feed/ingest"))
STAGING_DIR = Path(os.environ.get("STAGING_DIR", "/feed/readeck-staging"))
HEARTBEAT = Path(os.environ.get("HEARTBEAT", "/tmp/last-pass"))
ALLOW_PRIVATE_URLS = os.environ.get("ALLOW_PRIVATE_URLS") == "1"  # for tests only

MAX_BYTES = 200 * 1024 * 1024
TAG_MAX_BYTES = 50 * 1024 * 1024  # pypdf holds the whole file in memory
TIMEOUT = 30  # seconds per network read
DEADLINE = 900  # seconds for one download
PAGE = 50
MAX_ATTEMPTS = 6  # temporary failures in a row (about an hour) before a bookmark is labelled failed
USER_AGENT = "cwa_readeck/1.0 (personal ebook library)"

SENT, SKIPPED, FAILED = "pdf-sent", "pdf-skipped", "pdf-failed"
DONE_LABELS = {SENT, SKIPPED, FAILED}
ATTEMPTS = {}  # bookmark id -> temporary failures so far; starts over when the container restarts


def log(msg):
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


# --- Fetching the PDF ---------------------------------------------------------
# Bookmark URLs are user-supplied, so everything below refuses non-public
# addresses, and connects to the address it checked.

class Refused(OSError):
    pass


class NotPdf(Exception):
    pass


class Permanent(Exception):
    pass


class Transient(Exception):
    pass


def connect_checked(host, port, timeout):
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not ALLOW_PRIVATE_URLS:
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.version == 6 and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            if not ip.is_global:
                raise Refused(f"{host} resolves to a non-public address")
    err = OSError(f"no address for {host}")
    for family, kind, proto, _, addr in infos:
        sock = None
        try:
            sock = socket.socket(family, kind, proto)
            sock.settimeout(timeout)
            sock.connect(addr)
            return sock
        except OSError as e:
            if sock:
                sock.close()
            err = e
    raise err


class CheckedHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = connect_checked(self.host, self.port, self.timeout)


class CheckedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        sock = connect_checked(self.host, self.port, self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(CheckedHTTP, req)


class HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(CheckedHTTPS, req, context=ssl.create_default_context())


def make_fetch_opener():
    # Only http(s), so a redirect to another scheme fails as "unknown url type".
    opener = urllib.request.OpenerDirector()
    for handler in (urllib.request.HTTPRedirectHandler(), urllib.request.HTTPDefaultErrorHandler(),
                    urllib.request.HTTPErrorProcessor(), HTTPHandler(), HTTPSHandler(),
                    urllib.request.UnknownHandler()):
        opener.add_handler(handler)
    return opener


def clean_filename(name):
    stem = re.sub(r"\.pdf$", "", name or "", flags=re.I)
    stem = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]+', " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip(" .")[:120].rstrip(" .")
    return (stem or "document") + ".pdf"


def filename_for(resp):
    try:
        name = resp.headers.get_filename()
    except Exception:
        name = None
    if not name:
        name = urllib.parse.unquote(PurePosixPath(urllib.parse.urlsplit(resp.geturl()).path).name)
    return clean_filename(name)


def split_keywords(text):
    # No line breaks: Calibre reads the value from pdfinfo's output line by line, so it stops at the first.
    return [" ".join(k.split()) for k in str(text or "").split(",") if k.strip()]


def add_keyword(path):
    """Adds KEYWORD to the PDF's keywords. Returns False, leaving the file as it was, if it can't."""
    out = path.with_name(path.name + ".tagged")
    try:
        if path.stat().st_size > TAG_MAX_BYTES:
            raise ValueError("too big to tag")
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError("encrypted")
        writer = PdfWriter(clone_from=reader)
        info = reader.metadata or {}
        keywords = split_keywords(info.get("/Keywords"))
        meta = {}
        try:
            xmp = reader.xmp_metadata
        except Exception:
            xmp = None
        if xmp is not None:
            # Calibre takes the tags, title and authors from the XMP packet, and only from
            # the Info dict if its ModDate is newer. So copy the XMP values over, and bump it.
            keywords += [str(k) for k in xmp.dc_subject or []] + split_keywords(xmp.pdf_keywords)
            meta["/ModDate"] = time.strftime("D:%Y%m%d%H%M%SZ", time.gmtime())
            if not info.get("/Title") and xmp.dc_title:
                meta["/Title"] = xmp.dc_title.get("x-default") or next(iter(xmp.dc_title.values()))
            if not info.get("/Author") and xmp.dc_creator:
                meta["/Author"] = " & ".join(xmp.dc_creator)
        keywords = [KEYWORD] + [k for k in dict.fromkeys(keywords) if k.lower() != KEYWORD.lower()]
        meta["/Keywords"] = ", ".join(keywords)
        writer.add_metadata(meta)
        with open(out, "wb") as f:
            writer.write(f)
        os.replace(out, path)
        return True
    except Exception as e:
        log(f"  couldn't add the '{KEYWORD}' keyword ({e}); it won't match a shelf on that tag")
        out.unlink(missing_ok=True)
        return False


def download(url, bookmark_id, opener):
    """Saves the PDF at url into STAGING_DIR as <bookmark_id>@<name>.pdf and returns its path.

    Raises NotPdf (the URL isn't a PDF), Permanent (don't try again) or Transient (try again).
    """
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise Permanent("not an http(s) URL")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/pdf,*/*;q=0.5"})
    part = None
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            length = resp.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > MAX_BYTES:
                raise Permanent(f"larger than {MAX_BYTES // 2**20} MB")
            head = resp.read(1024)
            if b"%PDF-" not in head:
                raise NotPdf(resp.headers.get_content_type())
            final = STAGING_DIR / f"{bookmark_id}@{filename_for(resp)}"
            part = final.with_name(final.name + ".part")
            total, deadline = len(head), time.monotonic() + DEADLINE
            with open(part, "wb") as f:
                f.write(head)
                while chunk := resp.read(1 << 20):
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise Permanent(f"larger than {MAX_BYTES // 2**20} MB")
                    if time.monotonic() > deadline:
                        raise Transient("download took too long")
                    f.write(chunk)
            if length and length.isdigit() and total != int(length):
                raise Transient("download was cut short")
        add_keyword(part)
        os.replace(part, final)
        return final
    except urllib.error.HTTPError as e:
        if e.code in (408, 425, 429) or e.code >= 500:
            raise Transient(f"HTTP {e.code}")
        raise Permanent(f"HTTP {e.code}")
    except urllib.error.URLError as e:
        reason = e.reason
        no_such_host = isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_NONAME
        if no_such_host or isinstance(reason, (Refused, ssl.SSLCertVerificationError)) \
                or "unknown url type" in str(reason):
            raise Permanent(str(reason))
        raise Transient(str(reason))
    except (OSError, http.client.HTTPException) as e:
        raise Transient(str(e))
    finally:
        if part is not None:
            part.unlink(missing_ok=True)


# --- Readeck ------------------------------------------------------------------

class NoRedirect(urllib.request.HTTPRedirectHandler):
    # The token must not follow a redirect to another host.
    def redirect_request(self, *args, **kwargs):
        return None


API = urllib.request.build_opener(NoRedirect)


class ApiError(RuntimeError):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def api(method, path, params=None, body=None):
    url = f"{READECK_URL}/api{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        with API.open(urllib.request.Request(url, data=data, method=method, headers=headers), timeout=TIMEOUT) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        hint = {401: " (token rejected)", 403: " (the token needs bookmark read and write access)"}.get(e.code, "")
        raise ApiError(f"Readeck {method} {path}: HTTP {e.code}{hint}", e.code) from None
    return json.loads(raw) if raw else None


def candidates():
    """Bookmarks that failed to extract and haven't been handled."""
    found, offset = [], 0
    while True:
        page = api("GET", "/bookmarks", {"has_errors": "true", "is_archived": "false",
                                         "limit": PAGE, "offset": offset})
        found += page
        if len(page) < PAGE:
            break
        offset += PAGE
    return [b for b in found if not DONE_LABELS & set(b.get("labels") or [])]


def mark(bookmark_id, label, archive=False):
    body = {"add_labels": [label]}
    if archive:
        body["is_archived"] = True
    api("PATCH", f"/bookmarks/{bookmark_id}", body=body)


# --- Handing over to CWA --------------------------------------------------------

def deliver(staged):
    """Marks the bookmark as sent, then links the PDF into ingest.

    Marking comes first, so a failure never imports a PDF twice. A file left in
    staging (the container stopped, or the name was taken) is delivered by the next pass.
    """
    bookmark_id, name = staged.name.split("@", 1)
    try:
        mark(bookmark_id, SENT, archive=True)
    except ApiError as e:
        if e.code != 404:
            raise
        log(f"{bookmark_id}: the bookmark is gone from Readeck; delivering {name} anyway")
    try:
        os.link(staged, INGEST_DIR / name)
    except FileExistsError:
        log(f"{bookmark_id}: {name} is already waiting in ingest; trying again next pass")
        return
    # CWA's watcher only reacts to close_write and moved_to, and a link raises neither.
    try:
        with open(INGEST_DIR / name, "ab"):
            pass
    except OSError as e:
        log(f"{bookmark_id}: couldn't prompt CWA to import {name} ({e}); it imports it when CWA restarts")
    staged.unlink()
    log(f"{bookmark_id}: {name} handed to CWA")


def handle(bookmark, opener):
    bid, url = str(bookmark.get("id", "")), bookmark.get("url", "")
    host = urllib.parse.urlsplit(url).netloc
    if not re.fullmatch(r"[A-Za-z0-9_-]+", bid):
        log(f"{bid!r}: unexpected bookmark id; skipped")
        return
    try:
        staged = download(url, bid, opener)
        log(f"{bid} ({host}): downloaded {staged.name.split('@', 1)[1]}, {staged.stat().st_size // 1024} KB")
        deliver(staged)
    except NotPdf as e:
        log(f"{bid} ({host}): not a PDF ({e}); labelled {SKIPPED}")
        mark(bid, SKIPPED)
    except Permanent as e:
        log(f"{bid} ({host}): {e}; labelled {FAILED}. Remove that label in Readeck to retry")
        mark(bid, FAILED)
    except Transient as e:
        ATTEMPTS[bid] = ATTEMPTS.get(bid, 0) + 1
        if ATTEMPTS[bid] < MAX_ATTEMPTS:
            log(f"{bid} ({host}): {e}; trying again next pass")
            return
        log(f"{bid} ({host}): {e}; gave up after {MAX_ATTEMPTS} passes; labelled {FAILED}. "
            "Remove that label in Readeck to retry")
        mark(bid, FAILED)
    ATTEMPTS.pop(bid, None)


def run_pass(probe=False):
    if probe:
        todo = candidates()
        print(f"{len(todo)} bookmark(s) with an error, not yet handled:")
        for b in todo[:20]:
            print(f"  {b.get('id')}  {urllib.parse.urlsplit(b.get('url', '')).netloc}  "
                  f"state={b.get('state')} labels={b.get('labels')}")
        return
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    for leftover in (*STAGING_DIR.glob("*.part"), *STAGING_DIR.glob("*.tagged")):
        leftover.unlink()
    # One failing file or bookmark mustn't stop the rest of the pass.
    for staged in sorted(STAGING_DIR.glob("*@*.pdf")):
        try:
            deliver(staged)
        except (ApiError, OSError) as e:
            log(f"{staged.name}: {e}; trying again next pass")
    todo = candidates()
    if todo:
        log(f"{len(todo)} bookmark(s) to look at")
    opener = make_fetch_opener()
    for bookmark in todo:
        try:
            handle(bookmark, opener)
        except (ApiError, OSError) as e:
            log(f"{bookmark.get('id')}: {e}; trying again next pass")
    HEARTBEAT.touch()


def ingest_writable():
    return INGEST_DIR.is_dir() and os.access(INGEST_DIR, os.W_OK) and os.access(STAGING_DIR.parent, os.W_OK)


def config_problem(need_ingest=True):
    """Why a pass can't run yet, or None. Until it's fixed the service does nothing."""
    missing = [n for n, v in (("READECK_URL", READECK_URL), ("READECK_TOKEN", TOKEN)) if not v]
    if missing:
        return f"{', '.join(missing)} not set"
    if not READECK_URL.startswith("https://"):
        return "READECK_URL must start with https://, because the token goes over it"
    if need_ingest and not ingest_writable():
        return f"{INGEST_DIR} isn't writable by this user (is the cwa service running?)"
    return None


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "--check":
        if config_problem():  # idle on purpose
            sys.exit(0)
        age = time.time() - HEARTBEAT.stat().st_mtime if HEARTBEAT.exists() else 1e9
        sys.exit(0 if age < 3 * INTERVAL + 60 else 1)
    if mode == "--probe":
        if problem := config_problem(need_ingest=False):
            sys.exit(f"Not configured: {problem}")
        run_pass(probe=True)
        print("CWA's ingest folder is writable." if ingest_writable()
              else "CWA's ingest folder is NOT writable: start the cwa service first, so cwa-init creates it.")
        return
    last = ""  # differs from every problem, and from None
    while True:
        problem = config_problem()
        if problem != last:
            last = problem
            log(f"Doing nothing: {problem}" if problem
                else f"Checking {READECK_URL} for PDFs every {INTERVAL}s.")
        if not problem:
            try:
                run_pass()
            except Exception as e:
                log(f"pass failed: {e}")
                if not isinstance(e, RuntimeError):
                    traceback.print_exc()
        if mode == "--once":
            return
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
