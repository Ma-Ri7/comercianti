"""Teste pentru generatorul indexului de cautare (prototip local)."""

import importlib.util
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(REPO_ROOT, "scripts")

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

_spec = importlib.util.spec_from_file_location("build_search_index", os.path.join(SCRIPTS, "build_search_index.py"))
b = importlib.util.module_from_spec(_spec)
sys.modules["build_search_index"] = b
_spec.loader.exec_module(b)

AFF = "https://event.2performant.com/events/click?adid=1&unique=aaaaaaaaaaaaaaaa"
IMG = "https://img.example.com/p.jpg"


def make_offer(record_id="rec1", title="Bluza Test", price="99.90", affiliate=AFF,
               image=IMG, merchant="magazin.example", slug="magazin-example",
               stale=False, currency=None):
    return {
        "record_id": record_id, "title": title, "price": price,
        "affiliate_url": affiliate, "image_url": image,
        "merchant": merchant, "merchant_slug": slug,
        "stale": stale, "currency": currency,
        "offer_id": "off_x", "description": "d", "fingerprint": "fp",
        "source_id": "src", "source_format": "xml", "imported_at": "2026-01-01T00:00:00+00:00",
        "source_updated_at": None, "images": [image],
    }


def make_catalog(*offers):
    return {"count": len(offers), "merchants": [], "offers": list(offers), "quarantined_conflicts": []}


def write_catalog(tmpdir, catalog):
    path = os.path.join(tmpdir, "catalog.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(catalog, fh)
    return path


class BuildSearchIndexTest(unittest.TestCase):

    def test_valid_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, make_catalog(make_offer("r1", "Bluza Test", "99.90"), make_offer("r2", "Alt Produs", "10.50")))
            index, report = b.build_index(cat)
            self.assertEqual(report["accepted"], 2)
            self.assertEqual(report["rejected"], 0)
            self.assertEqual(index[0]["title"], "Bluza Test")
            self.assertEqual(index[0]["price"], "99.90")
            self.assertAlmostEqual(index[0]["price_num"], 99.90)
            self.assertIsNone(index[0]["currency"])
            self.assertNotIn("description", index[0])
            self.assertNotIn("fingerprint", index[0])
            # schema compacta: title_norm si merchant_slug nu mai sunt publicate
            self.assertNotIn("title_norm", index[0])
            self.assertNotIn("merchant_slug", index[0])
            # cheile corespund exact listei INDEX_FIELDS
            self.assertEqual(set(index[0].keys()), set(b.INDEX_FIELDS))

    def test_catalog_missing(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileNotFoundError):
                b.build_index(os.path.join(d, "nope.json"))

    def test_catalog_invalid_structure(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, {"foo": 1})
            with self.assertRaises(ValueError):
                b.build_index(cat)
            cat2 = write_catalog(d, [1, 2, 3])
            with self.assertRaises(ValueError):
                b.build_index(cat2)

    def test_duplicate_record_id(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, make_catalog(make_offer("r1"), make_offer("r1")))
            index, report = b.build_index(cat)
            self.assertEqual(report["accepted"], 1)
            self.assertEqual(report["rejected"], 1)
            self.assertIn("duplicate_record_id", report["rejection_reasons"])

    def test_invalid_price(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, make_catalog(make_offer("p1", price="abc"), make_offer("p2", price="0"), make_offer("p3", price="-5")))
            index, report = b.build_index(cat)
            self.assertEqual(report["accepted"], 0)
            self.assertEqual(report["rejection_reasons"]["invalid_price"], 3)

    def test_price_decimal_precision(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, make_catalog(
                make_offer("a", price="5"), make_offer("b", price="5.5"),
                make_offer("c", price="5.55"), make_offer("d", price="0.004")))
            index, report = b.build_index(cat)
            self.assertEqual(report["accepted"], 4)
            self.assertEqual([o["price"] for o in index], ["5", "5.5", "5.55", "0.004"])
            for o in index:
                self.assertAlmostEqual(o["price_num"], float(o["price"]))

    def test_invalid_image(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, make_catalog(make_offer("i1", image="http://img.example.com/x.jpg")))
            index, report = b.build_index(cat)
            self.assertEqual(report["rejected"], 1)
            self.assertIn("invalid_image", report["rejection_reasons"])

    def test_invalid_affiliate(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, make_catalog(make_offer("a1", affiliate="https://example.com/x")))
            index, report = b.build_index(cat)
            self.assertEqual(report["rejected"], 1)
            self.assertIn("invalid_affiliate", report["rejection_reasons"])

    def test_stale_flag(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, make_catalog(make_offer("s1", stale=True), make_offer("s2", stale=False)))
            index, report = b.build_index(cat)
            self.assertEqual(report["accepted"], 2)
            by_id = {o["record_id"]: o["stale"] for o in index}
            self.assertEqual(by_id, {"s1": True, "s2": False})

    def test_currency_null(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, make_catalog(make_offer("c1")))
            index, report = b.build_index(cat)
            self.assertIsNone(index[0]["currency"])

    def test_diacritics_normalization(self):
        self.assertEqual(b.normalize_title("Șaten Bluză bărbați Încălțăminte"), "saten bluza barbati incaltaminte")
        self.assertEqual(b.normalize_title("Pinko  bluză   cu bretele"), "pinko bluza cu bretele")

    def test_price_num_matches_price(self):
        with tempfile.TemporaryDirectory() as d:
            cat = write_catalog(d, make_catalog(make_offer("x1", price="129.9"), make_offer("x2", price="49.50")))
            index, report = b.build_index(cat)
            for o in index:
                self.assertAlmostEqual(o["price_num"], float(o["price"]), places=6)

    def test_preserve_previous_on_failure(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "index.json")
            rep = os.path.join(d, "index.report.json")
            with open(out, "w", encoding="utf-8") as fh:
                fh.write("PREVIOUS_INDEX")
            missing = os.path.join(d, "missing.json")
            rc = b.main(["--catalog", missing, "--output", out, "--report", rep])
            self.assertEqual(rc, 1)
            with open(out, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "PREVIOUS_INDEX")


if __name__ == "__main__":
    unittest.main()