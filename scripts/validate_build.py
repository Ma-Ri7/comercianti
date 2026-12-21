#!/usr/bin/env python3
"""Validarea constructiei catalogului/indexului (gate pentru CI, E1).

Verifica, fara a accesa feeduri private, ca artefactele generate sunt coerente:
indexul e o lista ne-goala, numarul de oferte corespunde raportului generatorului
si catalogului, iar validarea multi-feed a trecut. Nu implementeaza (inca)
detectia scaderilor sau verificarea pragurilor avansate (raman pentru E3).

Iesire: 0 (valid) sau 1 (invalid).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional, Tuple


def _read_json(path: str) -> Tuple[Optional[object], Optional[str]]:
    if not os.path.exists(path):
        return None, "nu exista"
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh), None
    except (ValueError, OSError) as exc:
        return None, "JSON invalid: %s" % exc


def check(catalog_path: str, catalog_report_path: str,
          index_path: str, index_report_path: str) -> Tuple[bool, List[str], Dict]:
    """Returneaza (ok, erori, sumar). Testabil fara SystemExit."""
    errors: List[str] = []
    summary: Dict = {}

    index, err = _read_json(index_path)
    if err:
        errors.append("index: %s" % err)
    elif not isinstance(index, list):
        errors.append("index: nu este o lista JSON")
    elif len(index) == 0:
        errors.append("index: lista este goala")
    else:
        summary["index_offers"] = len(index)

    index_report, err = _read_json(index_report_path)
    if err:
        errors.append("raport index: %s" % err)
    else:
        accepted = index_report.get("accepted")
        if isinstance(index, list) and accepted != len(index):
            errors.append("index(%d) != raport accepted(%r)" % (len(index), accepted))
        summary["index_rejected"] = index_report.get("rejected", 0)

    catalog, err = _read_json(catalog_path)
    if err:
        errors.append("catalog: %s" % err)
    elif not isinstance(catalog, dict) or not isinstance(catalog.get("offers"), list):
        errors.append("catalog: structura invalida")
    else:
        summary["catalog_count"] = catalog.get("count")
        if isinstance(index, list) and catalog.get("count") != len(index):
            errors.append("catalog count(%r) != index(%d)" % (catalog.get("count"), len(index)))

    catalog_report, err = _read_json(catalog_report_path)
    if err:
        errors.append("raport catalog: %s" % err)
    else:
        if not catalog_report.get("validation", {}).get("passed"):
            errors.append("validarea multi-feed a esuat")
        feeds = catalog_report.get("feeds", {})
        summary["feeds_ok"] = len(feeds.get("imported_ok", []))
        summary["feeds_failed"] = len(feeds.get("failed", []))
        summary["feeds_stale"] = len(feeds.get("stale", []))
        per_feed = []
        for f in catalog_report.get("per_feed", []):
            per_feed.append({
                "id": f.get("id"),
                "accepted": f.get("accepted", 0),
                "rejected": f.get("read", 0) - f.get("accepted", 0),
            })
        summary["per_feed"] = per_feed

    return (not errors), errors, summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Valideaza constructia catalogului/indexului.")
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--catalog-report", required=True)
    parser.add_argument("--index", required=True)
    parser.add_argument("--index-report", required=True)
    args = parser.parse_args(argv)

    ok, errors, summary = check(
        args.catalog, args.catalog_report, args.index, args.index_report)

    for e in errors:
        print("EROARE: %s" % e, file=sys.stderr)

    if not ok:
        print("VALIDARE ESUATA", file=sys.stderr)
        return 1

    print("VALIDARE OK")
    print("  oferte in index:   %s" % summary.get("index_offers"))
    print("  catalog count:     %s" % summary.get("catalog_count"))
    print("  respinse (generator): %s" % summary.get("index_rejected"))
    print("  feeduri OK/esuate/stale: %s/%s/%s" % (
        summary.get("feeds_ok"), summary.get("feeds_failed"), summary.get("feeds_stale")))
    for f in summary.get("per_feed", []):
        print("  - %s: acceptate %s / respinse %s" % (
            f.get("id"), f.get("accepted"), f.get("rejected")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
