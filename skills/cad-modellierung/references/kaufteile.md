# Kaufteile nach Herstellerdaten nachbauen

Für Teile, die man kauft statt fertigt (Spannelemente, Gelenkarme, Normteile ohne Toolbox, Motoren, Griffe). Ziel: ein Modell, das in Anschlussmaßen und Bauraum stimmt und erkennbar aussieht. Es ersetzt keine Herstellerdaten.

## Ablauf

1. **Herstellerdaten suchen, nicht schätzen.** Erst prüfen, ob der Hersteller selbst ein CAD-Modell anbietet (STEP im Downloadbereich, CADENAS/PARTcommunity, TraceParts). Gibt es eins: dem Nutzer den Link nennen. Herunterladen nur nach seiner Zustimmung, dann `import` im Bauplan.
2. **Typ wählen nach Einbaumaß**, nicht nach dem Foto oder dem Link des Nutzers. Aus dem Datenblatt die Tabelle der Größen holen (Längen, Gewinde, Hub, Last). Dann rechnen, ob die Größe den Einbau erfüllt, mit Reserve:
   - Gelenkarm: Abstand Fußpunkt → Zielpunkt ≤ L1 + L2, ohne Strecklage, also höchstens etwa 95 %.
   - Spanner: Spannhöhe und Hub.
   - Bei Grenzfällen die nächste Größe nehmen und das sagen. Beispiel HOLEX 442114: Typ 240 (L1 110, L2 101) reicht für 214 mm nicht, gewählt wurde Typ 290 (L1 149, L2 129).
3. **Pflichtmaße exakt** aus dem Datenblatt: Anschlussgewinde, Anschlussflächen, Längen zwischen den Gelenk- bzw. Anschlusspunkten, Hauptdurchmesser. Diese Maße als `parameter` anlegen.
4. **Sichtbare Form** aus Produktfoto oder Zeichnung des Herstellers: Proportionen über bekannte Maße skalieren (z. B. Armlänge im Bild = L1). Rundungen, Griffe und Gehäuse vereinfacht, aber erkennbar. Für 3D-Gelenke: Kugelzapfen als Kugel in Pfanne mit Schlitz, Klemmmutter als Sechskant oder Sterngriff.
5. **Je Bauteil ein Plan**, dann Unterbaugruppe mit `modell.py baugruppe` (Lage der Gelenkpunkte rechnen, nicht schieben). Farben nach Foto (`schwarz`, `stahl`).
6. **Einsetzen** in die Kundenbaugruppe über `basis` + `entfernen` (Platzhalter raus) + `teile`. Kollisionsbericht lesen. Gewollte Durchdringungen (Gewinde im Kernloch, Kugel in Pfanne) in `kollisionen_erlaubt` eintragen, alle anderen beheben.
7. **Offen kennzeichnen**, im Befund und in der Übergabe:
   - Welche Maße aus dem Datenblatt stammen.
   - Welche nur aus dem Foto geschätzt sind.
   - Welche Stellung des Arms bzw. welcher Hub gewählt wurde.

## Benennung

Teile `<Hersteller> <Bestellnummer> <Bauteil>` (z. B. `HOLEX 442114-290 Arm L1`), Unterbaugruppe `<Hersteller> <Produkt> <Bestellnummer>`. Eigenschaft `Benennung` = Katalogbezeichnung, damit sie in der Stückliste erscheint.

## Nicht tun

- Keine Herstellermaße erfinden. Fehlt ein Maß, schätzen und als geschätzt kennzeichnen.
- Keine Logos oder Markennamen ins Modell gravieren.
- Kein Modell als Original des Herstellers ausgeben.
