"""Teste pentru validarea constructiei (scripts/validate_build.py)."""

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

_spec = importlib.util.spec_from_file_location("validate_build", os.path.join(SCRIPTS, "validate_build.py"))
v = importlib.util.module_from_spec(_spec)
sys.modules["validate_build"] = v
_spec.loader.exec_module(v)


def write(tmpdir, name, obj):
    path = os.path.join(tmpdir, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh)
    return path


class ValidateBuildTest(unittest.TestCase):

    def _paths(self, d, index=None, index_report=None, catalog=None, catalog_report=None):
        return (
            catalog if catalog is not None else os.path.join(d, "catalog.json"),
            catalog_report if catalog_report is not None else os.path.join(d, "catalog.report.json"),
            index if index is not None else os.path.join(d, "index.json"),
            index_report if index_report is not None else os.path.join(d, "index.report.json"),
        )

    def test_valid(self):
        with tempfile.TemporaryDirectory() as d:
            idx = write(d, "index.json", [{"record_id": "r1"}])
            irep = write(d, "index.report.json", {"accepted": 1, "rejected": 0, "processed": 1})
            cat = write(d, "catalog.json", {"count": 1, "offers": [{"record_id": "r1"}]})
            crep = write(d, "catalog.report.json", {
                "validation": {"passed": True},
                "feeds": {"imported_ok": ["f"], "failed": [], "stale": []},
                "per_feed": [{"id": "f", "read": 1, "accepted": 1}],
            })
            ok, errors, summary = v.check(*self._paths(d, idx, irep, cat, crep))
            self.assertTrue(ok, errors)
            self.assertEqual(summary["index_offers"], 1)

    def test_count_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            idx = write(d, "index.json", [{"record_id": "r1"}, {"record_id": "r2"}])
            irep = write(d, "index.report.json", {"accepted": 99, "rejected": 0})
            cat = write(d, "catalog.json", {"count": 2, "offers": [{}, {}]})
            crep = write(d, "catalog.report.json", {"validation": {"passed": True}, "feeds": {}, "per_feed": []})
            ok, errors, _ = v.check(*self._paths(d, idx, irep, cat, crep))
            self.assertFalse(ok)
            self.assertTrue(any("index" in e for e in errors))

    def test_empty_index(self):
        with tempfile.TemporaryDirectory() as d:
            idx = write(d, "index.json", [])
            irep = write(d, "index.report.json", {"accepted": 0, "rejected": 0})
            cat = write(d, "catalog.json", {"count": 0, "offers": []})
            crep = write(d, "catalog.report.json", {"validation": {"passed": True}, "feeds": {}, "per_feed": []})
            ok, errors, _ = v.check(*self._paths(d, idx, irep, cat, crep))
            self.assertFalse(ok)
            self.assertTrue(any("goala" in e for e in errors))

    def test_missing_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            idx = write(d, "index.json", [{"record_id": "r1"}])
            irep = write(d, "index.report.json", {"accepted": 1, "rejected": 0})
            crep = write(d, "catalog.report.json", {"validation": {"passed": True}, "feeds": {}, "per_feed": []})
            ok, errors, _ = v.check(*self._paths(d, idx, irep, None, crep))
            self.assertFalse(ok)
            self.assertTrue(any("catalog" in e for e in errors))

    def test_validation_failed(self):
        with tempfile.TemporaryDirectory() as d:
            idx = write(d, "index.json", [{"record_id": "r1"}])
            irep = write(d, "index.report.json", {"accepted": 1, "rejected": 0})
            cat = write(d, "catalog.json", {"count": 1, "offers": [{"record_id": "r1"}]})
            crep = write(d, "catalog.report.json", {"validation": {"passed": False}, "feeds": {}, "per_feed": []})
            ok, errors, _ = v.check(*self._paths(d, idx, irep, cat, crep))
            self.assertFalse(ok)
            self.assertTrue(any("multi-feed" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
