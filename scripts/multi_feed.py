#!/usr/bin/env python3
"""Coordonator local multi-feed 2Performant (prototip).

Importa mai multe feeduri XML/CSV secvential, adauga provenienta, deduplica
duplicatele exacte, detecteaza conflictele si genereaza un catalog comun plus
un raport global. Nu publica un catalog incomplet si nu suprascrie catalogul
anterior valid atunci cand validarea esueaza.

Rulare:
    python3 scripts/multi_feed.py --config scripts/feeds_config.json \
        --output tmp/multi_feed/catalog.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional
from urllib.parse import urlparse

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import feed_importer as fi


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_error(err: Exception) -> str:
    """Mesaj de eroare fara cai/URL-uri sensibile."""
    if isinstance(err, fi.FeedImportError):
        return str(err)
    return err.__class__.__name__


# Codurile de respingere afisate in raport (limitate la acestea).
KNOWN_REJECTION_REASONS = {
    "invalid_affiliate_url",
    "invalid_price",
    "invalid_image_url",
    "missing_title",
    "invalid_row",
}


def _known_rejection_reasons(raw_reasons):
    if not isinstance(raw_reasons, dict):
        return {}
    return {code: int(count) for code, count in raw_reasons.items()
            if code in KNOWN_REJECTION_REASONS}


def _format_reasons(reasons):
    if not reasons:
        return ""
    return ", ".join("%s x%d" % (code, count) for code, count in sorted(reasons.items()))


def load_config(path: str) -> Dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def resolve_source(source_ref: str, env: Dict[str, str]) -> str:
    """Rezolva o referinta de tip env://VAR sau returneaza valoarea bruta."""
    if isinstance(source_ref, str) and source_ref.startswith("env://"):
        var = source_ref[len("env://"):]
        value = env.get(var)
        if not value:
            raise ValueError("variabila de mediu lipsa: %s" % var)
        return value
    return source_ref


def _make_record_id(source_id: str, offer_id: str, fingerprint: str) -> str:
    key = "|".join([source_id, offer_id, fingerprint])
    return "rec_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _accept_ratio(sub_report: Dict) -> float:
    read = sub_report.get("items_read", 0)
    if read == 0:
        return 0.0
    return sub_report.get("offers_accepted", 0) / float(read)


def _new_offer_dict(offer: fi.Offer, source_id: str) -> Dict:
    data = offer.to_dict()
    data["source_id"] = source_id
    data["record_id"] = _make_record_id(source_id, data["offer_id"], data["fingerprint"])
    data["stale"] = False
    return data


def _load_previous_catalog(catalog_path: str) -> Optional[Dict]:
    if not os.path.exists(catalog_path):
        return None
    try:
        with open(catalog_path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _index_previous_by_source(previous: Optional[Dict]) -> Dict[str, List[Dict]]:
    index: Dict[str, List[Dict]] = {}
    if not previous:
        return index
    for offer in previous.get("offers", []):
        sid = offer.get("source_id")
        if sid:
            index.setdefault(sid, []).append(offer)
    return index


def _append_stale(prev_by_source: Dict[str, List[Dict]], source_id: str, records: List[Dict]) -> int:
    count = 0
    for offer in prev_by_source.get(source_id, []):
        kept = dict(offer)
        kept["stale"] = True
        records.append(kept)
        count += 1
    return count

def _conflict_reason(recs: List[Dict]) -> str:
    images = {r.get("image_url") for r in recs}
    descs = {r.get("description") for r in recs}
    if len(images) == 1 and len(descs) == 1:
        return "conflicting_price"
    return "conflicting_content"


def _combine(records: List[Dict]):
    """Deduplica exact (dupa fingerprint) si detecteaza conflictele (dupa offer_id).

    Returneaza (public_offers, conflicts, exact_duplicates).
    """
    seen_fp = set()
    deduped: List[Dict] = []
    exact_duplicates = 0
    for rec in records:
        fp = rec.get("fingerprint")
        if fp and fp in seen_fp:
            exact_duplicates += 1
            continue
        if fp:
            seen_fp.add(fp)
        deduped.append(rec)

    groups = defaultdict(list)
    for rec in deduped:
        groups[rec["offer_id"]].append(rec)

    public_offers: List[Dict] = []
    conflicts: List[Dict] = []
    for offer_id, recs in groups.items():
        fps = {r.get("fingerprint") for r in recs}
        if len(fps) > 1:
            variants = [
                {
                    "record_id": r["record_id"],
                    "source_id": r["source_id"],
                    "price": r["price"],
                    "stale": r.get("stale", False),
                }
                for r in recs
            ]
            conflicts.append({
                "offer_id": offer_id,
                "title": recs[0]["title"],
                "reason": _conflict_reason(recs),
                "variant_count": len(variants),
                "variants": variants,
            })
        else:
            public_offers.append(recs[0])

    return public_offers, conflicts, exact_duplicates


def _ids_unique(offers: List[Dict]) -> bool:
    ids = [o["record_id"] for o in offers]
    return len(ids) == len(set(ids))


def _prices_ok(offers: List[Dict]) -> bool:
    for o in offers:
        try:
            d = Decimal(o["price"])
            if not d.is_finite() or d <= 0:
                return False
        except (InvalidOperation, ValueError, TypeError):
            return False
    return True


def _images_ok(offers: List[Dict]) -> bool:
    for o in offers:
        p = urlparse(o.get("image_url", ""))
        if p.scheme != "https" or not p.netloc:
            return False
    return True


def _affiliate_ok(offers: List[Dict]) -> bool:
    for o in offers:
        p = urlparse(o.get("affiliate_url", ""))
        if p.scheme not in ("http", "https") or not p.netloc:
            return False
        if not fi._is_2performant_host(p.hostname):
            return False
    return True

def run(config, output_catalog_path, env=None, previous_catalog=None):
    """Ruleaza coordonatorul. Returneaza (catalog, report, passed).

    Citeste catalogul anterior din output_catalog_path doar daca
    previous_catalog nu este furnizat explicit. Nu scrie fisiere.
    """
    env = dict(os.environ) if env is None else dict(env)
    validation = config.get("validation", {})
    min_total = int(validation.get("min_total_offers", 1))
    min_per_feed = int(validation.get("min_offers_per_feed", 1))
    min_accept = float(validation.get("min_accept_ratio", 0.5))

    started_iso = _utcnow_iso()
    started_mono = time.monotonic()

    if previous_catalog is None:
        previous_catalog = _load_previous_catalog(output_catalog_path)
    prev_by_source = _index_previous_by_source(previous_catalog)

    report = {
        "generated_at": started_iso,
        "feeds": {"active": [], "imported_ok": [], "failed": [], "stale": []},
        "counts": {
            "read": 0,
            "accepted": 0,
            "exact_duplicates": 0,
            "conflicts": 0,
            "stale_offers": 0,
            "total_publishable": 0,
        },
        "per_feed": [],
        "validation": {"passed": False, "checks": {}},
        "duration_seconds": None,
    }

    records: List[Dict] = []
    required_failed: List[str] = []

    for feed in config.get("feeds", []):
        if not feed.get("enabled", True):
            continue
        fid = feed["id"]
        report["feeds"]["active"].append(fid)
        feed_result = {"id": fid, "merchant": feed.get("merchant"), "format": feed.get("format")}

        try:
            source = resolve_source(feed["source"], env)
        except ValueError as exc:
            source = None
            source_error = str(exc)

        if source is None:
            stale_n = _append_stale(prev_by_source, fid, records)
            report["feeds"]["failed"].append(fid)
            if stale_n:
                report["feeds"]["stale"].append(fid)
            report["counts"]["stale_offers"] += stale_n
            feed_result["status"] = "failed"
            feed_result["error"] = source_error
            feed_result["stale_kept"] = stale_n
            if feed.get("required", False):
                required_failed.append(fid)
            report["per_feed"].append(feed_result)
            continue

        try:
            offers, sub_report = fi.import_feed(source, fmt=feed.get("format") or None)
            read = sub_report["items_read"]
            accepted = sub_report["offers_accepted"]
            dup = sub_report.get("duplicates_detected", 0)
            ratio = _accept_ratio(sub_report)

            feed_result["read"] = read
            feed_result["accepted"] = accepted
            feed_result["duplicates_detected"] = dup
            feed_result["accept_ratio"] = round(ratio, 4)
            feed_result["rejection_reasons"] = _known_rejection_reasons(
                sub_report.get("rejection_reasons", {}))

            if accepted < min_per_feed or ratio < min_accept:
                raise fi.FeedImportError(
                    "prag per feed neatins (accepted=%d, ratio=%.3f)" % (accepted, ratio))

            report["feeds"]["imported_ok"].append(fid)
            report["counts"]["read"] += read
            report["counts"]["accepted"] += accepted
            for o in offers:
                records.append(_new_offer_dict(o, fid))
            feed_result["status"] = "ok"
        except Exception as exc:
            stale_n = _append_stale(prev_by_source, fid, records)
            report["feeds"]["failed"].append(fid)
            if stale_n:
                report["feeds"]["stale"].append(fid)
            report["counts"]["stale_offers"] += stale_n
            feed_result["status"] = "failed"
            feed_result["error"] = _safe_error(exc)
            feed_result["stale_kept"] = stale_n
            if feed.get("required", False):
                required_failed.append(fid)

        report["per_feed"].append(feed_result)

    public_offers, conflicts, exact_duplicates = _combine(records)

    report["counts"]["exact_duplicates"] = exact_duplicates
    report["counts"]["conflicts"] = len(conflicts)
    report["counts"]["total_publishable"] = len(public_offers)

    checks = {
        "min_total_offers": len(public_offers) >= min_total,
        "no_required_failed": len(required_failed) == 0,
        "record_ids_unique": _ids_unique(public_offers),
        "all_have_source": all(o.get("source_id") for o in public_offers),
        "prices_positive": _prices_ok(public_offers),
        "images_https": _images_ok(public_offers),
        "affiliate_valid": _affiliate_ok(public_offers),
    }
    passed = all(checks.values())

    report["validation"]["passed"] = passed
    report["validation"]["checks"] = checks

    catalog = {
        "schema_version": "2.0",
        "generated_at": started_iso,
        "merchants": sorted({o.get("merchant", "") for o in public_offers}),
        "count": len(public_offers),
        "offers": public_offers,
        "quarantined_conflicts": conflicts,
    }

    report["finished_at"] = _utcnow_iso()
    report["duration_seconds"] = round(time.monotonic() - started_mono, 4)

    return catalog, report, passed

def _print_summary(report, passed):
    c = report["counts"]
    print("Feeduri active:    %d" % len(report["feeds"]["active"]))
    print("Importate OK:      %d" % len(report["feeds"]["imported_ok"]))
    print("Esuate:            %d" % len(report["feeds"]["failed"]))
    print("Stale:             %d" % len(report["feeds"]["stale"]))
    print("Citite:            %d" % c["read"])
    print("Acceptate:         %d" % c["accepted"])
    print("Duplicate exacte:  %d" % c["exact_duplicates"])
    print("Conflicte:         %d" % c["conflicts"])
    print("Stale oferte:      %d" % c["stale_offers"])
    print("Publicabile:       %d" % c["total_publishable"])
    print("Durata:            %.3fs" % report["duration_seconds"])
    print("Validare:          %s" % ("OK" if passed else "ESUATA"))
    failed = [pf for pf in report.get("per_feed", []) if pf.get("status") == "failed"]
    if failed:
        print("Detalii esec:")
        for pf in failed:
            print("  - %s: %s" % (pf.get("id", "?"), pf.get("error") or "necunoscut"))
            reasons = _format_reasons(pf.get("rejection_reasons"))
            if reasons:
                print("    motive: %s" % reasons)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Coordonator local multi-feed 2Performant.")
    parser.add_argument("--config", required=True, help="Calea fisierului JSON de configurare.")
    parser.add_argument("--output", required=True, help="Calea catalogului JSON de iesire.")
    args = parser.parse_args(argv)

    config = load_config(args.config)
    out = args.output
    report_dir = os.path.dirname(os.path.abspath(out))
    report_path = os.path.join(report_dir, "report.json")
    per_feed_dir = os.path.join(report_dir, "reports")

    catalog, report, passed = run(config, out)

    os.makedirs(per_feed_dir, exist_ok=True)
    fi._atomic_write_json(report_path, report)
    for pf in report["per_feed"]:
        fi._atomic_write_json(os.path.join(per_feed_dir, pf["id"] + ".json"), pf)

    if passed:
        fi._atomic_write_json(out, catalog)
        _print_summary(report, True)
        return 0
    else:
        print("VALIDARE ESUATA - catalogul anterior a ramas neschimbat.", file=sys.stderr)
        _print_summary(report, False)
        return 1


if __name__ == "__main__":
    sys.exit(main())