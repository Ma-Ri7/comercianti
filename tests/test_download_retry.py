"""Teste pentru retry-ul si diagnosticarea downloader-ului de feed-uri.

Rulare:
    python3 -m unittest discover -s tests -v
"""

import importlib.util
import io
import os
import socket
import ssl
import sys
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(REPO_ROOT, "scripts", "feed_importer.py")

_spec = importlib.util.spec_from_file_location("feed_importer", SCRIPT)
fi = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = fi
_spec.loader.exec_module(fi)

URL = "https://example.test/feed.xml"


def http_error(code):
    return HTTPError(URL, code, "err", {}, io.BytesIO())


class DownloadRetryTest(unittest.TestCase):

    def setUp(self):
        self.sleep_patcher = mock.patch.object(fi.time, "sleep")
        self.sleep = self.sleep_patcher.start()
        self.addCleanup(self.sleep_patcher.stop)

    def test_success_first_attempt(self):
        resp = mock.MagicMock()
        with mock.patch.object(fi, "urlopen", return_value=resp) as u:
            out, _close = fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 1)
        self.assertIs(out, resp)
        self.assertEqual(self.sleep.call_count, 0)

    def test_success_after_transient_timeout(self):
        resp = mock.MagicMock()
        side = [URLError(socket.timeout("timed out")), resp]
        with mock.patch.object(fi, "urlopen", side_effect=side) as u:
            out, _close = fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 2)
        self.assertEqual(self.sleep.call_count, 1)
        self.assertIs(out, resp)

    def test_failure_after_all_attempts(self):
        with mock.patch.object(fi, "urlopen", side_effect=[URLError(socket.timeout("t"))] * 3) as u:
            with self.assertRaises(fi.FeedImportError) as ctx:
                fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 3)
        self.assertEqual(self.sleep.call_count, 2)
        self.assertIn("timeout", str(ctx.exception))

    def test_http_403_no_retry(self):
        with mock.patch.object(fi, "urlopen", side_effect=http_error(403)) as u:
            with self.assertRaises(fi.FeedImportError) as ctx:
                fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 1)
        self.assertEqual(self.sleep.call_count, 0)
        self.assertIn("HTTP 403", str(ctx.exception))

    def test_http_404_no_retry(self):
        with mock.patch.object(fi, "urlopen", side_effect=http_error(404)) as u:
            with self.assertRaises(fi.FeedImportError) as ctx:
                fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 1)
        self.assertIn("HTTP 404", str(ctx.exception))

    def test_http_429_retry(self):
        resp = mock.MagicMock()
        with mock.patch.object(fi, "urlopen", side_effect=[http_error(429), resp]) as u:
            out, _close = fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 2)
        self.assertIs(out, resp)

    def test_http_5xx_retry(self):
        resp = mock.MagicMock()
        with mock.patch.object(fi, "urlopen", side_effect=[http_error(503), resp]) as u:
            out, _close = fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 2)
        self.assertIs(out, resp)

    def test_timeout_retry(self):
        resp = mock.MagicMock()
        with mock.patch.object(fi, "urlopen", side_effect=[URLError(socket.timeout("t")), resp]) as u:
            out, _close = fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 2)
        self.assertIs(out, resp)

    def test_dns_retry(self):
        resp = mock.MagicMock()
        with mock.patch.object(fi, "urlopen", side_effect=[URLError(socket.gaierror("nxdomain")), resp]) as u:
            out, _close = fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 2)
        self.assertIs(out, resp)

    def test_tls_no_retry(self):
        with mock.patch.object(fi, "urlopen", side_effect=URLError(ssl.SSLError("certverify"))) as u:
            with self.assertRaises(fi.FeedImportError) as ctx:
                fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 1)
        self.assertIn("tls", str(ctx.exception))

    def test_unknown_oserror_no_retry(self):
        # OSError necunoscut (nu este timeout/dns/tls/conexiune) -> fara retry
        with mock.patch.object(fi, "urlopen", side_effect=URLError(OSError("unknown"))) as u:
            with self.assertRaises(fi.FeedImportError) as ctx:
                fi._open_source(URL, timeout=30.0)
        self.assertEqual(u.call_count, 1)
        self.assertEqual(self.sleep.call_count, 0)
        self.assertIn("alta eroare de retea", str(ctx.exception))

    def test_parsing_error_no_retry(self):
        # urlopen reuseste o singura data; eroarea de parsare nu declanseaza re-descarcare
        bad = io.BytesIO(b"<items><item></items>")
        with mock.patch.object(fi, "urlopen", return_value=bad) as u:
            with self.assertRaises(fi.FeedImportError) as ctx:
                fi.import_feed(URL, timeout=30.0)
        self.assertEqual(u.call_count, 1)
        self.assertIn("XML", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()