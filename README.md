# FlightSearch

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![GitHub Actions](https://img.shields.io/badge/automation-GitHub%20Actions-2088FF.svg)](.github/workflows/flight_search.yml)
[![License](https://img.shields.io/badge/license-see%20LICENSE-lightgrey.svg)](LICENSE)

Automatisierte, serverlose **Multi-City- & Open-Jaw-Flugsuch-Pipeline** in Python 3.11+.

`FlightSearch` kombiniert flexibel konfigurierbare Abflug- und Rückkehrflughäfen, Open-Jaw-Routen in Vietnam (`HAN` ↔ `SGN`) sowie mehrtägige Asien-Stopover, validiert alle Teilstrecken gegen strikte Routing- und Budgetregeln, persistiert Preisverläufe in SQLite (Caching, Deduplizierung, Preissturz-Erkennung) und versendet strukturierte HTML-/Plain-Text-Benachrichtigungen mit direkten Buchungs-Deep-Links.

---

## Inhaltsverzeichnis

- [Architektur & Datenfluss](#architektur--datenfluss)
- [Funktionsumfang & Standardregeln](#funktionsumfang--standardregeln)
- [Flugdaten-Provider](#flugdaten-provider)
- [Installation & Lokale Ausführung](#installation--lokale-ausführung)
- [CLI-Referenz](#cli-referenz)
- [Konfiguration (Umgebungsvariablen)](#konfiguration-umgebungsvariablen)
- [Automatisierung (GitHub Actions & Cron)](#automatisierung-github-actions--cron)
- [Projektstruktur](#projektstruktur)
- [Tests & Qualitätssicherung](#tests--qualitätssicherung)
- [Sicherheit & Datenschutz](#sicherheit--datenschutz)

---

## Architektur & Datenfluss

Die Pipeline folgt einer strikten Schichtentrennung zwischen CLI (`main.py`), Provider-Adapter (`providers/`), Such- & Validierungs-Engine (`engine/`), SQLite-Persistenz (`database/`) und Benachrichtigung (`notifier/`).

```mermaid
flowchart LR
    CLI["main.py (CLI)"] --> Config["SearchConfig (.env)"]
    CLI --> Engine["SearchEngine"]
    Engine --> Planner["SearchPlanner (Routen- & Datumskombinationen)"]
    Engine --> Cache[("SQLite Cache & Deal-Historie")]
    Engine --> Provider["BaseFlightProvider (Direct / SerpApi / Tequila / Mock)"]
    Provider --> Filters["Validierungs- & Ausschlussfilter"]
    Filters --> Links["Deep-Link-Generator"]
    Links --> Cache
    Engine --> Notifier["EmailBuilder & SMTP Mailer"]
```

- **Parallelisiertes Prefetching:** Einzelne Flugstrecken werden über `ThreadPoolExecutor` (`MAX_PARALLEL_WORKERS`) parallel abgefragt und mit TTL-basiertem Caching (`CACHE_TTL_HOURS`) in SQLite zwischengespeichert.
- **Deduplizierung & Preissturz-Erkennung:** Jede gefundene Route erhält eine deterministische Signatur. Benachrichtigungen werden gezielt für neue Deals oder Preisreduktionen ausgelöst (optional erzwingbar via `--force-email` / `ALWAYS_SEND_EMAIL`).
- **Fehlertoleranz:** Netzwerk-Timeouts oder Parsing-Fehler auf einzelnen Routen werden isoliert abgefangen und brechen den Gesamtlauf nicht ab.

---

## Funktionsumfang & Standardregeln

Die Standardkonfiguration in [`config.py`](config.py) ist auf Multi-City-/Open-Jaw-Verbindungen ausgelegt und vollständig über Umgebungsvariablen überschreibbar:

| Parameter | Standardwert | Beschreibung |
| :--- | :--- | :--- |
| **Abflug- & Rückkehrflughäfen** | `FRA`, `MUC`, `STR`, `VIE`, `SZG` | Open-Jaw erlaubt (Abflug- und Rückkehrflughafen dürfen abweichen) |
| **Vietnam-Gabelflug** | `HAN` ↔ `SGN` | Einreise über Hanoi / Ausreise über Ho-Chi-Minh-Stadt oder umgekehrt |
| **Erlaubte Stopover-Hubs** | `KUL`, `SIN`, `TPE`, `PEK`, `PKX`, `PVG`, `CAN`, `SZX`, `CTU`, `CKG`, `HKG` | Mehrtägiger Aufenthalt auf Hin- oder Rückweg |
| **Reisezeitraum** | Abflug `2027-08-01` bis `2027-08-31`, Rückkehr ≤ `2027-08-29` | Konfigurierbar über `OUTBOUND_*` und `LATEST_RETURN_ARRIVAL_DATE` |
| **Aufenthaltsdauern** | Vietnam `12–14` Tage, Stopover `3–4` Tage | Konfigurierbar über `MIN_*` / `MAX_*` |

---

## Flugdaten-Provider

Alle Provider implementieren das gemeinsame Interface `BaseFlightProvider` ([`providers/base.py`](providers/base.py)) und werden über [`providers/factory.py`](providers/factory.py) instanziiert:

| Provider (`FLIGHT_PROVIDER`) | Implementierung | API-Key erforderlich | Einsatzzweck |
| :--- | :--- | :--- | :--- |
| `direct` | [`DirectGoogleFlightsProvider`](providers/direct_google_flights.py) | Nein | Kostenloser Standard-Provider für produktive/CI-Läufe (direktes Google-Flights-HTML-/Aria-Parsing inkl. Consent-Handling) |
| `serpapi` | [`SerpApiFlightsProvider`](providers/serpapi_flights.py) | Ja (`SERPAPI_KEY`) | Strukturierte Google-Flights-API über SerpApi |
| `tequila` | [`KiwiTequilaProvider`](providers/kiwi_tequila.py) | Ja (`TEQUILA_API_KEY`) | Multi-City-Suche über die Kiwi.com Tequila API |
| `mock` | [`MockFlightProvider`](providers/mock_provider.py) | Nein | Deterministische Offline-Simulation für lokale Entwicklung, Dry-Runs und Tests |

---

## Installation & Lokale Ausführung

### Voraussetzungen
- **Python 3.11+**
- `pip`

### Setup
```bash
git clone https://github.com/Jannwoeh/FlightSearch.git
cd FlightSearch

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
```

### Offline-Testlauf (Dry-Run ohne Live-API & ohne E-Mail-Versand)
```bash
python3 main.py --dry-run --provider mock --export-html report.html
```
Erzeugt eine lokale HTML-Vorschau (`report.html`, durch `.gitignore` vom Repository ausgeschlossen), ohne externe API-Kontingente zu verbrauchen oder E-Mails zu versenden.

### Produktiver Suchlauf
```bash
python3 main.py --provider direct
```

---

## CLI-Referenz

```bash
python3 main.py [OPTIONEN]
```

| Flag | Beschreibung |
| :--- | :--- |
| `--provider {direct,serpapi,tequila,mock}` | Überschreibt `FLIGHT_PROVIDER` für den aktuellen Lauf |
| `--dry-run` | Führt Suche & Report-Generierung ohne Live-SMTP-Versand aus |
| `--force-email` | Versendet aktuelle Top-Deals unabhängig vom Benachrichtigungsstatus in SQLite |
| `--export-html <PFAD>` | Speichert den generierten HTML-Report lokal (z. B. `report.html`) |
| `--status` | Gibt die aktuell besten gespeicherten Deals aus SQLite aus und beendet |
| `--no-cache` | Umgeht den SQLite-Suchcache und fragt alle Routen live ab |
| `--clear-cache` | Leert die Cache-Tabelle in SQLite und beendet |
| `--origins <IATA,...\|ALL_DACH>` | Überschreibt Abflugflughäfen (`ALL_DACH` = alle 21 DE-Flughäfen + `BSL,SZG,VIE,ZRH`) |
| `--destinations <IATA,...>` | Überschreibt Zielflughäfen (beliebige IATA-Codes, z. B. `--destinations NRT,KIX`) |
| `--auto-stopovers` | Wählt Stopover-Hubs automatisch per Geo-Distanz in der Nähe der Zielflughäfen |
| `--stopover-radius-km <KM>` | Maximaler Radius in km für `--auto-stopovers` (Standard: `3000`) |
| `--exclude <IATA,...>` / `--exclude-airports` | Schließt einzelne Flughäfen oder Stopover-Hubs aus (z. B. `--exclude VIE,SZG`) |
| `--double-stopover` | Aktiviert zusätzlich 4-Leg-`DOUBLE_STOPOVER`-Kombinationen (Stopover auf Hin- und Rückweg) |
| `--multi-city-pricing` | Vergleicht Top-Kandidaten zusätzlich gegen echte Multi-City-Durchgangstarife |
| `--no-benchmark` | Überspringt 2-Leg-`NO_STOPOVER`-Benchmark-Routen |
| `--export-analytics <ORDNER>` | Streaming-Export aller Big-Data-Tabellen aus SQLite (`jsonl` oder `csv`, O(chunk_size) RAM) |
| `--export-format {jsonl,csv}` | Exportformat für `--export-analytics` (Standard: `jsonl`, direkt lesbar mit DuckDB/Polars/Spark) |
| `--serve` | Startet das integrierte Zero-Dependency Web-Dashboard & Analytics-Frontend |
| `--host <IP>` / `--port <PORT>` | Bind-Adresse und Port für `--serve` (Standard: `127.0.0.1:8080`, für VM: `--host 0.0.0.0`) |
| `--step-days <N>` | Abtastschritt in Tagen für Abflugdaten (Standard: `1` = jeder Tag) |
| `--max-deals <N>` | Maximale Anzahl angezeigter/versendeter Top-Deals (Standard: `25`) |
| `--log-level {DEBUG,INFO,WARNING,ERROR}` | Steuert die Logging-Ausgabe |

---

## Konfiguration (Umgebungsvariablen)

Alle Konfigurationsoptionen sind in [`.env.example`](.env.example) dokumentiert. Zentrale Variablen:

| Variable | Standard | Beschreibung |
| :--- | :--- | :--- |
| `FLIGHT_PROVIDER` | `mock` (CI: `direct`) | Aktiver Flugdaten-Provider (`direct`, `serpapi`, `tequila`, `mock`) |
| `SERPAPI_KEY` / `TEQUILA_API_KEY` | *(leer)* | Optionale API-Keys für `serpapi` bzw. `tequila` |
| `MAX_PRICE_EUR` / `TOP_DEAL_PRICE_EUR` | `800.0` / `750.0` | Preisgrenze für Deals und Zielpreis-Markierung |
| `ORIGIN_AIRPORTS` | `FRA,MUC,STR,VIE,SZG` | Kommagetrennte Abflugflughäfen oder `ALL_DACH` (alle 21 DE-Flughäfen + `BSL,SZG,VIE,ZRH`) |
| `RETURN_AIRPORTS` | *(leer = `ORIGIN_AIRPORTS`)* | Optionale separate Liste erlaubter Rückkehrflughäfen |
| `DESTINATION_AIRPORTS` | `HAN,SGN` | Kommagetrennte Zielflughäfen (beliebige IATA-Codes; 1 = Round-Trip, ≥ 2 = Open-Jaw) |
| `REQUIRE_DESTINATION_OPEN_JAW` | `true` | Erzwingt bei ≥ 2 Zielflughäfen `Einreise ≠ Ausreise` |
| `ALLOWED_STOPOVER_HUBS` | `KUL,SIN,TPE,PEK,PKX,PVG,CAN,SZX,CTU,CKG,HKG` | Kommagetrennte Stopover-Ziele oder `AUTO` für Geo-Proximity-Auswahl |
| `AUTO_NEARBY_STOPOVER_HUBS` | `false` | Aktiviert automatische Stopover-Hub-Suche im Radius `STOPOVER_MAX_DISTANCE_KM` |
| `STOPOVER_MAX_DISTANCE_KM` | `3000.0` | Maximaler Geo-Radius (Haversine) um das Zielgebiet |
| `MAX_RETURN_AIRPORTS_PER_ORIGIN` | `0` *(unbegrenzt)* | Optionales Limit für getestete Rückkehrflughäfen pro Abflughafen |
| `EXCLUDE_AIRPORTS` | *(leer)* | Global ausgeschlossene IATA-Codes |
| `INCLUDE_NO_STOPOVER` | `true` | Aktiviert 2-Leg-Open-Jaw-/Round-Trip-Benchmark ohne mehrtägigen Stopover |
| `INCLUDE_HUB_ROUNDTRIP` | `true` | Aktiviert 4-Leg-Kombinationen über denselben Stopover-Hub (ideal für günstige Round-Trip-Tarife) |
| `INCLUDE_DOUBLE_STOPOVER` | `false` | Aktiviert 4-Leg-Kombinationen mit Stopover auf Hin- und Rückweg |
| `ENABLE_ROUNDTRIP_PRICING` | `true` | Vergleicht symmetrische Außenstrecken gegen Round-Trip-Tarife (`ROUNDTRIP_HUB_COMBO` / `ROUNDTRIP_DIRECT`) |
| `ENABLE_MULTI_CITY_PRICING` | `false` | Prüft Top-Kandidaten zusätzlich gegen Multi-City-Durchgangstarife (`MULTI_CITY_TICKET`) |
| `MAX_LEG_CANDIDATES_PER_SLICE` | `3` | Top-N erlaubte Flüge pro Leg (Fallback, falls der günstigste Flug an Deadline/Chronologie scheitert) |
| `RECORD_ALL_COMBINATION_OBSERVATIONS` | `true` | Schreibt append-only Kombinations-Zeitreihen in `combination_price_observations` für Big-Data-Analysen |
| `SEARCH_DEPARTURE_STEP_DAYS` | `1` | Schrittweite in Tagen (`1` = alle Abflugtage ohne Lücken) |
| `MAX_PARALLEL_WORKERS` | `min(48, 8×CPU)` | Anzahl paralleler I/O-Worker-Threads beim Prefetching (Cap: 128, ideal für Gigabit-Uplink) |
| `HTTP_POOL_SIZE` | `128` | HTTP-Connection-Pool-Größe (Keep-Alive / TLS-Reuse; skaliert automatisch ≥ `MAX_PARALLEL_WORKERS`) |
| `SQLITE_CACHE_SIZE_MB` | `256` | SQLite-RAM-Cache in MB (`PRAGMA cache_size`) |
| `SQLITE_MMAP_SIZE_MB` | `1024` | Memory-Mapped-I/O-Größe in MB für schnelle Linux-Lesezugriffe (`PRAGMA mmap_size`) |
| `ANALYTICS_BATCH_SIZE` | `2000` | Batch-Größe für transaktionale SQLite-`executemany`-Writes (Cache + Analytics) |
| `CACHE_TTL_HOURS` | `24` | Gültigkeitsdauer gecachter Flugabfragen in Stunden |
| `SMTP_ENABLED` | `false` | Aktiviert den produktiven SMTP-E-Mail-Versand |
| `SMTP_HOST` / `SMTP_PORT` | `smtp.gmail.com` / `587` | SMTP-Server und TLS-Port |
| `SMTP_USER` / `SMTP_PASSWORD` | *(leer)* | SMTP-Zugangsdaten (für Gmail: 16-stelliges App-Passwort bei aktiver 2FA) |
| `SMTP_TO` / `SMTP_FROM` | *(leer)* | Empfänger- und Absenderadresse |

---

## Automatisierung (GitHub Actions & Cron)

### GitHub Actions (empfohlen)
Der Workflow [`.github/workflows/flight_search.yml`](.github/workflows/flight_search.yml) führt bei jedem Lauf zuerst die Unit-Tests aus, startet danach die Suchpipeline, persistiert `flights.db` über `actions/cache` zwischen den Läufen und lädt den generierten HTML-Report als Build-Artifact (7 Tage Aufbewahrung) hoch.

- **Zeitplan:** 2× täglich um `06:00 UTC` und `18:00 UTC` (`08:00` / `20:00` MESZ) sowie manuell via `workflow_dispatch` (inkl. optionaler Inputs `provider` und `dry_run`).
- **Erforderliche Repository Secrets** (`Settings` → `Secrets and variables` → `Actions`):
  - `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_TO` (optional `SMTP_FROM`, `SMTP_HOST`, `SMTP_PORT`)
  - `SMTP_ENABLED` (`true`)
  - Optional: `FLIGHT_PROVIDER` (Standard: `direct`), `SERPAPI_KEY`, `TEQUILA_API_KEY`, `MAX_PRICE_EUR`, `TOP_DEAL_PRICE_EUR`

### Lokaler Cronjob (Linux / macOS)
```cron
0 8,20 * * * cd /pfad/zu/FlightSearch && /usr/bin/python3 main.py --provider direct >> logs/cron.log 2>&1
```

---

## Projektstruktur

```text
FlightSearch/
├── .github/
│   ├── workflows/
│   │   ├── ci.yml                   # PR-CI (Ruff-Linting, Privacy-Check, Tests, Smoke-Test)
│   │   ├── ai_review.yml            # Automatisiertes Gemini-KI-Code-Review für Pull Requests
│   │   └── flight_search.yml        # 2x täglicher Cron-Workflow mit SQLite-Cache
│   ├── scripts/
│   │   └── ai_review.py             # Gemini-Review-Skript (SSE-Streaming, Retries, Fallback)
│   ├── review_prompt.md             # Verbindliche Prüfkriterien für das KI-Code-Review
│   └── review_schema.json           # JSON-Response-Schema für strukturierte Review-Urteile
├── .env.example                     # Dokumentierte Konfigurationsvorlage (ohne Secrets)
├── .gitignore                       # Ausschluss von .env, Datenbanken, Reports, Logs & Secrets
├── AGENTS.md                        # Verbindliche Architektur-, Sicherheits- & Git-Richtlinien
├── requirements.txt                 # Minimale Laufzeit- & Test-Abhängigkeiten
├── main.py                          # Dünne CLI-Schicht (Argument-Parsing & Orchestrierung)
├── config.py                        # SearchConfig-Dataclass, .env-Loader & Filterkonstanten
├── database/
│   ├── models.py                    # Datenmodelle (Itinerary, FlightLeg, FlightSegment)
│   ├── db.py                        # SQLite-Persistenz, TTL-Cache & Preishistorie
│   └── airport_names.py             # IATA-zu-Klartext-Mapping
├── engine/
│   ├── search_planner.py            # Generierung gültiger Datums-, Open-Jaw- & Hub-Kombinationen
│   ├── filters.py                   # Nahost-, Stopover-, Dauer-, Datum- & Preisvalidatoren
│   ├── search_engine.py             # Parallelisierte Suche, Cache-Lookup & Deal-Ranking
│   └── deep_links.py                # Buchungs-Deep-Links (Google Flights, Kayak, Skyscanner)
├── providers/
│   ├── base.py                      # Abstrakte Provider-Basis (BaseFlightProvider)
│   ├── factory.py                   # Provider-Factory mit Fallback-Logik
│   ├── direct_google_flights.py     # Keyless Google-Flights-Parser
│   ├── serpapi_flights.py           # SerpApi-Adapter
│   ├── kiwi_tequila.py              # Kiwi-Tequila-Adapter
│   └── mock_provider.py             # Offline-Mock-Provider
├── notifier/
│   ├── email_builder.py             # HTML- & Plain-Text-Template-Generierung
│   └── mailer.py                    # TLS-gesicherter SMTP-Versand
└── tests/
    ├── test_filters.py              # Unit-Tests für Ausschluss-, Dauer- & Open-Jaw-Regeln
    ├── test_database.py             # Unit-Tests für SQLite-Cache, Deduplizierung & Preisstürze
    ├── test_engine.py               # Unit-Tests für Such-Engine, Parser & Deep-Links
    └── test_notifier.py             # Unit-Tests für E-Mail-Rendering
```

---

## Tests & Qualitätssicherung

Die gesamte Unit-Testsuite läuft vollständig offline gegen isolierte Test-Datenbanken:

```bash
python3 -m unittest discover tests
```

Weitere Richtlinien zu Architektur, Code-Konventionen und Feature-Branch-Workflow finden sich in [`AGENTS.md`](AGENTS.md).

---

## Sicherheit & Datenschutz

- Sensible Zugangsdaten (`SMTP_PASSWORD`, API-Keys, Tokens) dürfen ausschließlich in der lokal ignorierten `.env` oder in **GitHub Repository Secrets** hinterlegt werden.
- Lokale Datenbanken (`*.db`, `*.sqlite*`), generierte HTML-Reports (`*report*.html`), Logs (`*.log`) und `.env*`-Dateien sind über [`.gitignore`](.gitignore) vom Commit ausgeschlossen.
