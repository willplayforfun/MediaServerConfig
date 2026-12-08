"""Runs fetch.py against a mock Readeck and a mock web server on localhost.

Usage: python -m unittest test_fetch   (needs pypdf; or run it in the cwa_readeck image)
"""
import importlib.util
import io
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

os.environ.update(READECK_URL="http://unset", READECK_TOKEN="tok")
import fetch  # noqa: E402


def make_pdf(keywords=None):
    w = PdfWriter()
    w.add_blank_page(100, 100)
    if keywords:
        w.add_metadata({"/Keywords": keywords})
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


class Web(BaseHTTPRequestHandler):
    """Serves the pages the bookmarks point at, and records the headers it was sent."""
    seen = []

    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", ctype="application/pdf", **headers):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        Web.seen.append(dict(self.headers))
        path = urllib.parse.urlsplit(self.path).path
        if path == "/paper.pdf":
            self.reply(200, make_pdf())
        elif path == "/tagged.pdf":
            self.reply(200, make_pdf("x, y"), Content_Disposition='attachment; filename="My: Report?.pdf"')
        elif path == "/octet":
            self.reply(200, make_pdf(), ctype="application/octet-stream")
        elif path == "/page.html":
            self.reply(200, b"<html>hello</html>", ctype="text/html")
        elif path == "/redirect":
            self.reply(302, Location="/paper.pdf")
        elif path == "/to-ftp":
            self.reply(302, Location="ftp://example.com/x.pdf")
        elif path == "/big.pdf":
            self.reply(200, make_pdf() + b"0" * 5000)
        elif path == "/flaky":
            self.reply(503, b"busy", ctype="text/plain")
        else:
            self.reply(404, b"nope", ctype="text/plain")


class Readeck(BaseHTTPRequestHandler):
    bookmarks = {}
    patches = []

    def log_message(self, *args):
        pass

    def authorized(self):
        if self.headers.get("Authorization") == "Bearer tok":
            return True
        self.send_response(401)
        self.end_headers()
        return False

    def do_GET(self):
        if not self.authorized():
            return
        url = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(url.query)
        items = [b for b in Readeck.bookmarks.values()
                 if b["has_errors"] and not b["is_archived"]]
        offset, limit = int(q["offset"][0]), int(q["limit"][0])
        body = json.dumps(items[offset:offset + limit]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PATCH(self):
        if not self.authorized():
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        bid = self.path.rsplit("/", 1)[1]
        bm = Readeck.bookmarks.get(bid)
        if bm is None or bm.get("fail_patch"):
            self.send_response(404 if bm is None else 500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        Readeck.patches.append((bid, body))
        bm["labels"] = bm["labels"] + body.get("add_labels", [])
        bm["is_archived"] = body.get("is_archived", bm["is_archived"])
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class FetchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web, cls.readeck = serve(Web), serve(Readeck)
        cls.base = f"http://127.0.0.1:{cls.web.server_port}"
        fetch.READECK_URL = f"http://127.0.0.1:{cls.readeck.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.web.shutdown()
        cls.readeck.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        fetch.INGEST_DIR = Path(self.tmp.name) / "ingest"
        fetch.INGEST_DIR.mkdir()
        fetch.STAGING_DIR = Path(self.tmp.name) / "staging"
        fetch.HEARTBEAT = Path(self.tmp.name) / ".beat"
        fetch.ALLOW_PRIVATE_URLS = True
        fetch.PAGE = 2
        Web.seen.clear()
        Readeck.patches.clear()
        Readeck.bookmarks = {}
        fetch.ATTEMPTS.clear()

    def add(self, bid, path, labels=(), has_errors=True, archived=False):
        Readeck.bookmarks[bid] = {"id": bid, "url": self.base + path, "labels": list(labels),
                                  "has_errors": has_errors, "is_archived": archived}

    def keywords(self, path):
        return str(PdfReader(path).metadata.get("/Keywords"))

    def test_saves_tags_and_marks(self):
        self.add("a1", "/paper.pdf")
        self.add("a2", "/tagged.pdf")
        self.add("a3", "/redirect")
        self.add("a4", "/octet")
        fetch.run_pass()  # four bookmarks over two pages
        self.assertEqual(self.keywords(fetch.INGEST_DIR / "paper.pdf"), "pdf")
        self.assertEqual(self.keywords(fetch.INGEST_DIR / "My Report.pdf"), "pdf, x, y")
        self.assertTrue((fetch.INGEST_DIR / "octet.pdf").exists())
        self.assertEqual(len(Readeck.patches), 4)
        for _, body in Readeck.patches:
            self.assertEqual(body, {"add_labels": ["pdf-sent"], "is_archived": True})
        self.assertTrue(fetch.HEARTBEAT.exists())
        # a3 is also paper.pdf: it waits in staging until CWA has taken the first one
        self.assertEqual([p.name for p in fetch.STAGING_DIR.iterdir()], ["a3@paper.pdf"])
        (fetch.INGEST_DIR / "paper.pdf").unlink()
        Web.seen.clear()
        fetch.run_pass()
        self.assertEqual(list(fetch.STAGING_DIR.iterdir()), [])
        self.assertTrue((fetch.INGEST_DIR / "paper.pdf").exists())
        self.assertEqual(Web.seen, [])

    def test_second_pass_does_nothing(self):
        self.add("b1", "/paper.pdf")
        fetch.run_pass()
        Web.seen.clear()
        fetch.run_pass()
        self.assertEqual(Web.seen, [])
        self.assertEqual(len(Readeck.patches), 1)

    def test_leaves_working_archived_and_handled_bookmarks_alone(self):
        self.add("c2", "/paper.pdf", has_errors=False)
        self.add("c3", "/paper.pdf", labels=("pdf-sent",))
        self.add("c4", "/paper.pdf", archived=True)
        self.add("c5", "/paper.pdf", labels=("pdf-skipped",))
        self.add("c6", "/paper.pdf", labels=("pdf-failed", "other"))
        fetch.run_pass()
        self.assertEqual(Web.seen, [])
        self.assertEqual(Readeck.patches, [])

    def test_not_a_pdf_is_labelled_skipped(self):
        self.add("d1", "/page.html")
        fetch.run_pass()
        self.assertEqual(Readeck.patches, [("d1", {"add_labels": ["pdf-skipped"]})])
        self.assertEqual(list(fetch.INGEST_DIR.iterdir()) + list(fetch.STAGING_DIR.iterdir()), [])

    def test_permanent_failures_are_labelled_failed(self):
        self.add("e1", "/missing.pdf")
        self.add("e2", "/to-ftp")
        fetch.run_pass()
        self.assertEqual([p[1] for p in Readeck.patches], [{"add_labels": ["pdf-failed"]}] * 2)

    def test_too_big_is_labelled_failed(self):
        self.add("f1", "/big.pdf")
        old, fetch.MAX_BYTES = fetch.MAX_BYTES, 2000
        self.addCleanup(setattr, fetch, "MAX_BYTES", old)
        fetch.run_pass()
        self.assertEqual(Readeck.patches, [("f1", {"add_labels": ["pdf-failed"]})])
        self.assertEqual(list(fetch.INGEST_DIR.iterdir()) + list(fetch.STAGING_DIR.iterdir()), [])

    def test_server_error_is_retried(self):
        self.add("g1", "/flaky")
        fetch.run_pass()
        self.assertEqual(Readeck.patches, [])
        self.assertEqual(len(Web.seen), 1)

    def test_delivers_a_file_left_in_staging(self):
        self.add("h1", "/paper.pdf")
        fetch.STAGING_DIR.mkdir()
        (fetch.STAGING_DIR / "h1@paper.pdf").write_bytes(make_pdf())
        (fetch.STAGING_DIR / "h1@half.pdf.part").write_bytes(b"%PDF-")
        fetch.run_pass()
        self.assertEqual(Web.seen, [])  # not downloaded again
        self.assertEqual(Readeck.patches, [("h1", {"add_labels": ["pdf-sent"], "is_archived": True})])
        self.assertEqual([p.name for p in fetch.INGEST_DIR.iterdir()], ["paper.pdf"])
        self.assertEqual(list(fetch.STAGING_DIR.iterdir()), [])

    def test_keywords_are_one_line_and_start_with_the_tag(self):
        # Calibre reads each pdfinfo line separately, so only a keyword value's first line survives.
        path = Path(self.tmp.name) / "lines.pdf"
        path.write_bytes(make_pdf("https://example.org/a\nVolume 1, Issue 2,\nPDF, other"))
        self.assertTrue(fetch.add_keyword(path))
        self.assertEqual(PdfReader(path).metadata.get("/Keywords"),
                         "pdf, https://example.org/a Volume 1, Issue 2, other")

    def test_tags_a_pdf_that_has_xmp_metadata(self):
        # Calibre prefers the XMP packet unless the Info ModDate is newer, so the tags,
        # title and authors are carried over and ModDate is bumped.
        packet = b"""<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/"
 xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:pdf="http://ns.adobe.com/pdf/1.3/">
<dc:title><rdf:Alt><rdf:li xml:lang="x-default">XMP Title</rdf:li></rdf:Alt></dc:title>
<dc:creator><rdf:Seq><rdf:li>Ann Author</rdf:li><rdf:li>Bo Writer</rdf:li></rdf:Seq></dc:creator>
<dc:subject><rdf:Bag><rdf:li>alpha</rdf:li></rdf:Bag></dc:subject>
<pdf:Keywords>beta, gamma</pdf:Keywords>
<xmp:MetadataDate>2025-12-15T04:51:51Z</xmp:MetadataDate>
</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>"""
        writer = PdfWriter()
        writer.add_blank_page(100, 100)
        stream = DecodedStreamObject()
        stream.set_data(packet)
        stream.update({NameObject("/Type"): NameObject("/Metadata"), NameObject("/Subtype"): NameObject("/XML")})
        writer._root_object[NameObject("/Metadata")] = writer._add_object(stream)
        path = Path(self.tmp.name) / "xmp.pdf"
        with open(path, "wb") as f:
            writer.write(f)
        self.assertTrue(fetch.add_keyword(path))
        reader = PdfReader(path)
        info = reader.metadata
        self.assertEqual(info.get("/Keywords"), "pdf, alpha, beta, gamma")
        self.assertEqual((info.get("/Title"), info.get("/Author")), ("XMP Title", "Ann Author & Bo Writer"))
        self.assertGreater(info.modification_date.replace(tzinfo=None),
                           reader.xmp_metadata.xmp_metadata_date.replace(tzinfo=None))

    def test_prompts_cwa_to_notice_the_file(self):
        # CWA's watcher only sees close_write and moved_to; a hard link raises neither,
        # so the file is closed after being opened for writing.
        fetch.STAGING_DIR.mkdir()
        staged = fetch.STAGING_DIR / "q1@paper.pdf"
        staged.write_bytes(make_pdf())
        self.add("q1", "/paper.pdf", has_errors=False)
        with mock.patch("builtins.open", wraps=open) as opened:
            fetch.deliver(staged)
        self.assertIn(mock.call(fetch.INGEST_DIR / "paper.pdf", "ab"), opened.call_args_list)
        self.assertEqual((fetch.INGEST_DIR / "paper.pdf").read_bytes(), make_pdf())

    def test_delivers_a_file_whose_bookmark_was_deleted(self):
        fetch.STAGING_DIR.mkdir()
        (fetch.STAGING_DIR / "gone1@old.pdf").write_bytes(make_pdf())
        self.add("k1", "/octet")
        fetch.run_pass()
        self.assertEqual(sorted(p.name for p in fetch.INGEST_DIR.iterdir()), ["octet.pdf", "old.pdf"])
        self.assertEqual(list(fetch.STAGING_DIR.iterdir()), [])

    def test_a_failing_file_does_not_stop_the_pass(self):
        Readeck.bookmarks["x1"] = {"id": "x1", "url": "", "labels": [], "has_errors": False,
                                   "is_archived": False, "fail_patch": True}
        fetch.STAGING_DIR.mkdir()
        (fetch.STAGING_DIR / "x1@stuck.pdf").write_bytes(make_pdf())
        self.add("k2", "/octet")
        fetch.run_pass()
        self.assertEqual([p.name for p in fetch.INGEST_DIR.iterdir()], ["octet.pdf"])
        self.assertEqual([p.name for p in fetch.STAGING_DIR.iterdir()], ["x1@stuck.pdf"])
        self.assertTrue(fetch.HEARTBEAT.exists())

    def test_a_failing_bookmark_does_not_stop_the_pass(self):
        self.add("k3", "/page.html")
        Readeck.bookmarks["k3"]["fail_patch"] = True
        self.add("k4", "/octet")
        fetch.run_pass()
        self.assertEqual([p.name for p in fetch.INGEST_DIR.iterdir()], ["octet.pdf"])

    def test_unresolvable_host_is_failed_but_dns_trouble_is_retried(self):
        real = socket.getaddrinfo

        def fake(host, *args, **kwargs):
            if host == "nowhere.invalid":
                raise socket.gaierror(socket.EAI_NONAME, "not found")
            if host == "slow-dns.invalid":
                raise socket.gaierror(socket.EAI_AGAIN, "try later")
            return real(host, *args, **kwargs)

        self.add("m1", "/x")
        self.add("m2", "/x")
        Readeck.bookmarks["m1"]["url"] = "http://nowhere.invalid/x.pdf"
        Readeck.bookmarks["m2"]["url"] = "http://slow-dns.invalid/x.pdf"
        with mock.patch.object(socket, "getaddrinfo", fake):
            fetch.run_pass()
        self.assertEqual(Readeck.patches, [("m1", {"add_labels": ["pdf-failed"]})])

    def test_gives_up_after_repeated_temporary_failures(self):
        self.add("n1", "/flaky")
        old, fetch.MAX_ATTEMPTS = fetch.MAX_ATTEMPTS, 3
        self.addCleanup(setattr, fetch, "MAX_ATTEMPTS", old)
        fetch.run_pass()
        fetch.run_pass()
        self.assertEqual(Readeck.patches, [])
        fetch.run_pass()
        self.assertEqual(Readeck.patches, [("n1", {"add_labels": ["pdf-failed"]})])
        self.assertEqual(fetch.ATTEMPTS, {})

    def test_refuses_private_addresses(self):
        fetch.ALLOW_PRIVATE_URLS = False
        self.add("i1", "/paper.pdf")
        fetch.run_pass()
        self.assertEqual(Readeck.patches, [("i1", {"add_labels": ["pdf-failed"]})])
        self.assertEqual(Web.seen, [])

    def test_token_is_only_sent_to_readeck(self):
        self.add("j1", "/redirect")
        fetch.run_pass()
        self.assertTrue(Web.seen)
        for headers in Web.seen:
            self.assertNotIn("Authorization", headers)

    def test_bad_token_stops_the_pass(self):
        old, fetch.TOKEN = fetch.TOKEN, "wrong"
        self.addCleanup(setattr, fetch, "TOKEN", old)
        with self.assertRaisesRegex(RuntimeError, "token rejected"):
            fetch.run_pass()

    def run_main(self, *args):
        with mock.patch.object(sys, "argv", ["fetch.py", *args]):
            fetch.main()

    def test_does_nothing_when_misconfigured(self):
        self.add("p1", "/octet")
        for url, token in (("", "tok"), ("https://r.test", ""), (f"http://127.0.0.1:{self.readeck.server_port}", "tok")):
            with mock.patch.multiple(fetch, READECK_URL=url, TOKEN=token):
                self.assertIsNotNone(fetch.config_problem())
                self.run_main("--once")  # returns instead of exiting or failing
                with self.assertRaisesRegex(SystemExit, "Not configured"):
                    self.run_main("--probe")
        self.assertEqual((Web.seen, Readeck.patches, list(fetch.INGEST_DIR.iterdir())), ([], [], []))
        self.assertFalse(fetch.HEARTBEAT.exists())

    def test_waits_for_the_ingest_folder(self):
        with mock.patch.multiple(fetch, READECK_URL="https://r.test", INGEST_DIR=fetch.INGEST_DIR / "missing"):
            self.assertIn("isn't writable", fetch.config_problem())
            self.run_main("--once")
        with mock.patch.object(fetch, "READECK_URL", "https://r.test"):
            self.assertIsNone(fetch.config_problem())

    def test_healthcheck(self):
        def check():
            with self.assertRaises(SystemExit) as cm:
                self.run_main("--check")
            return cm.exception.code

        with mock.patch.object(fetch, "READECK_URL", "https://r.test"):
            self.assertEqual(check(), 1)  # configured, but no pass yet
            fetch.HEARTBEAT.touch()
            self.assertEqual(check(), 0)
            os.utime(fetch.HEARTBEAT, (1, 1))
            self.assertEqual(check(), 1)
        with mock.patch.object(fetch, "READECK_URL", ""):
            self.assertEqual(check(), 0)  # idle on purpose

    def test_bad_interval_falls_back(self):
        spec = importlib.util.spec_from_file_location("fetch_copy", Path(fetch.__file__))
        copy = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, {"INTERVAL": "soon"}):
            spec.loader.exec_module(copy)
        self.assertEqual(copy.INTERVAL, 600)

    def test_clean_filename(self):
        self.assertEqual(fetch.clean_filename("../a/b:c?.PDF"), "a b c.pdf")
        self.assertEqual(fetch.clean_filename(""), "document.pdf")
        self.assertEqual(fetch.clean_filename("...pdf"), "document.pdf")


if __name__ == "__main__":
    unittest.main()
