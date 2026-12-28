"""Teste pentru scripts/publish_index.py (validare si comparare index).

Rulare:
    python3 -m unittest discover -s tests -v
"""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(REPO_ROOT, "scripts", "publish_index.py")

_spec = importlib.util.spec_from_file_location("publish_index", SCRIPT)
pi = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = pi
_spec.loader.exec_module(pi)


def make_offer(i=0):
    """Oferta valida, cu currency=None (moneda neconfirmata)."""
    return {
        "record_id": "rec_%04d" % i,
        "title": "Produs %d" % i,
        "price": "10.5",
        "price_num": 10.5,
        "currency": None,
        "merchant": "magazin.ro",
        "image_url": "https://img.example.com/img_%d.jpg" % i,
        "affiliate_url": "https://event.2performant.com/events/click?ad_type=x&unique=%d" % i,
        "stale": False,
    }


def make_catalog_report(passed=True, failed_feeds=None):
    """Raport multi-feed valid, conform structurii reale din multi_feed.py."""
    return {
        "generated_at": "2026-12-22T00:00:00+00:00",
        "feeds": {
            "active": ["answear", "zappatos", "inpuff", "shopika", "gorgeaux",
                       "dyfashion", "zandra", "originals"],
            "imported_ok": ["answear", "zappatos", "inpuff", "shopika", "gorgeaux",
                            "dyfashion", "zandra", "originals"],
            "failed": failed_feeds or [],
            "stale": [],
        },
        "counts": {
            "read": 3,
            "accepted": 3,
            "exact_duplicates": 0,
            "conflicts": 0,
            "stale_offers": 0,
            "total_publishable": 3,
        },
        "per_feed": [],
        "validation": {"passed": passed, "checks": {}},
        "duration_seconds": 1.0,
    }


def make_index_report(accepted=3, rejected=0):
    """Raport generator index, conform structurii reale din build_search_index.py."""
    return {
        "generated_at": "2026-12-22T00:00:00+00:00",
        "processed": accepted,
        "accepted": accepted,
        "rejected": rejected,
        "rejection_reasons": {},
    }


class TempFilesMixin:
    """Creeaza fisiere temporare pentru index, raport index si raport catalog."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.index_path = os.path.join(self.dir, "index.json")
        self.index_report_path = os.path.join(self.dir, "index.report.json")
        self.catalog_report_path = os.path.join(self.dir, "catalog.report.json")
        self.previous_path = os.path.join(self.dir, "previous.json")

    def tearDown(self):
        self.tmp.cleanup()

    def write_index(self, offers):
        with open(self.index_path, "w", encoding="utf-8") as fh:
            json.dump(offers, fh)

    def write_index_report(self, report):
        with open(self.index_report_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh)

    def write_catalog_report(self, report):
        with open(self.catalog_report_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh)

    def write_previous(self, offers):
        with open(self.previous_path, "w", encoding="utf-8") as fh:
            json.dump(offers, fh)

class TestIndexSchema(TempFilesMixin, unittest.TestCase):
    """Validarea schemei si a tipurilor de campuri."""

    def _valid(self):
        self.write_index([make_offer(0), make_offer(1), make_offer(2)])
        self.write_index_report(make_index_report())
        self.write_catalog_report(make_catalog_report())

    def test_valid_index_ok(self):
        self._valid()
        ok, errors, index = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertTrue(ok, errors)
        self.assertEqual(len(index), 3)

    def test_currency_null_accepted(self):
        offers = [make_offer(0), make_offer(1)]
        self.write_index(offers)
        self.write_index_report(make_index_report(accepted=2))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertTrue(ok, errors)

    def test_index_not_list(self):
        with open(self.index_path, "w") as fh:
            json.dump({"not": "list"}, fh)
        self.write_index_report(make_index_report())
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("nu este o lista" in e for e in errors))

    def test_index_empty_list(self):
        self.write_index([])
        self.write_index_report(make_index_report(accepted=0))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("lista este goala" in e for e in errors))

    def test_index_invalid_json(self):
        with open(self.index_path, "w") as fh:
            fh.write("{invalid json")
        self.write_index_report(make_index_report())
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("index: JSON invalid" in e for e in errors))

    def test_missing_field(self):
        offer = make_offer(0)
        del offer["title"]
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("missing_fields" in e and "title" in e for e in errors))

    def test_extra_field(self):
        offer = make_offer(0)
        offer["title_norm"] = "produs 0"
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("extra_fields" in e and "title_norm" in e for e in errors))

    def test_invalid_price(self):
        offer = make_offer(0)
        offer["price"] = "abc"
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("invalid_price" in e for e in errors))

    def test_record_id_missing(self):
        offer = make_offer(0)
        offer["record_id"] = ""
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("invalid_record_id" in e for e in errors))

    def test_record_id_duplicate(self):
        o1 = make_offer(0)
        o2 = make_offer(0)  # acelasi record_id
        self.write_index([o1, o2])
        self.write_index_report(make_index_report(accepted=2))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("record_id duplicat" in e for e in errors))

    def test_price_num_bool_true(self):
        offer = make_offer(0)
        offer["price_num"] = True
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("invalid_price_num" in e for e in errors))

    def test_price_num_bool_false(self):
        offer = make_offer(0)
        offer["price_num"] = False
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)

    def test_record_id_non_string(self):
        offer = make_offer(0)
        offer["record_id"] = 12345
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("invalid_record_id" in e for e in errors))

    def test_affiliate_not_url(self):
        offer = make_offer(0)
        offer["affiliate_url"] = "not-a-url"
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("invalid_affiliate" in e for e in errors))

    def test_affiliate_no_host(self):
        offer = make_offer(0)
        offer["affiliate_url"] = "https://"
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("invalid_affiliate" in e for e in errors))

    def test_affiliate_forbidden_domain(self):
        offer = make_offer(0)
        offer["affiliate_url"] = "https://example.com/x"
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("invalid_affiliate" in e for e in errors))

    def test_price_price_num_mismatch(self):
        offer = make_offer(0)
        offer["price"] = "10.5"
        offer["price_num"] = 99.99
        self.write_index([offer])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("price_price_num_mismatch" in e for e in errors))


class TestReportValidation(TempFilesMixin, unittest.TestCase):
    """Validarea raportului catalogului si a raportului indexului."""

    def _write_valid_all(self, accepted=3):
        self.write_index([make_offer(i) for i in range(accepted)])
        self.write_index_report(make_index_report(accepted=accepted))
        self.write_catalog_report(make_catalog_report())

    def test_catalog_report_validation_false(self):
        self._write_valid_all()
        self.write_catalog_report(make_catalog_report(passed=False))
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("validation.passed = False" in e for e in errors))

    def test_catalog_report_failed_feed(self):
        self._write_valid_all()
        report = make_catalog_report()
        report["feeds"]["failed"] = ["answear"]
        self.write_catalog_report(report)
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("feeduri esuate" in e and "answear" in e for e in errors))

    def test_catalog_report_invalid_structure(self):
        self._write_valid_all()
        with open(self.catalog_report_path, "w") as fh:
            json.dump([1, 2, 3], fh)
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("structura invalida" in e for e in errors))

    def test_catalog_report_missing(self):
        self._write_valid_all()
        os.unlink(self.catalog_report_path)
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("raport catalog" in e for e in errors))

    def test_index_report_rejected(self):
        self._write_valid_all()
        self.write_index_report(make_index_report(accepted=3, rejected=1))
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("respinse" in e for e in errors))

    def test_index_report_mismatch_count(self):
        self._write_valid_all(accepted=3)
        self.write_index_report(make_index_report(accepted=5))
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("!=" in e for e in errors))

    def test_index_report_missing(self):
        self._write_valid_all()
        os.unlink(self.index_report_path)
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("raport index" in e for e in errors))

    def test_index_report_invalid_structure(self):
        self._write_valid_all()
        with open(self.index_report_path, "w") as fh:
            json.dump("not-a-dict", fh)
        ok, errors, _ = pi.validate_index(
            self.index_path, self.index_report_path, self.catalog_report_path)
        self.assertFalse(ok)
        self.assertTrue(any("structura invalida" in e for e in errors))
class TestPreviousComparison(TempFilesMixin, unittest.TestCase):
    """Comportamentul argumentului --previous."""

    def _valid_new(self):
        self.write_index([make_offer(0), make_offer(1)])
        self.write_index_report(make_index_report(accepted=2))
        self.write_catalog_report(make_catalog_report())

    def _write_previous_file(self, path, content):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)

    def test_first_publication_no_previous(self):
        self._valid_new()
        identical, new_hash, old_hash = pi.compare_index(
            self.index_path, None)
        self.assertFalse(identical)
        self.assertIsNotNone(new_hash)
        self.assertIsNone(old_hash)

    def test_preferinte_previous_nonexistent(self):
        self._valid_new()
        with self.assertRaises(ValueError):
            pi.compare_index(self.index_path, self.previous_path)

    def test_previous_valid_identical(self):
        offers = [make_offer(0), make_offer(1)]
        self.write_index(offers)
        self.write_index_report(make_index_report(accepted=2))
        self.write_catalog_report(make_catalog_report())
        # Copie identica byte-cu-byte a indexului
        with open(self.index_path, "rb") as src, open(self.previous_path, "wb") as dst:
            dst.write(src.read())
        identical, new_hash, old_hash = pi.compare_index(
            self.index_path, self.previous_path)
        self.assertTrue(identical)
        self.assertEqual(new_hash, old_hash)

    def test_previous_valid_different(self):
        self.write_index([make_offer(0)])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        self.write_previous([make_offer(99)])
        identical, new_hash, old_hash = pi.compare_index(
            self.index_path, self.previous_path)
        self.assertFalse(identical)
        self.assertNotEqual(new_hash, old_hash)

    def test_previous_empty_file(self):
        self.write_index([make_offer(0)])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        open(self.previous_path, "w").close()  # fisier gol
        with self.assertRaises(ValueError):
            pi.compare_index(self.index_path, self.previous_path)

    def test_previous_json_invalid(self):
        self.write_index([make_offer(0)])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        self._write_previous_file(self.previous_path, "{invalid json")
        with self.assertRaises(ValueError):
            pi.compare_index(self.index_path, self.previous_path)

    def test_previous_not_list(self):
        self.write_index([make_offer(0)])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        with open(self.previous_path, "w") as fh:
            json.dump({"not": "list"}, fh)
        with self.assertRaises(ValueError):
            pi.compare_index(self.index_path, self.previous_path)

    def test_previous_empty_list(self):
        self.write_index([make_offer(0)])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        with open(self.previous_path, "w") as fh:
            json.dump([], fh)
        with self.assertRaises(ValueError):
            pi.compare_index(self.index_path, self.previous_path)


class TestMainExitCodes(TempFilesMixin, unittest.TestCase):
    """Codurile de iesire ale functiei main()."""

    def _valid_all(self):
        self.write_index([make_offer(0), make_offer(1)])
        self.write_index_report(make_index_report(accepted=2))
        self.write_catalog_report(make_catalog_report())

    def _args(self, previous=None):
        argv = [
            "--index", self.index_path,
            "--index-report", self.index_report_path,
            "--catalog-report", self.catalog_report_path,
        ]
        if previous is not None:
            argv += ["--previous", previous]
        return argv

    def test_main_valid_first_publication(self):
        self._valid_all()
        code = pi.main(self._args())
        self.assertEqual(code, 0)

    def test_main_valid_identical_previous(self):
        self._valid_all()
        self.write_previous([make_offer(0), make_offer(1)])
        # Sincronizam exact continutul indexului in previous
        with open(self.index_path, "rb") as src, open(self.previous_path, "wb") as dst:
            dst.write(src.read())
        code = pi.main(self._args(previous=self.previous_path))
        self.assertEqual(code, 0)

    def test_main_previous_nonexistent(self):
        self._valid_all()
        code = pi.main(self._args(previous=self.previous_path))
        self.assertEqual(code, 1)

    def test_main_invalid_index(self):
        with open(self.index_path, "w") as fh:
            fh.write("{bad")
        self.write_index_report(make_index_report(accepted=2))
        self.write_catalog_report(make_catalog_report())
        code = pi.main(self._args())
        self.assertEqual(code, 1)

    def test_main_validation_failed(self):
        self._valid_all()
        self.write_catalog_report(make_catalog_report(passed=False))
        code = pi.main(self._args())
        self.assertEqual(code, 1)

    def test_main_previous_empty(self):
        self._valid_all()
        open(self.previous_path, "w").close()  # fisier gol
        code = pi.main(self._args(previous=self.previous_path))
        self.assertEqual(code, 1)

    def test_main_previous_json_invalid(self):
        self._valid_all()
        with open(self.previous_path, "w") as fh:
            fh.write("{bad json")
        code = pi.main(self._args(previous=self.previous_path))
        self.assertEqual(code, 1)


class TestSha256Error(TempFilesMixin, unittest.TestCase):
    """Erori controlate la calcularea SHA-256 / citirea fisierelor."""

    def test_compute_sha256_missing_file(self):
        with self.assertRaises(OSError):
            pi.compute_sha256(os.path.join(self.dir, "nonexistent.json"))

    def test_compare_index_previous_empty_file(self):
        self.write_index([make_offer(0)])
        self.write_index_report(make_index_report(accepted=1))
        self.write_catalog_report(make_catalog_report())
        open(self.previous_path, "w").close()  # fisier gol
        with self.assertRaises(ValueError):
            pi.compare_index(self.index_path, self.previous_path)


if __name__ == "__main__":
    unittest.main()