"""Teste automate pentru importatorul multi-format XML/CSV (prototip local).

Rulare:
    python3 -m unittest discover -s tests -v
"""

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(REPO_ROOT, "scripts", "feed_importer.py")

_spec = importlib.util.spec_from_file_location("feed_importer", SCRIPT)
fi = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = fi
_spec.loader.exec_module(fi)

AFF_1 = "https://event.2performant.com/events/click?adid=111111&amp;unique=aaaaaaaaaaaaaaaa"
AFF_2 = "https://event.2performant.com/events/click?adid=222222&amp;unique=bbbbbbbbbbbbbbbb"
# In CSV, "&" nu trebuie escapat:
AFF_CSV_1 = "https://event.2performant.com/events/click?adid=111111&unique=aaaaaaaaaaaaaaaa"
AFF_CSV_2 = "https://event.2performant.com/events/click?adid=222222&unique=bbbbbbbbbbbbbbbb"


def item_xml(title="Produs Test", aff_code=AFF_1, price="99.90",
             campaign="Magazin Test", image="https://img.example.com/p.jpg",
             description="Descriere"):
    return (
        "<item>"
        "<title>{title}</title>"
        "<aff_code>{aff_code}</aff_code>"
        "<price>{price}</price>"
        "<campaign_name>{campaign}</campaign_name>"
        "<image_urls>{image}</image_urls>"
        "<description>{description}</description>"
        "</item>"
    ).format(title=title, aff_code=aff_code, price=price,
             campaign=campaign, image=image, description=description)


def run_xml(body):
    xml = "<?xml version='1.0' encoding='UTF-8'?><items>" + body + "</items>"
    return fi.import_feed(io.BytesIO(xml.encode("utf-8")))


CSV_HEADER = "title,aff_code,price,campaign_name,image_urls,description"


def csv_row(title="Produs CSV", aff_code=AFF_CSV_1, price="99.90",
            campaign="magazin.example", image="https://img.example.com/p.jpg",
            description="Descriere"):
    vals = [title, aff_code, price, campaign, image, description]
    quoted = ['"%s"' % v.replace('"', '""') for v in vals]
    return ",".join(quoted) + "\n"


def run_csv(body):
    text = CSV_HEADER + "\n" + body
    return fi.import_feed(io.BytesIO(text.encode("utf-8")))


def run_csv_bom(body):
    text = CSV_HEADER + "\n" + body
    return fi.import_feed(io.BytesIO(text.encode("utf-8-sig")))

class XmlImportTest(unittest.TestCase):

    def test_valid_multiple_products(self):
        body = item_xml(title="Alfa") + item_xml(title="Beta", price="49.50")
        offers, report = run_xml(body)
        self.assertEqual(report["items_read"], 2)
        self.assertEqual(report["offers_accepted"], 2)
        self.assertEqual(report["offers_rejected"], 0)
        self.assertEqual(len(offers), 2)
        self.assertEqual(offers[0].title, "Alfa")
        self.assertIsNone(offers[0].currency)
        self.assertEqual(offers[0].source_format, "xml")
        self.assertIsNone(offers[0].source_updated_at)
        self.assertIsNotNone(offers[0].imported_at)
        self.assertEqual(offers[0].merchant, "Magazin Test")
        self.assertEqual(offers[0].merchant_slug, "magazin-test")
        self.assertTrue(offers[0].offer_id.startswith("off_"))
        self.assertEqual(offers[1].price, Decimal("49.50"))
        self.assertEqual(offers[0].images, ["https://img.example.com/p.jpg"])

    def test_missing_field(self):
        xml = (
            "<item><title>T</title><aff_code>{aff}</aff_code>"
            "<campaign_name>M</campaign_name>"
            "<image_urls>https://img.example.com/p.jpg</image_urls>"
            "<description>d</description></item>"
        ).format(aff=AFF_1)
        offers, report = run_xml(xml)
        self.assertEqual(report["offers_rejected"], 1)
        self.assertIn(fi.REASON_MISSING_PRICE, report["rejection_reasons"])
        self.assertEqual(len(offers), 0)

    def test_invalid_price(self):
        offers, report = run_xml(item_xml(price="abc"))
        self.assertEqual(report["offers_rejected"], 1)
        self.assertIn(fi.REASON_INVALID_PRICE, report["rejection_reasons"])

    def test_zero_and_negative_price(self):
        offers, report = run_xml(item_xml(price="0") + item_xml(price="-10"))
        self.assertEqual(report["items_read"], 2)
        self.assertEqual(report["offers_rejected"], 2)
        self.assertEqual(report["rejection_reasons"][fi.REASON_INVALID_PRICE], 2)

    def test_invalid_affiliate(self):
        offers, report = run_xml(item_xml(aff_code="https://example.com/redirect"))
        self.assertEqual(report["offers_rejected"], 1)
        self.assertIn(fi.REASON_INVALID_AFFILIATE, report["rejection_reasons"])

    def test_image_without_https(self):
        offers, report = run_xml(item_xml(image="http://img.example.com/p.jpg"))
        self.assertEqual(report["offers_rejected"], 1)
        self.assertIn(fi.REASON_INVALID_IMAGE, report["rejection_reasons"])

    def test_two_products_same_title(self):
        body = item_xml(title="Duplicat", aff_code=AFF_1) + item_xml(title="Duplicat", aff_code=AFF_2)
        offers, report = run_xml(body)
        self.assertEqual(report["offers_accepted"], 2)
        self.assertEqual(report["duplicates_detected"], 0)
        self.assertEqual(len(offers), 2)
        ids = [o.offer_id for o in offers]
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual(offers[0].title, offers[1].title)

    def test_html_encoded_description(self):
        desc = "&lt;p&gt;Text cu &lt;b&gt;bold&lt;/b&gt;&lt;/p&gt;"
        offers, report = run_xml(item_xml(description=desc))
        self.assertEqual(offers[0].description, "<p>Text cu <b>bold</b></p>")

    def test_malformed_xml(self):
        with self.assertRaises(fi.FeedImportError):
            fi.import_feed(io.BytesIO(b"<items><item></items>"))

    def test_empty_feed(self):
        offers, report = run_xml("")
        self.assertEqual(report["items_read"], 0)
        self.assertEqual(report["offers_accepted"], 0)
        self.assertEqual(report["offers_rejected"], 0)
        self.assertEqual(len(offers), 0)

    def test_offer_id_is_price_independent(self):
        offers1, _ = run_xml(item_xml(title="Stabil", aff_code=AFF_1, price="10.00"))
        offers2, _ = run_xml(item_xml(title="Stabil", aff_code=AFF_1, price="25.00"))
        self.assertEqual(offers1[0].offer_id, offers2[0].offer_id)
        self.assertEqual(offers1[0].price, Decimal("10.00"))
        self.assertEqual(offers2[0].price, Decimal("25.00"))

    def test_multiple_image_urls_deduped(self):
        offers, _ = run_xml(item_xml(
            image="http://img.example.com/bad.jpg https://img.example.com/good.jpg https://img.example.com/good.jpg"))
        self.assertEqual(offers[0].image_url, "https://img.example.com/good.jpg")
        self.assertEqual(offers[0].images, ["https://img.example.com/good.jpg"])

    def test_local_file_import_via_fixture(self):
        fixture = os.path.join(HERE, "fixtures", "sample_feed.xml")
        offers, report = fi.import_feed(fixture)
        self.assertEqual(report["source_format"], "xml")
        self.assertEqual(report["items_read"], 3)
        self.assertEqual(report["offers_accepted"], 2)
        self.assertEqual(report["offers_rejected"], 1)
        self.assertEqual(report["source"]["type"], "file")
        self.assertEqual(report["source"]["name"], "sample_feed.xml")

    def test_write_output_atomic(self):
        offers, report = run_xml(item_xml(title="Scris", price="10.50"))
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "catalog.json")
            catalog_path, report_path = fi.write_output(offers, report, out)
            self.assertTrue(os.path.exists(catalog_path))
            self.assertTrue(os.path.exists(report_path))
            with open(catalog_path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["count"], 1)
            self.assertEqual(data["offers"][0]["title"], "Scris")
            self.assertEqual(data["offers"][0]["currency"], None)
            self.assertEqual(data["offers"][0]["price"], "10.50")

class CsvImportTest(unittest.TestCase):

    def test_csv_valid(self):
        body = csv_row(title="Unu", price="12.34") + csv_row(title="Doi", price="5.6")
        offers, report = run_csv(body)
        self.assertEqual(report["items_read"], 2)
        self.assertEqual(report["offers_accepted"], 2)
        self.assertEqual(report["offers_rejected"], 0)
        self.assertEqual(len(offers), 2)
        self.assertEqual(offers[0].source_format, "csv")
        self.assertEqual(offers[0].merchant, "magazin.example")
        self.assertEqual(offers[0].merchant_slug, "magazin-example")
        self.assertEqual(offers[0].price, Decimal("12.34"))

    def test_csv_utf8_bom(self):
        offers, report = run_csv_bom(csv_row(title="Cu BOM"))
        self.assertEqual(report["offers_accepted"], 1)
        self.assertEqual(offers[0].title, "Cu BOM")

    def test_csv_quoted_fields_with_commas_and_quotes(self):
        offers, report = run_csv(csv_row(
            title="Produs Special",
            description='Descriere cu, virgula si "ghilimele".'))
        self.assertEqual(report["offers_accepted"], 1)
        self.assertEqual(offers[0].title, "Produs Special")
        self.assertEqual(offers[0].description, 'Descriere cu, virgula si "ghilimele".')

    def test_csv_prices_multiple_decimals(self):
        body = (csv_row(title="P1", price="1") + csv_row(title="P2", price="1.5") +
                csv_row(title="P3", price="1.23") + csv_row(title="P4", price="0.004"))
        offers, report = run_csv(body)
        self.assertEqual(report["offers_accepted"], 4)
        self.assertEqual([str(o.price) for o in offers], ["1", "1.5", "1.23", "0.004"])

    def test_csv_incomplete_row(self):
        body = '"Produs Incomplet","{aff}","9.99"'.format(aff=AFF_CSV_1)
        offers, report = run_csv(body)
        self.assertEqual(report["items_read"], 1)
        self.assertEqual(report["offers_rejected"], 1)
        self.assertIn(fi.REASON_INVALID_ROW, report["rejection_reasons"])

    def test_csv_invalid_price(self):
        offers, report = run_csv(csv_row(price="abc"))
        self.assertEqual(report["offers_rejected"], 1)
        self.assertIn(fi.REASON_INVALID_PRICE, report["rejection_reasons"])

    def test_csv_invalid_affiliate(self):
        offers, report = run_csv(csv_row(aff_code="https://example.com/x"))
        self.assertEqual(report["offers_rejected"], 1)
        self.assertIn(fi.REASON_INVALID_AFFILIATE, report["rejection_reasons"])

    def test_csv_invalid_image(self):
        offers, report = run_csv(csv_row(image="http://img.example.com/x.jpg"))
        self.assertEqual(report["offers_rejected"], 1)
        self.assertIn(fi.REASON_INVALID_IMAGE, report["rejection_reasons"])

    def test_csv_local_file_import_via_fixture(self):
        fixture = os.path.join(HERE, "fixtures", "sample_feed.csv")
        offers, report = fi.import_feed(fixture)
        self.assertEqual(report["source_format"], "csv")
        self.assertEqual(report["items_read"], 3)
        self.assertEqual(report["offers_accepted"], 2)
        self.assertEqual(report["offers_rejected"], 1)


    def test_csv_error_wrapped(self):
        # Un camp mai mare decat limita csv (128 KB) declanseaza csv.Error.
        big = "x" * (200 * 1024)
        csv_big = ('title,aff_code,price,campaign_name,image_urls,description\n'
                   '"a","b","1","c","d","' + big + '"\n')
        with self.assertRaises(fi.FeedImportError) as ctx:
            fi.import_feed(io.BytesIO(csv_big.encode("utf-8")))
        self.assertIn("parsarea CSV", str(ctx.exception))


class ModelTest(unittest.TestCase):

    def test_price_serialization_exact(self):
        cases = [("979.9", "979.9"), ("123.45", "123.45"), ("2907.0", "2907.0"), ("5.95", "5.95")]
        for raw, expected in cases:
            offers, _ = run_xml(item_xml(price=raw))
            self.assertEqual(offers[0].price, Decimal(raw))
            self.assertEqual(offers[0].to_dict()["price"], expected)

    def test_currency_null(self):
        ox, _ = run_xml(item_xml())
        oc, _ = run_csv(csv_row())
        self.assertIsNone(ox[0].currency)
        self.assertIsNone(oc[0].currency)

    def test_merchant_normalization(self):
        cases = {
            "answear.ro ": ("answear.ro", "answear-ro"),
            "aqualine.ro/": ("aqualine.ro", "aqualine-ro"),
            "librariadelfin.ro": ("librariadelfin.ro", "librariadelfin-ro"),
            "Magazin Test": ("Magazin Test", "magazin-test"),
        }
        for raw, expected in cases.items():
            self.assertEqual(fi.normalize_merchant(raw), expected)

    def test_source_format(self):
        ox, rx = run_xml(item_xml())
        oc, rc = run_csv(csv_row())
        self.assertEqual(ox[0].source_format, "xml")
        self.assertEqual(rx["source_format"], "xml")
        self.assertEqual(oc[0].source_format, "csv")
        self.assertEqual(rc["source_format"], "csv")

    def test_source_updated_at_and_imported_at(self):
        offers, report = run_xml(item_xml())
        self.assertIsNone(offers[0].source_updated_at)
        self.assertIsNotNone(offers[0].imported_at)
        self.assertIsNotNone(report["imported_at"])

    def test_perfect_duplicates_detected(self):
        offers, report = run_xml(item_xml() + item_xml())
        self.assertEqual(report["items_read"], 2)
        self.assertEqual(report["offers_accepted"], 1)
        self.assertEqual(report["duplicates_detected"], 1)
        self.assertEqual(len(offers), 1)

    def test_same_title_different_merchant_not_deduped(self):
        body = item_xml(title="Produs X", campaign="Magazin A") + item_xml(title="Produs X", campaign="Magazin B")
        offers, report = run_xml(body)
        self.assertEqual(report["offers_accepted"], 2)
        self.assertEqual(report["duplicates_detected"], 0)
        self.assertEqual(offers[0].merchant, "Magazin A")
        self.assertEqual(offers[1].merchant, "Magazin B")
        self.assertEqual(offers[0].offer_id != offers[1].offer_id, True)


    def test_detect_format(self):
        self.assertEqual(fi._detect_format(io.BytesIO(b"<items></items>")), "xml")
        self.assertEqual(fi._detect_format(io.BytesIO(b"title,aff_code\na,b")), "csv")
        self.assertEqual(fi._detect_format(io.BytesIO(b"\xef\xbb\xbf<items>")), "xml")


if __name__ == "__main__":
    unittest.main()