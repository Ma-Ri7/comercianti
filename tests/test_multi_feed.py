"""Teste pentru coordonatorul multi-feed (prototip local).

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
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(REPO_ROOT, "scripts")

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

_spec = importlib.util.spec_from_file_location("multi_feed", os.path.join(SCRIPTS, "multi_feed.py"))
mf = importlib.util.module_from_spec(_spec)
sys.modules["multi_feed"] = mf
_spec.loader.exec_module(mf)

AFF_1 = "https://event.2performant.com/events/click?adid=1&amp;unique=aaaaaaaaaaaaaaaa"
AFF_CSV = "https://event.2performant.com/events/click?adid=3&unique=cccccccccccccccc"

EXPECTED_FEEDS = {
    "answear": "answear.ro",
    "zappatos": "zappatos.ro",
    "inpuff": "inpuff.ro",
    "shopika": "shopika.ro",
    "gorgeaux": "gorgeaux.ro",
    "dyfashion": "dyfashion.ro",
    "zandra": "zandra.ro",
    "originals": "originals.ro",
}


def xml_item(title, price, merchant="magazin-a.example", image="https://img.example.com/a.jpg", aff=AFF_1):
    return ("<item><title>{t}</title><aff_code>{a}</aff_code><price>{p}</price>"
            "<campaign_name>{m}</campaign_name><image_urls>{i}</image_urls>"
            "<description>d</description></item>").format(t=title, a=aff, p=price, m=merchant, i=image)


def xml_body(*items):
    return "<?xml version='1.0'?><items>" + "".join(items) + "</items>"


CSV_HDR = "title,aff_code,price,campaign_name,image_urls,description"


def csv_row(title, price, merchant="magazin-b.example", image="https://img.example.com/b.jpg", aff=AFF_CSV):
    vals = [title, aff, price, merchant, image, "d"]
    return ",".join('"%s"' % str(v).replace('"', '""') for v in vals) + "\n"


def csv_body(*rows):
    return CSV_HDR + "\n" + "".join(rows)


def write(tmpdir, name, content):
    path = os.path.join(tmpdir, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    return path


def make_report(per_feed):
    return {
        "counts": {"read": 0, "accepted": 0, "exact_duplicates": 0,
                   "conflicts": 0, "stale_offers": 0, "total_publishable": 0},
        "feeds": {"active": [], "imported_ok": [], "failed": [], "stale": []},
        "per_feed": per_feed,
        "duration_seconds": 0.0,
    }


def summary_text(report, passed=False):
    buf = io.StringIO()
    with redirect_stdout(buf):
        mf._print_summary(report, passed)
    return buf.getvalue()


class MultiFeedTest(unittest.TestCase):

    def test_combine_xml_and_csv(self):
        with tempfile.TemporaryDirectory() as d:
            x = write(d, "a.xml", xml_body(xml_item("X1", "10.00"), xml_item("X2", "20.00")))
            c = write(d, "b.csv", csv_body(csv_row("Y1", "5.00")))
            config = {"feeds": [
                {"id": "fxml", "merchant": "magazin-a.example", "format": "xml", "source": "env://XML_URL", "enabled": True},
                {"id": "fcsv", "merchant": "magazin-b.example", "format": "csv", "source": "env://CSV_URL", "enabled": True},
            ]}
            env = {"XML_URL": x, "CSV_URL": c}
            catalog, report, passed = mf.run(config, os.path.join(d, "catalog.json"), env=env)
            self.assertTrue(passed)
            self.assertEqual(catalog["count"], 3)
            self.assertEqual(report["counts"]["total_publishable"], 3)
            self.assertEqual(sorted(catalog["merchants"]), ["magazin-a.example", "magazin-b.example"])
            self.assertEqual(len(report["feeds"]["imported_ok"]), 2)
            for o in catalog["offers"]:
                self.assertTrue(o["source_id"])
                self.assertTrue(o["record_id"].startswith("rec_"))
                self.assertIn(o["source_format"], ("xml", "csv"))
            ids = [o["record_id"] for o in catalog["offers"]]
            self.assertEqual(len(ids), len(set(ids)))

    def test_disable_feed(self):
        with tempfile.TemporaryDirectory() as d:
            x = write(d, "a.xml", xml_body(xml_item("X1", "10.00")))
            config = {"feeds": [
                {"id": "on", "merchant": "m1.example", "format": "xml", "source": "env://ON_URL", "enabled": True},
                {"id": "off", "merchant": "m2.example", "format": "xml", "source": "env://OFF_URL", "enabled": False},
            ]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"ON_URL": x, "OFF_URL": x})
            self.assertTrue(passed)
            self.assertEqual(report["feeds"]["active"], ["on"])
            self.assertEqual({o["source_id"] for o in catalog["offers"]}, {"on"})

    def test_required_feed_fails_first_run(self):
        with tempfile.TemporaryDirectory() as d:
            config = {"feeds": [
                {"id": "req", "merchant": "m1.example", "format": "xml", "source": "env://REQ_URL", "enabled": True, "required": True},
            ]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={})
            self.assertFalse(passed)
            self.assertFalse(report["validation"]["checks"]["no_required_failed"])
            self.assertEqual(report["counts"]["total_publishable"], 0)

    def test_failed_feed_keeps_stale(self):
        with tempfile.TemporaryDirectory() as d:
            x = write(d, "a.xml", xml_body(xml_item("X1", "10.00"), xml_item("X2", "20.00")))
            config = {"feeds": [
                {"id": "f", "merchant": "m1.example", "format": "xml", "source": "env://F_URL", "enabled": True},
            ]}
            out = os.path.join(d, "c.json")
            catalog1, report1, passed1 = mf.run(config, out, env={"F_URL": x})
            self.assertTrue(passed1)
            self.assertEqual(catalog1["count"], 2)
            catalog2, report2, passed2 = mf.run(config, out, env={}, previous_catalog=catalog1)
            self.assertTrue(passed2)
            self.assertEqual(report2["counts"]["stale_offers"], 2)
            self.assertEqual(report2["counts"]["total_publishable"], 2)
            self.assertIn("f", report2["feeds"]["stale"])
            self.assertTrue(all(o["stale"] for o in catalog2["offers"]))

    def test_conflict_same_offer_id_quarantined(self):
        with tempfile.TemporaryDirectory() as d:
            body = xml_body(
                xml_item("Distinct", "30.00"),
                xml_item("Dup", "10.00"),
                xml_item("Dup", "25.00"),
            )
            x = write(d, "conflict.xml", body)
            config = {"feeds": [
                {"id": "f", "merchant": "m1.example", "format": "xml", "source": "env://F_URL", "enabled": True},
            ]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"F_URL": x})
            self.assertTrue(passed)
            self.assertEqual(report["counts"]["conflicts"], 1)
            self.assertEqual(report["counts"]["total_publishable"], 1)
            self.assertEqual(len(catalog["quarantined_conflicts"]), 1)
            conflict = catalog["quarantined_conflicts"][0]
            self.assertEqual(conflict["reason"], "conflicting_price")
            self.assertEqual(conflict["variant_count"], 2)
            self.assertTrue(all(o["title"] != "Dup" for o in catalog["offers"]))

    def test_exact_dedup(self):
        rec1 = {
            "offer_id": "off_x", "fingerprint": "fp1", "record_id": "rec1",
            "source_id": "s", "price": "10.00", "title": "T",
            "image_url": "https://img.example.com/a.jpg", "description": "d",
        }
        rec2 = dict(rec1)
        public, conflicts, duplicates = mf._combine([rec1, rec2])
        self.assertEqual(duplicates, 1)
        self.assertEqual(len(public), 1)
        self.assertEqual(conflicts, [])

    def test_missing_env_var(self):
        with tempfile.TemporaryDirectory() as d:
            config = {"feeds": [
                {"id": "f", "merchant": "m.example", "format": "xml", "source": "env://NOPE", "enabled": True},
            ]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={})
            self.assertIn("f", report["feeds"]["failed"])
            pf = [e for e in report["per_feed"] if e["id"] == "f"][0]
            self.assertEqual(pf["status"], "failed")
            self.assertIn("NOPE", pf["error"])

    def test_no_private_urls_in_report(self):
        with tempfile.TemporaryDirectory() as d:
            x = write(d, "a.xml", xml_body(xml_item("X1", "10.00")))
            config = {"feeds": [
                {"id": "f", "merchant": "m.example", "format": "xml", "source": "env://F_URL", "enabled": True},
            ]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"F_URL": x})
            rep_str = json.dumps(report)
            self.assertNotIn("2performant.com", rep_str)
            self.assertNotIn("event.2performant", rep_str)
            self.assertNotIn(x, rep_str)

    def test_invalid_does_not_overwrite_previous(self):
        with tempfile.TemporaryDirectory() as d:
            x = write(d, "a.xml", xml_body(xml_item("X1", "10.00")))
            good = {"feeds": [{"id": "f", "merchant": "m.example", "format": "xml", "source": "env://F_URL", "enabled": True}]}
            bad = {"feeds": [{"id": "req", "merchant": "m2.example", "format": "xml", "source": "env://MISSING_URL", "enabled": True, "required": True}]}
            good_cfg = write(d, "good.json", json.dumps(good))
            bad_cfg = write(d, "bad.json", json.dumps(bad))
            out = os.path.join(d, "out.json")
            with mock.patch.dict(os.environ, {"F_URL": x}):
                self.assertEqual(mf.main(["--config", good_cfg, "--output", out]), 0)
            with open(out, encoding="utf-8") as fh:
                first = fh.read()
            self.assertEqual(mf.main(["--config", bad_cfg, "--output", out]), 1)
            with open(out, encoding="utf-8") as fh:
                second = fh.read()
            self.assertEqual(first, second)


    def _load_real_config(self):
        cfg_path = os.path.join(REPO_ROOT, "scripts", "feeds_config.json")
        with open(cfg_path, encoding="utf-8") as fh:
            return json.load(fh)

    def test_feeds_config_expected_structure(self):
        cfg = self._load_real_config()
        self.assertEqual(len(cfg["feeds"]), 8)
        ids = [f["id"] for f in cfg["feeds"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), set(EXPECTED_FEEDS))
        for feed in cfg["feeds"]:
            fid = feed["id"]
            self.assertEqual(feed.get("merchant"), EXPECTED_FEEDS[fid])
            self.assertEqual(feed.get("format"), "xml")
            self.assertEqual(feed.get("source"), "env://%s_FEED_URL" % fid.upper())
            self.assertTrue(feed.get("enabled"), "feed %s nu este enabled" % fid)
            if fid == "answear":
                self.assertTrue(feed.get("required"), "feed answear trebuie required")
            else:
                self.assertFalse(feed.get("required"), "feed %s trebuie optional" % fid)

    def test_all_eight_feeds_import_with_env_paths(self):
        cfg = self._load_real_config()
        with tempfile.TemporaryDirectory() as d:
            env = {}
            for fid, merchant in EXPECTED_FEEDS.items():
                item = xml_item("Produs %s" % fid, "10.00", merchant=merchant,
                                image="https://img.example.com/%s.jpg" % fid)
                env["%s_FEED_URL" % fid.upper()] = write(d, "%s.xml" % fid, xml_body(item))
            catalog, report, passed = mf.run(cfg, os.path.join(d, "catalog.json"), env=env)
        self.assertTrue(passed)
        self.assertEqual(len(report["feeds"]["imported_ok"]), 8)
        self.assertEqual(report["feeds"]["failed"], [])
        self.assertEqual(catalog["count"], 8)
        by_source = {o["source_id"]: o for o in catalog["offers"]}
        self.assertEqual(set(by_source), set(EXPECTED_FEEDS))
        self.assertEqual({o["merchant"] for o in catalog["offers"]},
                         set(EXPECTED_FEEDS.values()))
        for fid, merchant in EXPECTED_FEEDS.items():
            offer = by_source[fid]
            self.assertEqual(offer["merchant"], merchant)
            self.assertEqual(offer["title"], "Produs %s" % fid)
            self.assertEqual(offer["source_format"], "xml")

    def test_optional_feed_failure_keeps_validation_passing(self):
        cfg = self._load_real_config()
        with tempfile.TemporaryDirectory() as d:
            answ = xml_item("Produs Answear", "19.90", merchant="answear.ro")
            answ_path = write(d, "answear.xml", xml_body(answ))
            catalog, report, passed = mf.run(cfg, os.path.join(d, "catalog.json"),
                                             env={"ANSWEAR_FEED_URL": answ_path})
        self.assertTrue(passed)
        self.assertEqual(report["feeds"]["imported_ok"], ["answear"])
        self.assertEqual(set(report["feeds"]["failed"]),
                         set(EXPECTED_FEEDS) - {"answear"})
        self.assertEqual(catalog["count"], 1)
        self.assertTrue(report["validation"]["checks"]["no_required_failed"])

    def test_answear_required_feed_missing_fails_validation(self):
        cfg = self._load_real_config()
        with tempfile.TemporaryDirectory() as d:
            env = {}
            for fid, merchant in EXPECTED_FEEDS.items():
                if fid == "answear":
                    continue
                item = xml_item("Produs %s" % fid, "10.00", merchant=merchant,
                                image="https://img.example.com/%s.jpg" % fid)
                env["%s_FEED_URL" % fid.upper()] = write(d, "%s.xml" % fid, xml_body(item))
            catalog, report, passed = mf.run(cfg, os.path.join(d, "catalog.json"), env=env)
        self.assertFalse(passed)
        self.assertIn("answear", report["feeds"]["failed"])
        self.assertFalse(report["validation"]["checks"]["no_required_failed"])

    def test_required_feed_missing_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            config = {"feeds": [
                {"id": "req", "merchant": "m.example", "format": "xml",
                 "source": "env://MISSING_SECRET", "enabled": True, "required": True},
            ]}
            cfg_path = write(d, "cfg.json", json.dumps(config))
            out = os.path.join(d, "out.json")
            with mock.patch.dict(os.environ, {"MISSING_SECRET": ""}):
                rc = mf.main(["--config", cfg_path, "--output", out])
            self.assertEqual(rc, 1)


    def test_summary_shows_http_403(self):
        report = make_report([{"id": "answear", "status": "failed",
                               "error": "descarcare esuata (HTTP 403)"}])
        out = summary_text(report, False)
        self.assertIn("Detalii esec", out)
        self.assertIn("answear", out)
        self.assertIn("HTTP 403", out)

    def test_summary_shows_missing_env(self):
        report = make_report([{"id": "answear", "status": "failed",
                               "error": "variabila de mediu lipsa: ANSWEAR_FEED_URL"}])
        out = summary_text(report, False)
        self.assertIn("Detalii esec", out)
        self.assertIn("answear", out)
        self.assertIn("variabila de mediu lipsa", out)

    def test_summary_shows_network_error(self):
        report = make_report([{"id": "answear", "status": "failed",
                               "error": "descarcare esuata (eroare de retea)"}])
        out = summary_text(report, False)
        self.assertIn("Detalii esec", out)
        self.assertIn("eroare de retea", out)

    def test_summary_feed_without_message(self):
        report = make_report([{"id": "x", "status": "failed", "error": None}])
        out = summary_text(report, False)
        self.assertIn("Detalii esec", out)
        self.assertIn("necunoscut", out)

    def test_summary_no_secret_leak(self):
        PRIVATE_URL = "https://privat.example.com/feed.xml"
        TOKEN = "SUPER-SECRET-TOKEN-123"
        with tempfile.TemporaryDirectory() as d:
            config = {"feeds": [
                {"id": "f", "merchant": "m.example", "format": "xml",
                 "source": "env://FEED_URL", "enabled": True, "required": False},
            ]}
            with mock.patch.object(mf.fi, "import_feed",
                                   side_effect=mf.fi.FeedImportError("descarcare esuata (HTTP 403)")):
                catalog, report, passed = mf.run(
                    config, os.path.join(d, "c.json"),
                    env={"FEED_URL": PRIVATE_URL + "?token=" + TOKEN})
            out = summary_text(report, passed)
            self.assertNotIn(PRIVATE_URL, out)
            self.assertNotIn(TOKEN, out)
            self.assertIn("HTTP 403", out)


    def test_rejection_reasons_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            body = xml_body(
                xml_item("X1", "10.00", aff="https://example.com/bad1"),
                xml_item("X2", "20.00", aff="https://example.com/bad2"),
            )
            x = write(d, "bad.xml", body)
            config = {"feeds": [{"id": "f", "merchant": "m.example", "format": "xml",
                                 "source": "env://F_URL", "enabled": True, "required": False}]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"F_URL": x})
            pf = report["per_feed"][0]
            self.assertEqual(pf["status"], "failed")
            self.assertEqual(pf["rejection_reasons"], {"invalid_affiliate_url": 2})

    def test_summary_aggregated_reasons_no_leak(self):
        TOKEN = "SUPERSECRET"
        with tempfile.TemporaryDirectory() as d:
            body = xml_body(
                xml_item("X1", "10.00", aff="https://example.com/bad?t=" + TOKEN),
                xml_item("X2", "20.00", aff="https://example.com/other?t=" + TOKEN),
            )
            x = write(d, "bad.xml", body)
            config = {"feeds": [{"id": "f", "merchant": "m.example", "format": "xml",
                                 "source": "env://F_URL", "enabled": True, "required": False}]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"F_URL": x})
            out = summary_text(report, passed)
            self.assertIn("invalid_affiliate_url x2", out)
            self.assertNotIn(TOKEN, out)
            self.assertNotIn("example.com", out)

    def test_summary_hides_unknown_reasons(self):
        with tempfile.TemporaryDirectory() as d:
            bad = ("<item><title>NoPrice</title><aff_code>{aff}</aff_code>"
                   "<campaign_name>m.example</campaign_name>"
                   "<image_urls>https://img.example.com/x.jpg</image_urls>"
                   "<description>d</description></item>").format(aff=AFF_1)
            x = write(d, "bad.xml", xml_body(bad))
            config = {"feeds": [{"id": "f", "merchant": "m.example", "format": "xml",
                                 "source": "env://F_URL", "enabled": True, "required": False}]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"F_URL": x})
            out = summary_text(report, passed)
            self.assertNotIn("missing_price", out)
            self.assertIn("prag per feed neatins", out)


    def test_feed_auto_detect_csv(self):
        with tempfile.TemporaryDirectory() as d:
            c = write(d, "a.csv", csv_body(csv_row("X1", "10.00")))
            config = {"feeds": [{"id": "f", "merchant": "m.example",
                                 "source": "env://F_URL", "enabled": True, "required": False}]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"F_URL": c})
            self.assertTrue(passed)
            self.assertEqual(catalog["offers"][0]["source_format"], "csv")

    def test_feed_auto_detect_xml(self):
        with tempfile.TemporaryDirectory() as d:
            x = write(d, "a.xml", xml_body(xml_item("X1", "10.00")))
            config = {"feeds": [{"id": "f", "merchant": "m.example",
                                 "source": "env://F_URL", "enabled": True, "required": False}]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"F_URL": x})
            self.assertTrue(passed)
            self.assertEqual(catalog["offers"][0]["source_format"], "xml")

    def test_feed_format_null_auto_detects(self):
        with tempfile.TemporaryDirectory() as d:
            x = write(d, "a.xml", xml_body(xml_item("X1", "10.00")))
            config = {"feeds": [{"id": "f", "merchant": "m.example", "format": None,
                                 "source": "env://F_URL", "enabled": True, "required": False}]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"F_URL": x})
            self.assertTrue(passed)
            self.assertEqual(catalog["offers"][0]["source_format"], "xml")

    def test_feed_explicit_format_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            x = write(d, "a.xml", xml_body(xml_item("X1", "10.00")))
            config = {"feeds": [{"id": "f", "merchant": "m.example", "format": "xml",
                                 "source": "env://F_URL", "enabled": True, "required": False}]}
            catalog, report, passed = mf.run(config, os.path.join(d, "c.json"), env={"F_URL": x})
            self.assertTrue(passed)
            self.assertEqual(catalog["offers"][0]["source_format"], "xml")


    def test_answear_xml_config_parses_six_fields_and_formats(self):
        with tempfile.TemporaryDirectory() as d:
            answ = ("<item><title>Produs Answear</title>"
                    "<aff_code>{aff}</aff_code>"
                    "<price>19.90</price>"
                    "<campaign_name>answear.ro</campaign_name>"
                    "<image_urls>https://img.example.com/answ.jpg</image_urls>"
                    "<description>Descriere Answear</description></item>").format(aff=AFF_1)
            answ_path = write(d, "answear.xml", xml_body(answ))

            cfg_path = os.path.join(REPO_ROOT, "scripts", "feeds_config.json")
            with open(cfg_path, encoding="utf-8") as fh:
                config = json.load(fh)

            formats = {f["id"]: f.get("format") for f in config["feeds"]}
            self.assertEqual(set(formats), set(EXPECTED_FEEDS))
            self.assertEqual(set(formats.values()), {"xml"})

            env = {
                "ANSWEAR_FEED_URL": answ_path,
            }
            catalog, report, passed = mf.run(config, os.path.join(d, "catalog.json"), env=env)
            self.assertTrue(passed)
            self.assertEqual(len(report["feeds"]["imported_ok"]), 1)

            by_source = {o["source_id"]: o for o in catalog["offers"]}
            answ_offer = by_source["answear"]
            self.assertEqual(answ_offer["source_format"], "xml")
            self.assertEqual(answ_offer["title"], "Produs Answear")
            self.assertEqual(answ_offer["price"], "19.90")
            self.assertEqual(answ_offer["affiliate_url"], AFF_1.replace("&amp;", "&"))
            self.assertEqual(answ_offer["merchant"], "answear.ro")
            self.assertEqual(answ_offer["image_url"], "https://img.example.com/answ.jpg")
            self.assertEqual(answ_offer["images"], ["https://img.example.com/answ.jpg"])
            self.assertEqual(answ_offer["description"], "Descriere Answear")


if __name__ == "__main__":
    unittest.main()