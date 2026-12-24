#!/usr/bin/env python3
"""Validare si comparare index de cautare (fara commit/push).
Nu executa operatii Git. Publicarea este controlata de workflow-ul CI.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import feed_importer as fi  # reutilizam validatorul de link afiliat

# Schema exacta a indexului compact (9 campuri).
INDEX_FIELDS = (
    "record_id",
    "title",
    "price",
    "price_num",
    "currency",
    "merchant",
    "image_url",
    "affiliate_url",
    "stale",
)


def _read_json(path: str) -> Tuple[Optional[object], Optional[str]]:
    if not os.path.exists(path):
        return None, "fisier lipseste: %s" % path
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh), None
    except (ValueError, OSError) as exc:
        return None, "JSON invalid: %s" % exc


def _is_https(raw) -> bool:
    if not isinstance(raw, str) or not raw:
        return False
    p = urlparse(raw)
    return p.scheme == "https" and bool(p.netloc)


def _valid_record_id(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _valid_offer(offer) -> List[str]:
    """Returneaza lista de motive de respingere pentru o oferta."""
    reasons: List[str] = []
    if not isinstance(offer, dict):
        return ["not_object"]

    keys = set(offer.keys())
    expected = set(INDEX_FIELDS)
    if keys != expected:
        missing = expected - keys
        extra = keys - expected
        if missing:
            reasons.append("missing_fields:%s" % ",".join(sorted(missing)))
        if extra:
            reasons.append("extra_fields:%s" % ",".join(sorted(extra)))
        return reasons

    if not _valid_record_id(offer.get("record_id")):
        reasons.append("invalid_record_id")

    title = offer.get("title")
    if not isinstance(title, str) or not title.strip():
        reasons.append("invalid_title")

    price = offer.get("price")
    if not isinstance(price, str) or not price:
        reasons.append("invalid_price")
    else:
        try:
            d = Decimal(price)
            if not d.is_finite() or d <= 0:
                reasons.append("invalid_price")
        except (InvalidOperation, ValueError):
            reasons.append("invalid_price")

    price_num = offer.get("price_num")
    if isinstance(price_num, bool) or not isinstance(price_num, (int, float)):
        reasons.append("invalid_price_num")
    elif price_num <= 0:
        reasons.append("invalid_price_num")

    currency = offer.get("currency")
    if currency is not None and not isinstance(currency, str):
        reasons.append("invalid_currency")

    merchant = offer.get("merchant")
    if not isinstance(merchant, str) or not merchant.strip():
        reasons.append("invalid_merchant")

    if not _is_https(offer.get("image_url")):
        reasons.append("invalid_image")

    affiliate = offer.get("affiliate_url")
    if not isinstance(affiliate, str) or not affiliate:
        reasons.append("invalid_affiliate")
    else:
        url, _reason = fi.validate_affiliate_url(affiliate)
        if url is None:
            reasons.append("invalid_affiliate")

    # Corelatie price <-> price_num (aceeasi valoare, fara rotunjiri).
    if price is not None and isinstance(price, str) and \
            not isinstance(price_num, bool) and isinstance(price_num, (int, float)):
        try:
            if Decimal(str(price_num)) != Decimal(price):
                reasons.append("price_price_num_mismatch")
        except (InvalidOperation, ValueError):
            reasons.append("price_price_num_mismatch")

    if not isinstance(offer.get("stale"), bool):
        reasons.append("invalid_stale")

    return reasons

def validate_index(index_path, index_report_path, catalog_report_path):
    """Valideaza indexul si rapoartele. Returneaza (ok, errors, index)."""
    errors: List[str] = []
    index: Optional[List] = None

    # 1. Raport catalog: validation.passed = True si zero feeduri esuate.
    catalog_report, err = _read_json(catalog_report_path)
    if err:
        errors.append("raport catalog: %s" % err)
    elif not isinstance(catalog_report, dict):
        errors.append("raport catalog: structura invalida")
    elif not catalog_report.get("validation", {}).get("passed"):
        errors.append("validarea multi-feed a esuat (validation.passed = False)")
        feeds = catalog_report.get("feeds", {})
        failed = feeds.get("failed", []) if isinstance(feeds, dict) else []
        if failed:
            errors.append("feeduri esuate: %s" % ", ".join(str(f) for f in failed))
    else:
        feeds = catalog_report.get("feeds", {})
        if not isinstance(feeds, dict):
            errors.append("raport catalog: structura invalida (feeds)")
        else:
            failed = feeds.get("failed", [])
            if failed:
                errors.append("feeduri esuate: %s" % ", ".join(str(f) for f in failed))

    # 2. Raport index: accepted == len(index) si rejected == 0.
    index_report, err = _read_json(index_report_path)
    if err:
        errors.append("raport index: %s" % err)
    elif not isinstance(index_report, dict):
        errors.append("raport index: structura invalida")
    else:
        accepted = index_report.get("accepted")
        rejected = index_report.get("rejected", 0)
        if not isinstance(accepted, int) or not isinstance(rejected, int):
            errors.append("raport index: campuri invalide")
        elif rejected != 0:
            errors.append("raport index: %d oferte respinse" % rejected)

    # 3. Index: lista ne-goala.
    index_data, err = _read_json(index_path)
    if err:
        errors.append("index: %s" % err)
    elif not isinstance(index_data, list):
        errors.append("index: nu este o lista JSON")
    elif len(index_data) == 0:
        errors.append("index: lista este goala")
    else:
        index = index_data

    # 4. Schema si tipuri per oferta + unicitate record_id.
    if index is not None:
        seen_ids = set()
        for i, offer in enumerate(index):
            reasons = _valid_offer(offer)
            for r in reasons:
                errors.append("index[%d]: %s" % (i, r))
            if isinstance(offer, dict):
                rid = offer.get("record_id")
                if _valid_record_id(rid):
                    if rid in seen_ids:
                        errors.append("index[%d]: record_id duplicat" % i)
                    seen_ids.add(rid)

    # 5. Consumul intre raportul indexului si lungimea indexului.
    if index is not None and isinstance(index_report, dict):
        accepted = index_report.get("accepted")
        if isinstance(accepted, int) and accepted != len(index):
            errors.append("index(%d) != raport accepted(%d)" % (len(index), accepted))

    return (not errors), errors, index


def compute_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _validate_previous_index(previous_path):
    """Valideaza fisierul anterior ca index JSON valid. Ridica ValueError/OSError."""
    if not os.path.exists(previous_path):
        raise ValueError("fisierul anterior indicat nu exista: %s" % previous_path)
    try:
        with open(previous_path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise OSError("fisierul anterior nu poate fi citit: %s" % exc)
    if not raw.strip():
        raise ValueError("fisierul anterior este gol")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("fisierul anterior are JSON invalid: %s" % exc)
    if not isinstance(data, list):
        raise ValueError("fisierul anterior nu este o lista JSON valida")
    if len(data) == 0:
        raise ValueError("fisierul anterior este o lista goala")
    return data


def compare_index(index_path, previous_path):
    """Compara SHA-256 dupa validarea indexului anterior.

    Returneaza (identical, new_hash, old_hash|None). Ridica OSError/ValueError
    pentru un fisier anterior explicit invalid/inaccesibil.
    """
    new_hash = compute_sha256(index_path)
    if not previous_path:
        return False, new_hash, None
    _validate_previous_index(previous_path)
    old_hash = compute_sha256(previous_path)
    return new_hash == old_hash, new_hash, old_hash


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Valideaza si compara indexul.")
    parser.add_argument("--index", required=True)
    parser.add_argument("--index-report", required=True)
    parser.add_argument("--catalog-report", required=True)
    parser.add_argument("--previous", default=None)
    args = parser.parse_args(argv)

    ok, errors, index = validate_index(
        args.index, args.index_report, args.catalog_report)

    if not ok:
        for e in errors:
            print("EROARE: %s" % e, file=sys.stderr)
        print("VALIDARE INDEX: ESUATA", file=sys.stderr)
        return 1

    try:
        identical, new_hash, old_hash = compare_index(args.index, args.previous)
    except (OSError, ValueError) as exc:
        print("EROARE: %s" % exc, file=sys.stderr)
        return 1

    print("Index valid: %d oferte" % len(index))
    print("SHA-256 nou: %s" % new_hash)
    if old_hash:
        print("SHA-256 vechi: %s" % old_hash)

    if identical:
        print("Index neschimbat - nu este necesara publicare.")
        return 0

    if not args.previous:
        print("Index nou - pregatit pentru publicare (prima publicare).")
    else:
        print("Index modificat - pregatit pentru publicare.")
    return 0


if __name__ == "__main__":
    sys.exit(main())