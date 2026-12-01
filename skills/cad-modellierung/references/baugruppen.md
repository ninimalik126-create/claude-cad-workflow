# Baugruppen in SolidWorks

`python -I scripts/modell.py baugruppe <baugruppe.json> [--ordner <pfad>]` baut aus fertigen Teilen eine SolidWorks-Baugruppe oder ändert eine vorhandene. Ausgabe: `<name>.SLDASM`, `<name>-bericht.json`, `<name>-vorschau.png`.

## Baugruppenplan

```json
{
  "name": "Vorrichtung mit Gelenkarm",
  "ordner": ".",
  "basis": "Original/Vorrichtung.SLDASM",
  "entfernen": ["3D-Gelenkarm"],
  "teile": [
    {"datei": "Grundplatte.SLDPRT", "lage": [0, 0, 0]},
    {"datei": "Gelenkarm.SLDASM", "lage": [20, 2118.4, 929.3], "z": [0, -0.26, 0.97], "farbe": "schwarz"},
    {"datei": "Bolzen.SLDPRT", "lage": [12, 0, 20], "drehen": [["X", 90], ["Z", 30]], "farbe": "stahl"}
  ],
  "eigenschaften": {"Benennung": "Vorrichtung mit Gelenkarm"},
  "kollisionen_erlaubt": ["Gewindestift"]
}
```

| Feld | Bedeutung |
|---|---|
| `name` | Dateiname der Baugruppe |
| `ordner` | Ausgabeordner, relativ zum Plan (Standard: Ordner des Plans) |
| `basis` | optional: vorhandene Baugruppe als Ausgang. Sie wird **kopiert**, das Original bleibt unverändert |
| `entfernen` | Namensteile von Komponenten der Basis, die raus sollen – auch unterdrückte Platzhalter mit toten Pfaden |
| `teile[].datei` | Teil oder Unterbaugruppe (.SLDPRT/.SLDASM), relativ zum Plan |
| `teile[].lage` | Ursprung des Teils in der Baugruppe, mm |
| `teile[].drehen` | Drehungen um die **globalen** Achsen, in dieser Reihenfolge, Grad |
| `teile[].z`, `teile[].x` | statt `drehen`: Richtung der Teil-Z-Achse (und optional der X-Achse) in der Baugruppe |
| `teile[].farbe` | Name (`schwarz`, `stahl`, `alu`, `messing`, `rot`, `blau`, `gruen`, `gelb`, `weiss`, `grau`, `orange`) oder `[r, g, b]`; gilt nur in der Baugruppe, die Teiledatei bleibt unverändert |
| `eigenschaften` | Dateieigenschaften der Baugruppe (Benennung, Zeichnungsnummer …) |
| `kollisionen_erlaubt` | Namensteile, deren Durchdringung gewollt ist (z. B. Gewindestifte im Kernloch) |

Alle Komponenten werden fixiert. Bewegliche Verknüpfungen setzt das Skript nicht – die Lage steht im Plan und lässt sich dort ändern.

## Prüfung im Lauf

- **Kollisionen** (Interferenzprüfung von SolidWorks, Berührung zählt nicht): jede Durchdringung ist ein Fehler, außer sie steht in `kollisionen_erlaubt` oder ist als Gewindeeingriff erkannt (Bolzen, Schraube, Stift, Zapfen gegen Kernloch – kosmetische Gewinde haben Kernlochmaß).
- **Fehlende Dateien**: Komponenten, deren Datei nicht gefunden wird.
- **Toolbox-Normteile**: werden gemeldet. Der Empfänger braucht dieselbe SolidWorks-Toolbox oder Kopien der Teile im Ordner.

## Lage bestimmen

- Am einfachsten über Anschlussflächen: Ursprung des Teils auf die Anlagefläche des Gegenstücks legen, Achsen über `z`/`x` ausrichten.
- Lage einer vorhandenen Komponente auslesen: `../iso-gps-bemassung/scripts/cad/cad.py analysieren <baugruppe.SLDASM>` – liefert je Komponente `lage_mm` und `drehung` (Zeilen = Bilder der Teilachsen X, Y, Z).
- Reichweiten prüfen, bevor gebaut wird (siehe `kaufteile.md`): Ein Arm, der den Zielpunkt rechnerisch nicht erreicht, wird nicht passend gedreht.

## Weitergeben

- Alle Dateien (Baugruppe, Teile, Zeichnungen) in **einen** Ordner legen. SolidWorks sucht Referenzen auch im Ordner der Baugruppe.
- Gespeicherte Pfade auf den eigenen Ordner umbiegen (`ISldWorks.ReplaceReferencedDocument`), sonst stehen lokale Pfade des Erstellers in den Dateien.
- Ältere SolidWorks-Version beim Empfänger: SolidWorks 2024 und neuer speichern über `IAdvancedSaveAsOptions.SaveAsPreviousVersion` (2025 = 18000, 2024 = 17000) mitsamt Referenzen in einen neuen Ordner. Jede Zeichnung braucht dabei einen eigenen Zielordner, weil schon vorhandene Referenzdateien nicht überschrieben werden; danach zusammenführen und die Pfade umbiegen.
