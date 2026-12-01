# 15 CAD-Arbeitsablauf (SolidWorks, FreeCAD, Inventor, CATIA V5)

Arbeitet der Nutzer mit einem 3D-CAD, läuft alles **im CAD**: Claude liest das 3D-Teil aus, legt das Tolerierungskonzept fest und erzeugt die native Zeichnung (bearbeitbar, mit echten CAD-Maßen, Toleranzrahmen, Bezügen, Oberflächenzeichen, Schriftfeld). Ohne CAD läuft der neutrale Weg über `scripts/zeichnung.py` (14-generator.md).

## Welcher Weg?

```
python -I scripts/cad/cad.py erkennen
```

| Situation | Weg |
|---|---|
| Nutzer nennt eine `.SLDPRT` / `.FCStd` / `.ipt` / `.CATPart` oder arbeitet erkennbar im CAD, Adapter installiert | **CAD-Weg** |
| Teil wurde mit dem Skill `cad-modellierung` gebaut | **CAD-Weg** im selben Programm |
| CAD-Zeichnung (`.SLDDRW` / `.idw` / `.CATDrawing`) soll geprüft werden | `cad.py export <zeichnung>` → PDF → `/zeichnung-pruefen` |
| Kein CAD, nur Beschreibung/Skizze/Maße | neutraler Generator |
| CAD vorhanden, aber Nutzer will nur Beratung | Tolerierungskonzept + Eintrageliste für das CAD |

Adapterstand:

| CAD | Stand | Umfang |
|---|---|---|
| SolidWorks (2020+; getestet 2026 dt.) | **getestet** | Analyse von Teilen **und Baugruppen**, Zeichnung neu oder **vorhandene überarbeiten** (Firmenblatt bleibt), Modellansichten (Normrichtung oder Blickrichtung, drehen, verdeckte Kanten), **Schnitte** (voll, Stufenschnitt), **Einzelheiten**, **Ausbrüche**, Mittellinien, Maße (Abstand, ⌀, Kanten, Punkte, **Bohrungsangaben**) mit Sollwertprüfung gegen die Analyse, Toleranzen (±, Abmaße, ISO-Passung, TED, Hilfsmaß, Ersatztext), **Prüfmaße**, Toleranzrahmen, Bezüge, Oberflächen und **Sammelangabe**, Hinweise und Hinweislinien, **Stückliste** und **Positionsnummern**, Schriftfeldtexte, Überlappungsprüfung, SLDDRW, PDF, DXF |
| FreeCAD 1.1 (TechDraw) | **getestet** | Analyse, Blatt mit deutschem ISO-7200-Schriftfeld, Ansichten, Mittellinien (Bohrungen, Wellen, Bögen ≥ 180°), Maße (Abstand, ⌀ längs und Stirnansicht mit Hinweislinie, Punkte, Radius), Toleranzen (±, Abmaße, ISO-Passung mit Abmaßen über `passung.py`, TED, Hilfsmaß, Ersatztext), Toleranzrahmen, Bezüge, Oberflächen, Hinweise, FCStd, PDF, DXF. Rahmen/Bezüge/Oberflächen sind Symbole mit Hinweislinie (nicht an Kanten gebunden). |
| Autodesk Inventor | ungetestet | wie SolidWorks über die Inventor-API; beim ersten Einsatz Protokoll genau prüfen |
| CATIA V5 | ungetestet, teilautomatisch | Analyse, Blatt, Ansichten, Hinweise; Maße/Toleranzen als **Eintrageliste** (V5-Automation gibt generierte Kanten nicht heraus) |
| NX, Creo, Fusion, Solid Edge | kein Adapter | neutraler Weg + Eintrageliste aus dem Tolerierungskonzept; STEP/PDF des Nutzers für Geometrie |

Voraussetzungen: Windows, Python; für SolidWorks/Inventor/CATIA COM-Schnittstelle und `pywin32`. FreeCAD braucht nichts weiter (eigener Prozess, ca. 30 s je Zeichnung).

**Ansichtsrichtungen** (`richtung`) bedeuten in allen Adaptern dasselbe, wenn das Teil aus dem Bauplan stammt: Z ist oben, `vorne` = Blick auf die −Y-Seite, `oben` = Blick von +Z, `rechts` = Blick von +X, `iso` von (+X, −Y, +Z). SolidWorks-Teile aus dem Bauplan enthalten dafür benannte Ansichten „Plan vorne“ …, die der Adapter vorrangig nimmt; bei anderen SolidWorks-Teilen gelten die SolidWorks-Normansichten (Y oben). FreeCAD akzeptiert zusätzlich `{"blick": [x, y, z], "x": [x, y, z]}`.

**Flächen-IDs** gelten nur für die Analyse im jeweiligen Programm (FreeCAD und SolidWorks nummerieren unterschiedlich) – vor jedem Auftrag im Zielprogramm analysieren.

## Ablauf CAD-Weg

1. **Analysieren:** `python -I scripts/cad/cad.py analysieren <teil> -o <teil>-merkmale.json`
   Liefert jede Fläche mit ID (`F1` …), Typ, Lage und Maß in mm, plus `merkmale` (Rotationsteil, Achsen, Durchmesser). Die IDs bleiben gültig, solange das Teil nicht umkonstruiert wird; nach Änderungen neu analysieren.
2. **Verstehen:** Flächen den Funktionen zuordnen (Lagersitz, Anlage, Zentrierung …). Unklares beim Nutzer erfragen (siehe /tolerieren).
3. **Tolerierungskonzept** wie gewohnt (Bezüge, Passungen mit `passung.py`, Rahmen, Oberflächen).
4. **Auftrag schreiben** (JSON, Format unten), neben das Teil oder in einen Projektordner. Pfade unter ~250 Zeichen (SolidWorks-Grenze).
5. **Zeichnen:** `python -I scripts/cad/cad.py zeichnen <auftrag.json>` → Protokoll (JSON) mit jedem Schritt; `fehler` muss 0 sein.
6. **Sichtprüfung:** Das erzeugte PDF mit dem Read-Werkzeug ansehen und gegen 13-pruefliste.md prüfen (Überlappungen, Lage der Maße, Hinweislinien auf der richtigen Fläche). Positionen im Auftrag anpassen, erneut zeichnen. Vorher `cad.py schliessen`, damit keine alten Dokumente offen sind.
7. Ergebnis: Pfad der CAD-Zeichnung + PDF an den Nutzer. Die Zeichnung ist im CAD voll editierbar.

Das Teil selbst wird nie gespeichert. Schriftfeld-Eigenschaften, die das Blattformat aus dem Modell liest ($PRPSHEET), werden nur im geöffneten Teil gesetzt – soll das dauerhaft sein, den Nutzer fragen und im CAD speichern.

## Merkmalsmodell (Analyse-Ausgabe)

```json
{"cad": "solidworks", "einheit": "mm", "werkstoff": "...", "masse_kg": 0.094,
 "huelle_mm": [xmin, ymin, zmin, xmax, ymax, zmax],
 "flaechen": [
   {"id": "F1", "typ": "ebene", "normale": [-1, 0, 0], "normale_achse": "-X", "x": 0.0, "lage": 0.0, "flaeche_mm2": 254.5},
   {"id": "F5", "typ": "zylinder", "art": "aussen", "d": 25.0,
    "achse": {"punkt": [0, 0, 0], "richtung": [1, 0, 0], "name": "X"}, "bereich": [20.0, 40.0]},
   {"id": "F2", "typ": "kegel", "art": "aussen", "halber_winkel_grad": 45.0, "bereich": [0.0, 1.0], "achse": {...}}],
 "merkmale": {"rotationsteil": true, "achsen": [...], "durchmesser": [{"art": "aussen", "d": 16.0}, ...]}}
```
- `normale` zeigt aus dem Material heraus. `art`: `aussen` = Welle/Bund, `innen` = Bohrung.
- `bereich`: Ausdehnung entlang der Achse (mm, in Achsrichtung gemessen).

## Zeichnungsauftrag

Blattkoordinaten im Auftrag: **mm, Ursprung links unten, y nach oben** (CAD-Konvention; anders als beim neutralen Generator). A3 quer = 420 × 297. Das SolidWorks-ISO-Schriftfeld belegt rechts unten etwa x 230–410, y 10–80.

```json
{
  "cad": "solidworks",
  "teil": "Welle.SLDPRT",
  "ausgabe": {"name": "MF-1001-01", "ordner": ".", "pdf": true, "dxf": false},
  "blatt": {"format": "A3", "massstab": "2:1", "vorlage": null, "blattformat": null},
  "eigenschaften": {"Benennung": "...", "Zeichnungsnummer": "...", "Werkstoff": "...", "Masse": "auto",
                    "Gezeichnet": "...", "Geprueft": "...", "Genehmigt": "...", "Datum": "JJJJ-MM-TT",
                    "Index": "A", "Eigentuemer": "..."},
  "ansichten": [{"id": "V", "richtung": "vorne", "pos": [200, 175], "massstab": null}],
  "mittellinien": "auto",
  "masse": [...], "bezuege": [...], "rahmen": [...], "oberflaechen": [...], "hinweise": [...]
}
```
- `blatt.vorlage` (.drwdot / .idw-Vorlage) und `blatt.blattformat` (.slddrt) für Firmenvorlagen; sonst CAD-Standard „ISO“ der installierten Sprache. **Firmenvorlage nutzen, wenn vorhanden** – das Standard-Schriftfeld von SolidWorks enthält Texte wie „Zeichnung nicht skalieren“, die nicht ISO 7200 entsprechen.
- `richtung`: `vorne`, `hinten`, `oben`, `unten`, `links`, `rechts`, `iso` (Modellansichten des CAD).
- `mittellinien: "auto"`: für jede Rotationsachse, die in der Ansichtsebene liegt, eine durchgehende Mittellinie.

**Maße** (`masse`):

| typ | Felder | Wirkung |
|---|---|---|
| `abstand` | `von`, `bis` (Flächen-IDs, Ebenen in Kantenansicht), `lage` (`unten`/`oben`/`links`/`rechts`), `abstand` (mm Papier vom Ansichtsrand) oder `pos` [x, y] | Längenmaß zwischen zwei Flächen |
| `durchmesser` | `flaeche` (Zylinder), `bei` (axiale Lage in mm, Standard Mitte), `textpos` | ⌀ in Längsansicht (zwischen den Mantellinien) oder Stirnansicht (Kreis) |
| `punkte` | `a`, `b` (Modellpunkte mm auf den Kanten), `pos` | freies Maß zwischen zwei Kanten |
| `kante` / `radius` | `punkt` (Modellpunkt auf Kreis/Bogen), `pos` | Radius/Durchmesser einer Kante |

Gemeinsame Felder: `id` (für Bezüge/Rahmen), `ansicht`, `tol` (`"g6"`, `"H7"`, `"±0,05"`, `"+0,1/-0,05"`), `abmasse` (Passung mit Abmaßen, Standard true), `ted`, `hilfsmass`, `vor`, `nach` (z. B. `"Ⓔ"`), `text` (Ersatztext, z. B. `"M16"`).

**Bezüge** (`bezuege`): `buchstabe`, `an` (Maß-ID → Achsbezug in Verlängerung der Maßlinie) **oder** `flaeche` (Bezugsfläche), `versatz` [dx, dy] mm, `seite` (`oben`/`unten`).

**Toleranzrahmen** (`rahmen`): `zellen` (wie im Generator: `["lauf", "0,02", "A-B"]`, `["position", "⌀0,1 Ⓜ", "A", "B", "C"]`, mehrzeilig als Liste von Listen), `an` (Maß-ID → abgeleitetes Element/Achse) **oder** `flaeche` (+ `bei`, `anteil` 0…1 für Ebenen, `seite`), `versatz` / `pos`, `darueber` (z. B. `"4× ⌀6,6"`).

**Oberflächen**: `text` (`"Ra 0,8"`), `art` (`abtragen`/`beliebig`/`ohne`), `flaeche` + `bei`, `versatz`, `verfahren`.

**Hinweise**: `text` (Liste von Zeilen), `pos` [x, y] mm.

Sonderzeichen wie im Generator: `⌀ Ⓜ Ⓛ Ⓟ Ⓔ Ⓕ Ⓣ □ ⌴ ⌵ ↧ ± °` bzw. `{D}`, `{M}` … – der Adapter setzt sie in CAD-Symbolcodes um.

## Erweiterungen (SolidWorks, seit 0.5.0)

**Vorhandene Zeichnung überarbeiten** (Firmenvorlage, die nur in der Zeichnung steckt):
```json
"blatt": {"zeichnung": "Original/Grundplatte.SLDDRW", "massstab": "1:2",
          "loesch_texte": ["alter Hinweis"], "tabellen_behalten": false}
```
Die Zeichnung wird nach `ausgabe` kopiert. Ansichten, Maße, Bezüge, Rahmen, Oberflächen und Tabellen (alte Stücklisten) werden gelöscht. Notizen bleiben, weil Schriftfeldtexte Notizen sind, außer ihr Text steht in `loesch_texte`.
`blatt.format` kennt `A4` (hochkant), `A4Q` (quer), `A3` … `A0`.

**Teilekopie** (wenn die Zeichnung mit den 3D-Dateien weitergegeben wird): `"teil_kopie": {"gewinde": [{"feature": "M8x1.25 Gewindebohrung1", "tiefe": 10}], "eigenschaften": {"Werkstoff": "EN AW-6082 T6"}, "farbe": "alu"}`. Das Teil wird in den Ausgabeordner kopiert und dort geändert; das Original bleibt.

**Ansichten** (`ansichten[]`, alle mit `id`, `pos` [mm], optional `massstab`, `drehen` [Grad], `hlv` [true = verdeckte Kanten gestrichelt, false = entfernt], `label_pos` [mm]):

| typ | Felder | Wirkung |
|---|---|---|
| `modell` (Standard) | `richtung` (`vorne` …) **oder** `normale` [x, y, z] (+ optional `rechts`) | Modellansicht. `normale` = Blickrichtung zum Betrachter, unabhängig davon, wie das Modell im Raum liegt (Baugruppen: Grundplatte unten!) |
| `schnitt` | `von` (Ansicht), `durch` [Modellpunkt mm] + `blatt` (`senkrecht`/`waagrecht`) + `halblaenge`, **oder** `linie` [[Modellpunkte]] für Stufenschnitte; `label`, `umkehren`, `optionen` | Schnittansicht. `umkehren` dreht die Blickrichtung |
| `detail` | `von`, `mitte` [Modellpunkt], `r` [mm Modell], `massstab` (Std. 2:1), `label`, `probe` [Modellpunkt auf einer sichtbaren Kante der Einzelheit] | Einzelheit. `probe` macht die Lage der Maße in der Einzelheit sicher |
| `ausbruch` | `in` (Ansicht), `mitte` + `r` **oder** `rechteck` [[p1], [p2]], `tiefe` [mm] | Teilschnitt in einer bestehenden Ansicht |

**Maße** – zusätzlich:
- `pruef: true` macht ein **Prüfmaß** (ovaler Rahmen, ISO 129-1). Regel: nur tolerierte Funktionsmaße (Passungen, ±-Maße, Maße mit Form-/Lagetoleranz), **keine** Maße unter Allgemeintoleranz.
- `soll` (mm) bzw. automatisch aus der Analyse (⌀ einer Zylinderfläche, Abstand paralleler Ebenen): weicht der gemessene Wert ab (Toleranz `soll_tol`, Std. 0,005), wird das Maß wieder gelöscht und als Fehler gemeldet. So fallen Maße an Nachbarkanten auf (z. B. ⌀6,65 an einer Bohrungsfase statt ⌀6,6).
- `typ: "bohrung"`: `punkt` (auf der Bohrungskante), `pos`, dazu `gewinde` + `gewindetiefe`, `d` (Kernloch/Bohrung) + `tiefe`, `durch`, `anzahl`, `senkung` {`d`, `winkel`}, `flachsenkung` {`d`, `tiefe`} → Hinweis mit Hinweislinie, Text waagrecht, z. B. „4× M8 ↧10“ mit „⌀6,8 ↧13“ darunter. Der Durchmesser der getroffenen Kante wird gegen `d` bzw. den Gewinde-Nenndurchmesser geprüft.

**Weitere Einträge**
- `beschriftungen`: Hinweislinie mit Text an `flaeche`, `punkt` oder Maß (`an`), `versatz`/`pos` – z. B. Rändel „DIN 82 - RGE 0,8“, Kantenangaben.
- `sammel_oberflaeche`: `{"text": "Rz 16", "pos": [240, 176], "klammer": 16, "als_notiz": false}` – Sammelangabe nach ISO 21920-1. `als_notiz` setzt den Wert als Notiz neben das Symbol (SolidWorks druckt Rz-Werte im Symbol teils nicht ins PDF).
- `stueckliste`: `{"ansicht": "S", "pos": [160, 74], "typ": "teile"|"oberste"|"eingerueckt", "anker": "unten_links", "spaltenbreiten": [12, 50, 38, 18], "zeilenhoehe": 8, "zeilen": {"6905": {"1": "Rillenkugellager DIN 625 - 61905", "2": "25 × 42 × 9"}}}` – Vorlage und Konfiguration automatisch. `zeilen` überschreibt Zellen der Zeile, die den Suchtext enthält (Spalte als Zahl).
- `positionsnummern`: `{"ansicht": "S", "lage": {"1": [22, 168], "2": [110, 122]}}` – automatisch anlegen, dann je Nummer verschieben. Verdeckte Positionen als Hinweis eintragen („Pos. 4 verdeckt“).
- `format_texte`: `[{"pos": [177, 22], "text": "Vorrichtung"}, {"suche": "$PRPSHEET:\"MASS\"", "text": " "}]` – Schriftfeldtexte im Blattformat ändern.
- `mittellinien: "keine"` schaltet die automatischen Mittellinien ab (bei Baugruppen sinnvoll).
- `ueberlappung_pruefen` (Std. true): grobe Prüfung der Textkästen gegeneinander, gegen fremde Ansichten, Schnitt- und Einzelheitbuchstaben und den Blattrand. Ergebnis als **Warnung** im Protokoll; die Textbreite ist geschätzt, die Sichtprüfung des PDFs bleibt Pflicht.

**Baugruppen:** `teil` darf eine `.SLDASM` sein. `cad.py analysieren <baugruppe>` liefert Komponenten mit Pfad, Lage, unterdrückt/fehlend, Toolbox-Normteile und Kollisionen (Gewindeeingriffe sind markiert). Baugruppen bauen und ändern: Skill `cad-modellierung`, `references/baugruppen.md`.

**Schließen:** `cad.py schliessen` schließt nur Dokumente, die das Plugin selbst geöffnet hat, ohne Speichern. SolidWorks wird nur beendet, wenn das Plugin es gestartet hat und nichts anderes mehr offen ist. Dokumente des Nutzers bleiben immer offen. Eine vom Plugin gestartete, unsichtbar hängende Instanz beendet `schliessen` ebenfalls.

## Platzierungsregeln (aus dem SolidWorks-Test)

- Ansicht so legen, dass oben ≥ 60 mm (Rahmen, Bezüge, Oberflächen) und unten ≥ 40 mm (Maßketten) frei sind.
- Längenmaße einer Kette mit gleichem `abstand` (10), weitere Reihen +10 mm.
- Durchmesser in der Längsansicht mit `bei` mittig auf den Absatz, sodass Bezüge (`an`) und Rahmen (`flaeche` + abweichendes `bei`) nicht kollidieren.
- Rahmen: `versatz` so wählen, dass Hinweislinien sich nicht kreuzen; für Planflächen (Schultern) `anteil` 0,85–0,95, damit der Pfeil auf der Schulterfläche endet.
- Nach jedem Lauf das PDF ansehen; Abstände nachjustieren.

## Fehlerbilder

| Meldung | Ursache / Abhilfe |
|---|---|
| `an Blattpunkt … nichts auswählbar` | Fläche in dieser Ansicht nicht sichtbar (verdeckt, Blickrichtung) → andere Ansicht oder `bei`/`anteil` ändern |
| `Pfad zu lang` | Ausgabeordner kürzer wählen |
| Maß mit falschem Wert im Protokoll | Auswahl hat Nachbarkante getroffen → `bei` verschieben oder `punkte`-Maß verwenden |
| `Fläche … nicht in der Analyse` | Teil wurde geändert → neu analysieren, IDs im Auftrag anpassen |
| Bezug „nicht angehängt“ | Fläche/Maß nicht auswählbar → `flaeche` statt `an` |
| `Maß zeigt X statt Y mm` | Auswahl hat eine Nachbarkante getroffen (Fase, Senkung, Gewindedarstellung) → `bei`/`anteil` ändern, andere Ansicht oder `punkte`-Maß |
| Maße in einer Einzelheit sitzen versetzt | `probe` (Modellpunkt auf einer sichtbaren Kante der Einzelheit) angeben |
| Schnitt schaut in die falsche Richtung / steht auf dem Kopf | `umkehren: true`, danach `drehen` |
| Baugruppe liegt in der Ansicht schief oder auf dem Kopf | `normale` statt `richtung` (Blick von oben auf die Grundplatte) und `drehen` |
| `andere Datei namens … ist offen` | SolidWorks öffnet keine zwei Dateien gleichen Namens – die andere im CAD schließen |
| `SolidWorks läuft, ist aber über COM nicht erreichbar` | unsichtbare Instanz: `cad.py schliessen` (wenn vom Plugin gestartet), sonst SolidWorks selbst beenden |
| Schriftfeldtexte fehlen nach dem Überarbeiten | Notizen, die zum Schriftfeld gehören, nicht in `loesch_texte` aufnehmen |
| alte Stückliste steht noch da | `tabellen_behalten` nicht setzen (Standard: alte Tabellen werden gelöscht) |
| FreeCAD: `keine sichtbare Ecke auf Fläche …` | Fläche steht in dieser Ansicht nicht auf Kante → andere Ansicht |
| FreeCAD: `Mantellinien … nicht sichtbar` | Zylinder verdeckt oder Blick entlang der Achse → Stirnansicht nehmen |
| FreeCAD: Maßzahl/Rahmen überlappen | `pos`/`versatz` anpassen; Protokoll erkennt Überlappungen nicht, darum PDF ansehen |
