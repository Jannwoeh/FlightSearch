# ✈️ Automated Multi-City & Open-Jaw Flight Search Pipeline
### Süddeutschland ➔ Vietnam (HAN ⇄ SGN) + Asien-Stopover (August & September 2027)

Vollautomatische, headless Flight-Search-Pipeline in **Python 3.11+**, die 2x täglich nach günstigen Multi-City-Kombinationen für eine Vietnam-Reise mit Asien-Stopover sucht, Deals in einer lokalen SQLite-Datenbank historisiert (Deduplizierung & Preissturz-Erkennung) und die besten Ergebnisse per E-Mail an die in `.env` konfigurierte Adresse sendet.

---

## 📋 Reisedaten & Hard Rules (Filterkriterien)

| Parameter | Konfiguration / Regel |
| :--- | :--- |
| **Hinflug (Abflug DE)** | Flexibel zwischen **01.08.2027 und 31.08.2027** |
| **Rückkehr (Ankunft DE)** | **Spätestens am 29.09.2027** (Deutsche Zeit / MESZ) |
| **Aufenthalt Vietnam** | Exakt **12 bis 14 Tage** vor Ort |
| **Aufenthalt Stopover** | Exakt **3 bis 4 Tage** vor Ort (entweder auf Hin- oder Rückweg) |
| **Abflug- & Rückkehr-Flughäfen** | `STR`, `MUC`, `FRA`, `VIE`, `SZG`, `FMM` (Rückkehr kann abweichend sein!) |
| **Vietnam-Gabelflug (Open-Jaw)**| Variante A: `HAN` ➔ `SGN` oder Variante B: `SGN` ➔ `HAN` |
| **Erlaubte Stopover-Ziele** | `KUL`, `SIN`, `TPE`, `PEK`, `PKX`, `PVG`, `CAN`, `SZX`, `CTU`, `CKG`, `HKG` |
| ❌ **Verbotene Stopover** | **Bangkok (`BKK`, `DMK`)** ist als 3–4 Tage Stopover **streng verboten**! (Transit < 24h ist erlaubt). |
| ❌ **Nahost-Ausschluss** | **Nulltoleranz:** Keine Flüge über `DXB`, `DOH`, `AUH`, `RUH`, `JED`, `BAH`, `KWI`, `MCT`, `AMM`, `TLV` etc. Keine Nahost-Airlines (Emirates, Qatar, Etihad, Saudia etc.). |
| 💰 **Budget & Zielpreis** | **Zielpreis: &le; 750 €** (als Top-Deal grün hervorgehoben) &bull; **Maximalpreis: 800 €** |

---

## 🔑 Provider & API-Optionen (Mit oder OHNE API-Key!)

Du hast die freie Wahl zwischen **3 Providern**:

### Option 1 (Standard): Direct Keyless Google Flights (100% Kostenlos, KEIN API-Key!)
* **Vorteil:** Du musst dich nirgendwo registrieren und keinen API-Key hinterlegen.
* Der neue `DirectGoogleFlightsProvider` greift direkt auf Google Flights zu, handhabt Consent-Cookies und parst die Flug- und Preisdaten serverlos.
* Konfiguration in `.env`:
  ```bash
  FLIGHT_PROVIDER=direct
  ```

### Option 2: SerpApi Google Flights API (mit API-Key)
* Greift über SerpApi auf Google Flights zu (100 kostenlose Suchen/Monat).
* Konfiguration in `.env`:
  ```bash
  FLIGHT_PROVIDER=serpapi
  SERPAPI_KEY=dein_serpapi_key_hier
  ```

### Option 3: Kiwi.com Tequila API
* Account & Key unter [tequila.kiwi.com](https://tequila.kiwi.com/)
* Konfiguration in `.env`:
  ```bash
  FLIGHT_PROVIDER=tequila
  TEQUILA_API_KEY=dein_tequila_key_hier
  ```

---

## 📧 E-Mail-Einrichtung (Gmail App-Passwort)
Unabhängig vom Flug-Provider benötigst du für den Mailversand nur dein Gmail App-Passwort:
1. Rufe dein Google-Konto auf: [Google Account Sicherheit](https://myaccount.google.com/security).
2. Aktiviere die **2-Faktor-Authentifizierung** (falls noch nicht aktiv).
3. Gehe zu **App-Passwörter** (oder suche in den Kontoeinstellungen nach "App-Passwörter").
4. Erstelle ein neues App-Passwort mit dem Namen `Flugsuche`.
5. Trage das generierte 16-stellige Passwort ein:
   * `SMTP_USER=deine_email@gmail.com`
   * `SMTP_PASSWORD=xxxx xxxx xxxx xxxx`

---

## 🛠️ Schnellstart (Lokal)

### 1. Konfiguration vorbereiten
Kopiere die Beispiel-Konfiguration:
```bash
cp .env.example .env
```
Passe in `.env` den `FLIGHT_PROVIDER` (`serpapi` oder `mock`), deinen API-Key und dein Gmail-App-Passwort an.

### 2. Testlauf durchführen (Dry-Run / Mock)
Ein kompletter Testlauf ohne Live-API-Guthaben oder SMTP-Versand:
```bash
python3 main.py --dry-run --provider mock --export-html report.html
```
Öffne `report.html` im Browser, um das HTML-E-Mail-Design mit Flugkarten und Buchungslinks zu begutachten.

### 3. Scharfer Suchlauf
```bash
python3 main.py --provider serpapi
```

### 4. Tests ausführen
Verifiziere alle Filter (Nahost-Ausschluss, BKK-Verbot, Reisedauern, Open-Jaw):
```bash
python3 -m unittest discover tests
```

---

## 🚀 2x täglich automatisieren

### Methode A: Kostenlos & Serverlos via GitHub Actions (Empfohlen)

Das Repository enthält eine vorgefertigte GitHub Actions Workflow-Datei: [`.github/workflows/flight_search.yml`](.github/workflows/flight_search.yml).

1. Lade dieses Projekt in ein **privates GitHub Repository** hoch.
2. Gehe in deinem GitHub-Repository auf:
   `Settings` ➔ `Secrets and variables` ➔ `Actions` ➔ `New repository secret`.
3. Lege folgende Secrets an:
   - `SERPAPI_KEY` (Dein API-Key)
   - `SMTP_USER` (`deine_email@gmail.com`)
   - `SMTP_TO` (`deine_email@gmail.com`)
   - `SMTP_PASSWORD` (Dein 16-stelliges Gmail App-Passwort)
   - `SMTP_ENABLED` (`true`)
   - `FLIGHT_PROVIDER` (`serpapi`)
4. **Fertig!**
   - Der Workflow läuft **jeden Tag um 08:00 Uhr und 20:00 Uhr deutscher Zeit** (06:00 & 18:00 UTC).
   - Die SQLite-Datenbank (`flights.db`) wird über `actions/cache` zwischen den Läufen gespeichert, sodass du nur bei neuen Deals oder Preisstürzen benachrichtigt wirst!
   - Über den Reiter **Actions** ➔ **Automated Flight Search** ➔ **Run workflow** kannst du die Suche jederzeit auch manuell per Knopfdruck starten.

---

### Methode B: Lokaler Cronjob (Linux / macOS)

Falls du die Pipeline auf einem Raspberry Pi, Heimserver oder Linux-Rechner laufen lassen möchtest:

Öffne die Crontab:
```bash
crontab -e
```
Füge folgende Zeile für 08:00 Uhr und 20:00 Uhr ein:
```cron
0 8,20 * * * cd /pfad/zu/FlightSearch && /usr/bin/python3 main.py >> logs/cron.log 2>&1
```

---

## 🏗️ Architektur & Projektstruktur

```
FlightSearch/
├── .env.example                     # Vorlage für Secrets & Einstellungen
├── requirements.txt                 # Abhängigkeiten (Python 3.11+)
├── main.py                          # CLI & Einstiegspunkt
├── config.py                        # Konfiguration, Filterlisten & Datenklassen
├── database/
│   ├── models.py                    # Datenmodelle (Itinerary, FlightLeg, FlightSegment)
│   └── db.py                        # SQLite-Manager, Cache & Deal-Historie
├── engine/
│   ├── filters.py                   # Strikte Nahost- & Stopover-Validatoren
│   ├── search_planner.py            # Intelligente Kombination von Reisedaten & Hubs
│   ├── search_engine.py             # Koordination & Cache-gestützte Ausführung
│   └── deep_links.py                # Generierung von Google Flights/Kayak/Skyscanner-Links
├── providers/
│   ├── base.py                      # Abstrakte Provider-Schnittstelle
│   ├── mock_provider.py             # Realistischer Offline-Simulator für Tests
│   ├── serpapi_flights.py           # Live Google Flights Suche via SerpApi
│   ├── kiwi_tequila.py              # Live Multi-City Suche via Kiwi Tequila
│   └── factory.py                   # Provider-Instanziierung
├── notifier/
│   ├── email_builder.py             # Erstellung von responsivem HTML & Plaintext
│   └── mailer.py                    # SMTP-Versand via Gmail mit TLS
├── tests/                           # Vollständige Unit-Testsuite
│   ├── test_filters.py              # Prüfung aller Ausschlussregeln
│   ├── test_database.py             # Prüfung von Cache & Preisstürzen
│   ├── test_engine.py               # Prüfung der Search Engine & Links
│   └── test_notifier.py             # Prüfung des E-Mail-Renderings
└── .github/workflows/
    └── flight_search.yml            # 2x täglicher GitHub Actions Cronjob mit Caching
```
