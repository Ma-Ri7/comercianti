#!/usr/bin/env python3
"""Importator multi-format (XML + CSV) pentru feeduri 2Performant (prototip).

Proceseaza feeduri XML si CSV in mod streaming, valideaza si normalizeaza
ofertele si genereaza un catalog JSON + raport. Foloseste exclusiv biblioteca
standard Python (fara dependente externe).

Rulare:
    python3 scripts/feed_importer.py --input feed.xml --output tmp/catalog.json
    python3 scripts/feed_importer.py --input feed.csv --output tmp/catalog.json
    FEED_URL=https://<host>/feed.xml python3 scripts/feed_importer.py
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import socket
import ssl
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

DEFAULT_TIMEOUT = 30.0
_PERFORMANT_DOMAIN = "2performant.com"
FIELD_NAMES = ("title", "aff_code", "price", "campaign_name", "image_urls", "description")

REASON_MISSING_TITLE = "missing_title"
REASON_MISSING_PRICE = "missing_price"
REASON_INVALID_PRICE = "invalid_price"
REASON_MISSING_AFFILIATE = "missing_affiliate_url"
REASON_INVALID_AFFILIATE = "invalid_affiliate_url"
REASON_MISSING_IMAGE = "missing_image_url"
REASON_INVALID_IMAGE = "invalid_image_url"
REASON_INVALID_ROW = "invalid_row"


class FeedImportError(Exception):
    """Eroare controlata (retea, fisier lipsa, format necunoscut, XML invalid)."""


@dataclass
class Offer:
    """Model normalizat de oferta, comun pentru adaptoarele XML si CSV."""

    offer_id: str
    title: str
    price: Decimal
    currency: Optional[str]  # None: feedul nu declara moneda
    merchant: str
    merchant_slug: str
    affiliate_url: str
    image_url: str
    images: List[str]
    description: str
    source_format: str
    source_updated_at: Optional[str]  # None: sursa nu furnizeaza timestamp explicit
    imported_at: str
    fingerprint: str

    def to_dict(self) -> Dict:
        data = asdict(self)
        data["price"] = str(self.price)  # Decimal -> string exact (fara rotunjiri)
        return data

def _clean(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_price(raw):
    """Parseaza pretul direct in Decimal, fara a rotunji si fara a trece prin float.

    Returneaza (Decimal, None) sau (None, motiv).
    """
    if raw is None:
        return None, REASON_MISSING_PRICE
    s = str(raw).strip()
    if not s:
        return None, REASON_MISSING_PRICE
    for symbol in ("$", "€", "£", "RON", "lei", "LEI", "ron"):
        s = s.replace(symbol, "")
    s = s.replace(" ", "").replace("\u00a0", "")
    if not s:
        return None, REASON_INVALID_PRICE
    if "," in s:
        s = s.replace(",", "") if "." in s else s.replace(",", ".")
    try:
        value = Decimal(s)
    except (InvalidOperation, ValueError):
        return None, REASON_INVALID_PRICE
    if not value.is_finite() or value <= 0:
        return None, REASON_INVALID_PRICE
    return value, None


def _slugify(value: str) -> str:
    value = (value or "").lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-")


def normalize_merchant(raw):
    """Normalizeaza numele comerciantului. Returneaza (merchant, merchant_slug).

    - elimina spatiile de la capete si slash-ul final;
    - transforma in litere mici doar valorile care reprezinta domenii
      (contin punct si nu contin spatii);
    - nu transforma arbitrar numele comerciale care nu sunt domenii.
    """
    merchant = (raw or "").strip()
    merchant = merchant.rstrip("/")
    if merchant and ("." in merchant) and (" " not in merchant):
        merchant = merchant.lower()
    slug = _slugify(merchant)
    return merchant, slug


def _is_2performant_host(host: str) -> bool:
    host = (host or "").lower()
    return host == _PERFORMANT_DOMAIN or host.endswith("." + _PERFORMANT_DOMAIN)


def validate_affiliate_url(raw):
    """Valideaza formatul si domeniul 2Performant al linkului afiliat."""
    if raw is None:
        return None, REASON_MISSING_AFFILIATE
    s = str(raw).strip()
    if not s:
        return None, REASON_MISSING_AFFILIATE
    parsed = urlparse(s)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None, REASON_INVALID_AFFILIATE
    if not _is_2performant_host(parsed.hostname):
        return None, REASON_INVALID_AFFILIATE
    return s, None


def _split_image_urls(raw: str) -> List[str]:
    return [p for p in re.split(r"[\s,;]+", raw or "") if p]


def validate_images(raw):
    """Returneaza (imagine_principala, lista_imagini, motiv).

    Pastreaza toate URL-urile HTTPS valide, deduplicate, in ordinea originala.
    Respinge schemele nesigure (http, data:, javascript:, file: etc.).
    """
    if raw is None:
        return None, [], REASON_MISSING_IMAGE
    s = str(raw).strip()
    if not s:
        return None, [], REASON_MISSING_IMAGE
    images = []
    seen = set()
    for candidate in _split_image_urls(s):
        parsed = urlparse(candidate)
        if parsed.scheme == "https" and parsed.netloc and candidate not in seen:
            seen.add(candidate)
            images.append(candidate)
    if not images:
        return None, [], REASON_INVALID_IMAGE
    return images[0], images, None


def _make_offer_id(title: str, merchant_slug: str, affiliate_url: str) -> str:
    """Identificator determinist, independent de pret."""
    key = "|".join([title.strip().lower(), merchant_slug, affiliate_url.strip()])
    return "off_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _make_fingerprint(title, merchant_slug, affiliate_url, price_str, image_url, description) -> str:
    """Fingerprint complet al campurilor comerciale (pentru duplicate perfecte)."""
    key = "\x1f".join([title, merchant_slug, affiliate_url, price_str, image_url, description])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()

def _extract_xml_fields(item) -> Dict[str, Optional[str]]:
    """Citeste cele sase campuri dintr-un element <item>."""
    fields = {}
    for name in FIELD_NAMES:
        child = item.find(name)
        fields[name] = child.text if child is not None else None
    return fields


def _iter_xml_rows(fileobj):
    """Iterator streaming peste elementele <item>. Returneaza (fields, None)."""
    context = ET.iterparse(fileobj, events=("start", "end"))
    root = None
    for event, elem in context:
        if event == "start":
            if root is None:
                root = elem
            continue
        if elem.tag != "item":
            continue
        fields = _extract_xml_fields(elem)
        elem.clear()
        if root is not None:
            root.clear()
        yield fields, None


def _detect_csv_delimiter(sample_text: str) -> str:
    """Detecteaza doar delimitatorul CSV (virgula/semicolon/tab).

    Quoting-ul ramane cel standard (doublequote=True), nu cel ghicit de Sniffer,
    pentru a trata corect ghilimelele escapte din descrieri.
    """
    try:
        dialect = csv.Sniffer().sniff(sample_text, delimiters=",;\t")
        return dialect.delimiter
    except csv.Error:
        return ","


def _iter_csv_rows(fileobj):
    """Iterator peste randurile CSV. Returneaza (fields, row_issue).

    Suporta ghilimele (doublequote), virgule/simboluri in campuri, UTF-8 si BOM.
    """
    sample = fileobj.read(65536)
    fileobj.seek(0)
    text_sample = sample.decode("utf-8-sig", errors="replace")
    delim = _detect_csv_delimiter(text_sample)
    text = io.TextIOWrapper(fileobj, encoding="utf-8-sig", newline="")
    try:
        reader = csv.reader(text, delimiter=delim)
        try:
            header = next(reader)
        except StopIteration:
            return
        header = [h.strip().lower() for h in header]
        expected = len(header)
        colmap = {name: i for i, name in enumerate(header)}
        for row in reader:
            if not row or (len(row) == 1 and not row[0].strip()):
                continue
            if len(row) != expected:
                yield {f: None for f in FIELD_NAMES}, REASON_INVALID_ROW
                continue
            fields = {}
            for f in FIELD_NAMES:
                i = colmap.get(f)
                fields[f] = row[i].strip() if (i is not None and i < len(row)) else None
            yield fields, None
    finally:
        text.close()


def _detect_format(fileobj) -> str:
    """Detecteaza formatul (xml/csv) dupa continutul de la inceputul fluxului."""
    pos = fileobj.tell()
    raw = fileobj.read(8192)
    fileobj.seek(pos)
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    stripped = raw.lstrip(b" \t\r\n")
    return "xml" if stripped.startswith(b"<") else "csv"

def _normalize_record(fields, imported_at, source_format, source_updated_at=None):
    """Valideaza si normalizeaza o inregistrare.

    Returneaza (Offer | None, [motive], fingerprint | None).
    """
    reasons = []

    title = _clean(fields.get("title"))
    if not title:
        reasons.append(REASON_MISSING_TITLE)

    price, price_reason = parse_price(fields.get("price"))
    if price is None:
        reasons.append(price_reason)

    affiliate_url, aff_reason = validate_affiliate_url(fields.get("aff_code"))
    if affiliate_url is None:
        reasons.append(aff_reason)

    image_url, images, image_reason = validate_images(fields.get("image_urls"))
    if image_url is None:
        reasons.append(image_reason)

    if reasons:
        return None, reasons, None

    merchant, merchant_slug = normalize_merchant(fields.get("campaign_name"))
    description = (fields.get("description") or "").strip()

    offer_id = _make_offer_id(title, merchant_slug, affiliate_url)
    fingerprint = _make_fingerprint(title, merchant_slug, affiliate_url, str(price), image_url, description)

    offer = Offer(
        offer_id=offer_id,
        title=title,
        price=price,
        currency=None,
        merchant=merchant,
        merchant_slug=merchant_slug,
        affiliate_url=affiliate_url,
        image_url=image_url,
        images=images,
        description=description,
        source_format=source_format,
        source_updated_at=source_updated_at,
        imported_at=imported_at,
        fingerprint=fingerprint,
    )
    return offer, [], fingerprint


def _consume(rows, report, imported_at, source_format):
    """Parcurge randurile (XML sau CSV), valideaza, deduplica si acumuleaza."""
    offers = []
    seen = set()
    for fields, row_issue in rows:
        report["items_read"] += 1
        if row_issue is not None:
            report["offers_rejected"] += 1
            report["rejection_reasons"][row_issue] = report["rejection_reasons"].get(row_issue, 0) + 1
            continue
        offer, reasons, fingerprint = _normalize_record(fields, imported_at, source_format)
        if offer is None:
            report["offers_rejected"] += 1
            for r in reasons:
                report["rejection_reasons"][r] = report["rejection_reasons"].get(r, 0) + 1
            continue
        if fingerprint in seen:
            report["duplicates_detected"] += 1
            continue
        seen.add(fingerprint)
        offers.append(offer)
        report["offers_accepted"] += 1
    return offers


def _descriptor(source: str) -> Dict[str, str]:
    parsed = urlparse(source)
    if parsed.scheme in ("http", "https"):
        return {"type": "url", "host": parsed.hostname or "unknown"}
    return {"type": "file", "name": os.path.basename(source) or "unknown"}


def _new_report(descriptor, imported_at):
    return {
        "source": descriptor,
        "source_format": None,
        "imported_at": imported_at,
        "finished_at": None,
        "items_read": 0,
        "offers_accepted": 0,
        "offers_rejected": 0,
        "duplicates_detected": 0,
        "rejection_reasons": {},
    }


def _seekable(fileobj) -> bool:
    try:
        fileobj.seek(0)
        return True
    except Exception:
        return False


DOWNLOAD_RETRIES = 3
DOWNLOAD_BACKOFF = (2.0, 5.0)


def _classify_download_error(exc):
    """Clasifica o eroare de descarcare. Returneaza (eticheta, retryable).

    Nu include URL-uri, parametri de query sau alte date sensibile.
    """
    if isinstance(exc, HTTPError):
        code = exc.code
        retryable = code in (408, 429) or 500 <= code <= 599
        return ("HTTP %s" % code, retryable)
    reason = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return ("timeout", True)
    if isinstance(reason, socket.gaierror):
        return ("dns", True)
    if isinstance(reason, ssl.SSLError):
        return ("tls", False)
    if isinstance(reason, ConnectionError):
        return ("eroare de conexiune", True)
    if isinstance(reason, OSError):
        return ("alta eroare de retea", False)
    return ("eroare de retea", False)


def _open_source(source: str, timeout: float):
    parsed = urlparse(source)
    if parsed.scheme in ("http", "https"):
        request = Request(source, headers={"User-Agent": "comercianti-feed-importer/0.1"})
        label = "eroare de retea"
        last_exc = None
        for attempt in range(1, DOWNLOAD_RETRIES + 1):
            try:
                response = urlopen(request, timeout=timeout)
                return response, response.close
            except HTTPError as exc:
                last_exc = exc
                label, retryable = _classify_download_error(exc)
            except (URLError, OSError) as exc:
                last_exc = exc
                label, retryable = _classify_download_error(exc)
            if not retryable or attempt >= DOWNLOAD_RETRIES:
                break
            delay = DOWNLOAD_BACKOFF[attempt - 1] if attempt - 1 < len(DOWNLOAD_BACKOFF) else DOWNLOAD_BACKOFF[-1]
            time.sleep(delay)
        raise FeedImportError("descarcare esuata (%s)" % label) from last_exc
    try:
        fh = open(source, "rb")
    except OSError as exc:
        raise FeedImportError("nu s-a putut deschide fisierul local") from exc
    return fh, fh.close


def import_feed(source, timeout=DEFAULT_TIMEOUT, fmt=None):
    """Importa oferte dintr-un fisier local, un URL sau un obiect binar.

    Detecteaza automat formatul (XML/CSV). Returneaza (oferte, raport).
    Ridica FeedImportError la retea/XML invalid.
    """
    imported_at = _utcnow_iso()
    if hasattr(source, "read"):
        report = _new_report({"type": "memory"}, imported_at)
        fileobj, close = source, (lambda: None)
    else:
        report = _new_report(_descriptor(source), imported_at)
        fileobj, close = _open_source(source, timeout)

    resolved_fmt = fmt
    try:
        if not _seekable(fileobj):
            fileobj = io.BytesIO(fileobj.read())
        resolved_fmt = fmt or _detect_format(fileobj)
        fileobj.seek(0)
        if resolved_fmt == "xml":
            rows = _iter_xml_rows(fileobj)
        elif resolved_fmt == "csv":
            rows = _iter_csv_rows(fileobj)
        else:
            raise FeedImportError("format de feed necunoscut: %r" % (resolved_fmt,))
        offers = _consume(rows, report, imported_at, resolved_fmt)
    except ET.ParseError as exc:
        raise FeedImportError("XML invalid sau malformat") from exc
    except csv.Error as exc:
        raise FeedImportError("eroare la parsarea CSV") from exc
    except (URLError, OSError) as exc:
        raise FeedImportError("eroare la citirea sursei feedului") from exc
    finally:
        close()
    report["finished_at"] = _utcnow_iso()
    report["source_format"] = resolved_fmt
    return offers, report

def write_output(offers, report, output_path):
    """Scrie catalogul JSON si raportul (atomic), fara sa suprascrie un
    catalog anterior valid in caz de esec."""
    catalog = {
        "schema_version": "1.0",
        "generated_at": report.get("finished_at") or report.get("imported_at"),
        "source": report.get("source"),
        "count": len(offers),
        "offers": [offer.to_dict() for offer in offers],
    }
    _atomic_write_json(output_path, catalog)
    report_path = str(output_path) + ".report.json"
    _atomic_write_json(report_path, report)
    return output_path, report_path


def _atomic_write_json(path, obj):
    """Scrie JSON atomic (temp + replace)."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(obj, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def _print_summary(report, catalog_path, report_path):
    source = report.get("source", {})
    if source.get("type") == "url":
        source_label = "url (%s)" % source.get("host")
    elif source.get("type") == "file":
        source_label = "fisier (%s)" % source.get("name")
    else:
        source_label = "memorie"
    print("Sursa:        %s" % source_label)
    print("Format:       %s" % report.get("source_format"))
    print("Citite:       %d" % report["items_read"])
    print("Acceptate:    %d" % report["offers_accepted"])
    print("Respinse:     %d" % report["offers_rejected"])
    print("Duplicate:    %d" % report.get("duplicates_detected", 0))
    if report["rejection_reasons"]:
        print("Motive respingere:")
        for reason, count in sorted(report["rejection_reasons"].items()):
            print("  - %s: %d" % (reason, count))
    print("Catalog:      %s" % catalog_path)
    print("Raport:       %s" % report_path)


def _default_output_path() -> str:
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(repo_root, "tmp", "feed_catalog.json")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Importator local de feeduri XML/CSV 2Performant (prototip)."
    )
    parser.add_argument("--input", help="Calea fisierului local XML/CSV (alternativ: FEED_URL).")
    parser.add_argument("--output", help="Calea catalogului JSON (alternativ: OUTPUT_PATH).")
    parser.add_argument("--format", choices=["xml", "csv"], default=None,
                        help="Fortare format (implicit: auto-detectat).")
    parser.add_argument("--timeout", type=float, default=None,
                        help="Timeout retea in secunde (alternativ: FEED_TIMEOUT).")
    args = parser.parse_args(argv)

    source = args.input or os.environ.get("FEED_URL")
    if not source:
        parser.error("specifica --input sau variabila de mediu FEED_URL")

    try:
        timeout = args.timeout if args.timeout is not None else float(
            os.environ.get("FEED_TIMEOUT", DEFAULT_TIMEOUT))
    except ValueError:
        parser.error("FEED_TIMEOUT invalid")

    output_path = args.output or os.environ.get("OUTPUT_PATH") or _default_output_path()

    try:
        offers, report = import_feed(source, timeout=timeout, fmt=args.format)
    except FeedImportError as exc:
        print("Eroare import: %s" % exc, file=sys.stderr)
        return 1

    catalog_path, report_path = write_output(offers, report, output_path)
    _print_summary(report, catalog_path, report_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())