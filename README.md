# WohnungsRadar Dortmund-Süd

Diese Seite sucht jeden Morgen automatisch nach Mietwohnungen im Umkreis von 10 km um 44269 Dortmund.
Sie zeigt nur Wohnungen ab 90 m² und ab 4 Zimmern. Die Seite filtert standardmäßig auf ab 4,5 Zimmer
und eine Gesamt-Warmmiete von höchstens 2.000 €, Energie eingerechnet. Neue Treffer erscheinen oben mit dem Abzeichen **NEU**.

| Quelle | Wie | Bemerkung |
|---|---|---|
| Kleinanzeigen | Suchergebnis + Detailseite (nur bei neuen Anzeigen) | Nebenkosten, Heizkosten, Ausstattung, Energietext |
| ImmoScout24 | Suchergebnis (eingebettete Daten) | größtes Portal; Wohnungsbörse.net leitet inzwischen hierher |
| Immowelt | Suchergebnis | hat einen starken Bot-Schutz und wird oft blockiert, dann gilt der Suchlink |
| Wohnungsunternehmen, Genossenschaften, Makler | Direktlinks auf der Seite | Vonovia, LEG, Vivawest und DOGEWO21 inserieren meist zusätzlich bei ImmoScout24 |

## So berechnet die Seite die Kosten

```
Gesamt warm = Kaltmiete + kalte Betriebskosten + Energiekosten
Energiekosten / Monat = Energiekennwert (kWh/m²·a) × Wohnfläche × Preis (ct/kWh) / 100 / 12
```

* **Energiekennwert:** Die Seite nimmt den Wert aus dem Anzeigentext. Fehlt er, leitet sie ihn aus der Effizienzklasse ab (z. B. D ≈ 113). Ist auch die Klasse unbekannt, rechnet sie mit 140 kWh/m²·a.
* **Energieträger:** Die Seite erkennt Gas, Fernwärme, Öl, Wärmepumpe, Pellets und Strom am Text. Wird nichts erkannt, gilt der Gaspreis.
* **Betriebskosten:** Die Seite nimmt den Wert aus der Anzeige, sonst 2,80 €/m².
* Jede Annahme steht auf der Karte unter „Annahmen“.
* Die Energiepreise lassen sich direkt auf der Seite ändern. Dauerhaft änderst du sie in `scraper/config.json`.

## Einrichtung (einmalig, ca. 10 Minuten)

### 1. GitHub-Repository anlegen
1. Lege auf github.com ein neues Repository an, z. B. `wohnungsradar` (**privat** empfohlen).
2. Lade alle Dateien aus diesem Ordner hoch, z. B. per „Add file → Upload files“ und dann alle Dateien und Ordner hineinziehen.
   **Wichtig:** Der versteckte Ordner `.github/workflows/` muss mit hochgeladen werden.
   Wenn der Upload ihn nicht mitnimmt, lege die Datei `.github/workflows/taeglich.yml` per „Add file → Create new file“ an und füge den Inhalt ein.
3. Öffne im Repository **Settings → Actions → General → Workflow permissions** und wähle „Read and write permissions“. Danach „Save“.

### 2. Netlify verbinden
Die Netlify-Seite **wohnungsradar-dortmund-sued** ist bereits in deinem Netlify-Konto angelegt.

**Weg A (empfohlen): Netlify direkt mit GitHub verknüpfen**
1. Öffne https://app.netlify.com/projects/wohnungsradar-dortmund-sued
2. Gehe zu **Project configuration → Build & deploy → Link repository** und wähle dein GitHub-Repo.
3. Lass den Build command leer und trage als Publish directory `site` ein. Diese Werte stehen auch schon in `netlify.toml`.

Danach veröffentlicht Netlify die Seite bei jedem täglichen Commit automatisch neu.

**Weg B (ohne Verknüpfung): Veröffentlichung aus der GitHub Action**
1. Erstelle in Netlify unter **User settings → Applications → Personal access tokens** ein Token.
2. Lege im GitHub-Repo unter **Settings → Secrets and variables → Actions** zwei Secrets an:
   * `NETLIFY_AUTH_TOKEN` = das Token
   * `NETLIFY_SITE_ID` = `dada19b5-303a-47b4-b5e3-4c311e9b1792`

### 3. Ersten Lauf starten
Gehe im Repository auf **Actions → „Wohnungen täglich abrufen“ → Run workflow**. Danach läuft die Suche täglich um 06:17 Uhr (Winterzeit).
Die Seite ist dann unter https://wohnungsradar-dortmund-sued.netlify.app erreichbar.

Hinweis: GitHub pausiert geplante Läufe nach 60 Tagen ohne Aktivität im Repo. Die täglichen Commits zählen als Aktivität, das sollte also nicht passieren.

## Anpassen
* **Suchkriterien und Preise** stehen in `scraper/config.json`.
* **Zugriffsschutz:** Die Seite ist für Suchmaschinen gesperrt (noindex), aber für alle mit dem Link öffentlich.
  Einen Passwortschutz bietet Netlify unter *Project configuration → Access & security → Visitor access* (je nach Tarif).

## Fair bleiben
Der Scraper läuft einmal täglich, legt Pausen von 3–6 Sekunden ein und gibt sich mit einem ehrlichen User-Agent zu erkennen.
Er umgeht keine Sperren. Lehnt ein Portal den Abruf ab, steht in der Seite unter „Quellenstatus“ „blockiert“, und du nutzt dort den Suchlink.
Beachte, dass die AGB von ImmoScout24, Immowelt und Kleinanzeigen automatisierte Abrufe untersagen. Nutze das Tool daher nur privat und für dich selbst.
