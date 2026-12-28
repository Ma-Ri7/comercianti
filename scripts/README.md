# Importator multi-format XML/CSV 2Performant (prototip local)

Importator streaming + validare + normalizare + catalog JSON, folosind doar
biblioteca standard Python. Proceseaza atat feeduri XML, cat si CSV, printr-un
singur pipeline de validare.

## Structura

- `feed_importer.py` — modulul importatorului (citire XML/CSV, validare comuna,
  normalizare, deduplicare, scriere JSON + raport).
- `multi_feed.py` — coordonatorul multi-feed (combina mai multe feeduri intr-un
  catalog comun, deduplica, detecteaza conflicte, gestioneaza feedurile esuate).
- `feeds_config.json` — configurarea centralizata a feedurilor (fara URL-uri private).
- `../tests/` — teste automate (`unittest`) + fixture-uri sintetice XML si CSV.

## Comenzi

### 1. Rularea testelor

```bash
cd comercianti
python3 -m unittest discover -s tests -v
```

### 2. Import dintr-un XML local

```bash
python3 scripts/feed_importer.py --input tests/fixtures/sample_feed.xml --output tmp/catalog.json
```

### 3. Import dintr-un CSV local

```bash
python3 scripts/feed_importer.py --input tests/fixtures/sample_feed.csv --output tmp/catalog-csv.json
```

### 4. Import ulterior printr-o variabila de mediu (URL)

```bash
FEED_URL="https://<host-al-tau>/feed.xml" OUTPUT_PATH="tmp/catalog.json" FEED_TIMEOUT="30" \
  python3 scripts/feed_importer.py
```

## Variabile de mediu

- `FEED_URL` — URL-ul feedului (configurat exclusiv din mediu, nu in cod).
- `OUTPUT_PATH` — calea catalogului JSON de iesire (default `tmp/feed_catalog.json`).
- `FEED_TIMEOUT` — timeout de retea in secunde (default `30`).

## Coordonatorul multi-feed

Combina mai multe feeduri intr-un singur catalog si genereaza raportul global.

```bash
export ANSWEAR_FEED_URL="<calea-privata-a-feedului>"
export ZAPPATOS_FEED_URL="<calea-privata-a-feedului>"
export INPUFF_FEED_URL="<calea-privata-a-feedului>"
export SHOPIKA_FEED_URL="<calea-privata-a-feedului>"
export GORGEAUX_FEED_URL="<calea-privata-a-feedului>"
export DYFASHION_FEED_URL="<calea-privata-a-feedului>"
export ZANDRA_FEED_URL="<calea-privata-a-feedului>"
export ORIGINALS_FEED_URL="<calea-privata-a-feedului>"

python3 scripts/multi_feed.py \
  --config scripts/feeds_config.json \
  --output tmp/multi_feed/catalog.json
```

`ANSWEAR_FEED_URL` corespunde feedului obligatoriu (`required: true`); celelalte
7 feeduri sunt optionale (`required: false`) - un feed optional esuat nu
blocheaza validarea globala.

Iesiri: `catalog.json` (catalog comun), `report.json` (raport global),
`reports/<feed>.json` (rezultate per feed). Un feed esuat isi pastreaza ofertele
anterioare marcate `stale`; catalogul anterior nu este suprascris daca validarea
esueaza.

## Model de date (oferta normalizata)

`offer_id`, `title`, `price` (sir zecimal exact), `currency` (`null`), `merchant`,
`merchant_slug`, `affiliate_url`, `image_url` (imagine principala), `images[]`,
`description`, `source_format` (`xml`/`csv`), `source_updated_at` (`null` daca
sursa nu furnizeaza timestamp) si `imported_at`.

Nota: directorul `tmp/` contine exclusiv rezultate locale si nu trebuie adaugat
in Git.