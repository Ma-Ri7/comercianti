#!/usr/bin/env python3
"""Generatorul indexului compact pentru motorul de cautare (prototip local).

Citeste catalogul multi-feed (PROD-009), valideaza ofertele si genereaza un
index JSON minim (fara descrieri, fingerprint-uri sau metadate), potrivit
pentru cautare/filtrare/sortare in browser.

Rulare:
    python3 scripts/build_search_index.py \
        --catalog tmp/multi_feed/catalog.json \
        --output data/search-index.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_SCRIPT_DIR)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import feed_importer as fi  # reutilizam validarea linkului afiliat

DEFAULT_CATALOG = os.path.join(_REPO_ROOT, "tmp", "multi_feed", "catalog.json")
DEFAULT_OUTPUT = os.path.join(_REPO_ROOT, "data", "search-index.json")
DEFAULT_REPORT = os.path.join(_REPO_ROOT, "data", "search-index.report.json")

INDEX_FIELDS = (
    "record_id", "title", "title_norm", "price", "price_num", "currency",
    "merchant", "merchant_slug", "image_url", "affiliate_url", "stale",
)


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_title(title: str) -> str:
    """lowercase + eliminarea diacriticelor + spatii multiple -> un spatiu."""
    if title is None:
        return ""
    s = unicodedata.normalize("NFKD", str(title))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _is_https(raw) -> bool:
    if not isinstance(raw, str) or not raw:
        return False
    p = urlparse(raw)
    return p.scheme == "https" and bool(p.netloc)


def _is_valid_affiliate(raw) -> bool:
    url, _reason = fi.validate_affiliate_url(raw)
    return url is not None


def _parse_price(raw) -> Tuple[Optional[Decimal], bool]:
    """Returneaza (Decimal | None, is_valid)."""
    if not isinstance(raw, str) or not raw:
        return None, False
    try:
        d = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None, False
    if not d.is_finite() or d <= 0:
        return None, False
    return d, True


def load_catalog(path: str) -> Dict:
    if not os.path.exists(path):
        raise FileNotFoundError("catalogul lipseste: %s" % path)
    with open(path, encoding="utf-8") as fh:
        catalog = json.load(fh)
    if not isinstance(catalog, dict) or not isinstance(catalog.get("offers"), list):
        raise ValueError("structura catalogului este invalida")
    return catalog


def build_index(catalog_path: str) -> Tuple[List[Dict], Dict]:
    """Construieste indexul. Ridica eroare la catalog lipsa/invalid.

    Returneaza (index, report). Nu scrie fisiere.
    """
    catalog = load_catalog(catalog_path)
    report = {
        "generated_at": _utcnow_iso(),
        "processed": 0,
        "accepted": 0,
        "rejected": 0,
        "rejection_reasons": {},
    }
    index: List[Dict] = []
    seen_ids = set()

    for offer in catalog["offers"]:
        if not isinstance(offer, dict):
            offer = {}
        report["processed"] += 1
        reasons: List[str] = []

        record_id = offer.get("record_id")
        if not isinstance(record_id, str) or not record_id:
            reasons.append("missing_record_id")
        elif record_id in seen_ids:
            reasons.append("duplicate_record_id")
        else:
            seen_ids.add(record_id)

        title = offer.get("title")
        title_text = str(title).strip() if title else ""
        title_norm = normalize_title(title_text)
        if not title_text or not title_norm:
            reasons.append("missing_title")

        price = offer.get("price")
        price_num = None
        _, price_ok = _parse_price(price)
        if not price_ok:
            reasons.append("invalid_price")
        else:
            price_num = float(Decimal(price))

        image_url = offer.get("image_url")
        if not _is_https(image_url):
            reasons.append("invalid_image")

        affiliate_url = offer.get("affiliate_url")
        if not _is_valid_affiliate(affiliate_url):
            reasons.append("invalid_affiliate")

        if reasons:
            report["rejected"] += 1
            for r in reasons:
                report["rejection_reasons"][r] = report["rejection_reasons"].get(r, 0) + 1
            continue

        index.append({
            "record_id": record_id,
            "title": title_text,
            "title_norm": title_norm,
            "price": price,
            "price_num": price_num,
            "currency": offer.get("currency"),
            "merchant": offer.get("merchant"),
            "merchant_slug": offer.get("merchant_slug"),
            "image_url": image_url,
            "affiliate_url": affiliate_url,
            "stale": bool(offer.get("stale", False)),
        })
        report["accepted"] += 1

    return index, report

def _atomic_write(path: str, obj) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _print_summary(report: Dict, output_path: str, report_path: str) -> None:
    print("Oferte procesate: %d" % report["processed"])
    print("Acceptate:        %d" % report["accepted"])
    print("Respinse:         %d" % report["rejected"])
    if report["rejection_reasons"]:
        print("Motive respingere:")
        for reason, count in sorted(report["rejection_reasons"].items()):
            print("  - %s: %d" % (reason, count))
    print("Index:            %s" % output_path)
    print("Raport:           %s" % report_path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Generatorul indexului de cautare.")
    parser.add_argument("--catalog", default=DEFAULT_CATALOG, help="Calea catalogului multi-feed.")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="Calea indexului JSON de iesire.")
    parser.add_argument("--report", default=DEFAULT_REPORT, help="Calea raportului de construire.")
    args = parser.parse_args(argv)

    try:
        index, report = build_index(args.catalog)
    except (FileNotFoundError, ValueError) as exc:
        print("Eroare generare index: %s" % exc, file=sys.stderr)
        return 1

    _atomic_write(args.output, index)
    _atomic_write(args.report, report)
    _print_summary(report, args.output, args.report)
    return 0


if __name__ == "__main__":
    sys.exit(main())