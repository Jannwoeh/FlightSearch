# AGENTS.md – Arbeitsanweisungen für FlightSearch

Diese Datei definiert die verbindlichen Regeln, Architektur-Leitplanken und Workflows für alle KI-Agenten (und Entwickler), die an diesem Repository arbeiten.

---

## 1. Projektüberblick & Architektur

**FlightSearch** ist eine schlanke, automatisierte Multi-City- & Open-Jaw-Flugsuche in **Python 3.11+** (CLI + GitHub Actions) mit SQLite-Preishistorie und E-Mail-Benachrichtigungen.

### Modulstruktur & Schichtentrennung
- `main.py` – Dünne CLI-Schicht (Argument-Parsing, Logging, Aufruf von Engine/Notifier). **Keine Geschäftslogik hier ablegen.**
- `config.py` – Zentrale Konfiguration (`SearchConfig`) inkl. `.env`-Loader und Standard-Filterlisten.
- `providers/` – Austauschbare Flugdaten-Provider (`direct_google_flights.py`, `serpapi_flights.py`, `kiwi_tequila.py`, `mock_provider.py`) hinter `BaseFlightProvider` (`base.py`) und `factory.py`.
- `engine/` – Kernlogik: Suchplanung (`search_planner.py`), Validierung & Filter (`filters.py`), Orchestrierung (`search_engine.py`), Buchungs-Deep-Links (`deep_links.py`).
- `database/` – Datenmodelle (`models.py`), SQLite-Persistenz & Caching (`db.py`), Flughafen-Namen (`airport_names.py`).
- `notifier/` – Formatierung (`email_builder.py`) und Versand (`mailer.py`).
- `tests/` – Unit-Tests (`unittest`) für Filter, Engine, Datenbank und Notifier.
- `.github/workflows/` – Automatisierte CI- & Cron-Ausführung via GitHub Actions.

---

## 2. Architektur-Richtung & Erweiterbarkeit

Der Kern bleibt eine **schlanke, wartungsarme Python-CLI- & GitHub-Actions-Pipeline**. Bei allen Änderungen ist jedoch auf saubere Schnittstellen zu achten, damit folgende geplante Erweiterungen ohne größere Umbauten möglich sind:

1. **Flexible Reiseziele & Zeiträume:**
   - Keine neuen hartkodierten Ziel-, Flughafen- oder Datumsannahmen tief in `engine/` oder `notifier/` einbauen.
   - Neue Suchparameter gehören immer in `SearchConfig` (`config.py`) sowie als Beispielwert in `.env.example`.
2. **Zusätzliche Benachrichtigungskanäle (z. B. Telegram, Discord, Push):**
   - Versandlogik sauber von der HTML-E-Mail-Formatierung entkoppeln.
   - Neue Kanäle als eigenständige Module unter `notifier/` hinter einer gemeinsamen Schnittstelle anlegen.
3. **Zukünftige Web-Oberfläche / Dashboard:**
   - Geschäftslogik (`engine/`) und Datenzugriff (`database/`) strikt frei von CLI-`print()`-Ausgaben halten, damit eine spätere Web-API oder ein Dashboard direkt auf `SearchEngine` und `Database` aufsetzen kann.
4. **Big-Data- & Analytics-Ausrichtung (verbindlich für alle künftigen Implementierungen):**
   - **Streaming & Speicher-Effizienz:** Große kombinatorische Suchräume (z. B. viele Flughäfen × Daten × Hubs) stets über **Lazy-Generatoren (`Iterator`)** und **Batch-/Chunk-Verarbeitung** statt ungebundener In-Memory-Listen abarbeiten.
   - **Parallelität & Mehrstufen-Pruning:** Externe Abfragen konsequent deduplizieren, parallelisieren (Worker-Pools mit sauberem Backpressure) und durch mehrstufiges Early-Pruning minimieren.
   - **Analytisches Datenmodell:** Normalisierte Dimensionstabellen (z. B. `airports` mit Geo-Koordinaten) kombiniert mit append-only Faktentabellen/Zeitreihen (`leg_price_observations`, `route_combinations`), zusammengesetzten Indizes, `WAL`-Mode und **Batch-Writes (`executemany`)** nutzen, sodass Preis-Analytics, Trend-Auswertungen und spätere Exporte (z. B. Parquet/DuckDB/BI) direkt möglich sind.

---

## 3. Sprache & Stilkonventionen

- **Kommunikation mit dem User & Dokumentation** (`README.md`, `AGENTS.md`, Pläne): **Deutsch**
- **Code** (Variablen, Funktionen, Klassen, Docstrings, Kommentare, Log-Meldungen): **Englisch**
- **Git-Commit-Messages**: **Englisch**, kurz und prägnant im verbindlichen Conventional-Commits-Format (z. B. `feat: ...`, `fix: ...`, `refactor: ...`, `docs: ...`, `test: ...`, `chore: ...`).

---

## 4. Verbindliche Leitplanken (Datenschutz, Sicherheit & Kosten)

### Strikter Datenschutz (Nulltoleranz)
- **Niemals** persönliche Daten in getrackte Dateien, Code, Kommentare, Tests, Doku oder Commits schreiben:
  - Keine echten E-Mail-Adressen, Namen oder lokalen Systempfade (z. B. `/home/<user>/...`).
  - Keine Passwörter, App-Passwörter, API-Keys, Tokens oder Zertifikate.
  - Keine generierten Reports (`*report*.html`), Datenbanken (`*.db`, `*.sqlite*`) oder Log-Dateien (`*.log`).
- Alle sensiblen Werte gehören ausschließlich in die lokale `.env` (durch `.gitignore` ausgeschlossen) oder in **GitHub Secrets**.
- Neue Umgebungsvariablen immer mit neutralen Platzhaltern in `.env.example` dokumentieren.

### Keine ungenehmigten Live-Aktionen
- **Keine Live-E-Mails** (`SMTP_ENABLED=true`) und **keine kostenpflichtigen Live-API-Calls** (`serpapi`, `tequila`) ohne ausdrückliche Freigabe durch den User auslösen.
- Standard-Befehl für lokale Test- und Verifikationsläufe:
  ```bash
  python3 main.py --dry-run --provider mock --export-html report.html
  ```

### Minimale & aktuelle Dependencies (Keine Deprecated-Pakete)
- `requirements.txt` schlank halten; Python-Standardbibliothek bevorzugen.
- Keine schweren Frameworks oder zusätzlichen Pakete ohne kurze Begründung und ausdrückliche Rückfrage hinzufügen.
- **Keine veralteten (`deprecated`) Pakete, Runtimes, Modell-IDs oder GitHub Actions verwenden:** Immer aktuelle, aktiv unterstützte Versionen einsetzen (z. B. Node-24-native GitHub Actions wie `actions/setup-python@v6`, `actions/cache@v5`, `actions/upload-artifact@v5`) und Deprecation-Warnungen in Logs/CI zeitnah beheben.

---

## 5. Entwicklung, Code-Qualität, Tests & Verifikation

### Quick Reference (Standard-Befehle)
```bash
# Abhängigkeiten installieren
pip install -r requirements.txt

# Vollständige Test-Suite ausführen
python3 -m unittest discover tests

# Lokaler Testlauf ohne Live-API & ohne Live-E-Mail
python3 main.py --dry-run --provider mock --export-html report.html

# Gespeicherte Top-Deals aus der lokalen SQLite-DB anzeigen
python3 main.py --status

# Such-Cache in SQLite leeren
python3 main.py --clear-cache
```

### Code- & Python-Konventionen
- **Python 3.11+:** Durchgängig **Type Hints** und **Dataclasses** (`database/models.py`, `config.py`) verwenden.
- **Logging statt `print()`:** Außerhalb von `main.py` ausschließlich das Standard-`logging`-Modul verwenden.
- **Robustes Error-Handling:** Externe Provider-Requests immer mit Timeouts, sauberem Exception-Handling und ggf. Retries versehen — ein Fehler auf einer einzelnen Route darf niemals den gesamten Suchlauf abbrechen.

### Datenbank- & Cache-Regeln (`database/db.py`)
- **Abwärtskompatible Schemas:** Änderungen am SQLite-Schema müssen abwärtskompatibel sein (`CREATE TABLE IF NOT EXISTS`, sichere Migrationen), da `flights.db` in GitHub Actions zwischen Läufen gecacht wird.
- **Isolierte Test-Datenbanken:** Unit-Tests dürfen niemals die produktive `flights.db` verändern oder mit Mock-Daten verunreinigen — immer `:memory:` oder temporäre Verzeichnisse (`tempfile`) verwenden.

### Provider-Besonderheiten (`providers/`)
- Der kostenlose Standard-Provider `DirectGoogleFlightsProvider` (`providers/direct_google_flights.py`) basiert auf HTML-/Aria-Parsing von Google Flights. Änderungen an Regexes oder Parser-Logik müssen immer durch gespeicherte HTML-Fixtures in den Unit-Tests (`tests/`) abgesichert werden.

### Pflicht-Checks vor Abschluss
- **Pflicht nach jeder Code-Änderung:** Vollständige Test-Suite ausführen und sicherstellen, dass alle Tests grün sind (`python3 -m unittest discover tests`).
- **Neue Tests schreiben:** Bei neuen Features, Providern, Filterregeln oder Bugfixes passende Unit-Tests unter `tests/` ergänzen (`test_filters.py`, `test_engine.py`, `test_database.py`, `test_notifier.py`).
- **Doku synchron halten:** Bei Änderungen an Konfiguration, Flughäfen, Filtern oder CLI-Flags immer `config.py`, `.env.example` und `README.md` konsistent aktualisieren.

---

## 6. Git-Workflow & Best Practices

Es gelten jederzeit die gängigen Git-Best-Practices für sauberes, nachvollziehbares Arbeiten:

- **Feature-Branch-Pflicht:** **Niemals** direkt auf `main` oder `master` committen oder pushen. Für jede Aufgabe zuerst einen eigenen, sprechenden Branch anlegen:
  ```bash
  git checkout -b feat/<kurzname>   # oder fix/<kurzname>, docs/<kurzname>, refactor/<kurzname>, test/<kurzname>
  ```
- **Conventional Commits (verbindlich):** Commit-Messages immer auf Englisch im Conventional-Commits-Format schreiben (`feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`), kurz und aussagekräftig.
- **Kleine, atomare Commits:** Änderungen logisch und thematisch sauber in einzelne Commits aufteilen (keine unzusammenhängenden Änderungen in einem Commit mischen).
- **Review vor jedem Commit:** Vor jedem Commit `git status` und `git diff` prüfen, um sicherzustellen, dass nur gewollte Änderungen und keine persönlichen Daten, Secrets oder ignorierten Dateien enthalten sind.
- **Pull-Request- & Review-Gate-Pflicht:** Änderungen werden ausschließlich über einen Pull Request in `main` integriert. **Niemals** einen Pull Request sofort nach dem Erstellen mergen — vor jedem Merge **zwingend abwarten**, bis alle CI-Checks (`Lint & Privacy Check`, `Unit Tests & Dry-Run Smoke Test`) **und** das `Gemini AI Code Review` vollständig durchgelaufen und grün sind, und erst nach ausdrücklicher Freigabe durch den User mergen.
- **Kein Force-Push:** Kein `git push --force` auf `main`/`master` oder andere geteilte Branches.
