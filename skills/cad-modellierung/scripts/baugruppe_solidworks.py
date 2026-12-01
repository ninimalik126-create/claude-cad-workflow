"""Baugruppe in SolidWorks aus einem Baugruppenplan (JSON) bauen oder eine vorhandene ändern.

Aufruf über modell.py:  python -I modell.py baugruppe <plan.json> [--ordner <pfad>]

Plan:
{
  "name": "Halter komplett",                 Dateiname der Baugruppe (.SLDASM)
  "ordner": ".",                             Ausgabeordner (relativ zum Plan), Standard: Ordner des Plans
  "basis": "Vorhandene.SLDASM",              optional: vorhandene Baugruppe als Ausgang – wird KOPIERT,
                                             das Original bleibt unverändert
  "entfernen": ["Platzhalter"],              optional: Komponenten der Basis (Namensteil), auch unterdrückte
  "teile": [
    {"datei": "Platte.SLDPRT", "lage": [0, 0, 0], "fix": true},
    {"datei": "Bolzen.SLDPRT", "lage": [20, 0, 10], "drehen": [["X", 90]], "farbe": "stahl"},
    {"datei": "Arm.SLDPRT", "lage": [0, 0, 50], "z": [0, 0.6, 0.8], "x": [1, 0, 0]}
  ],
  "eigenschaften": {"Benennung": "…"},
  "kollisionen_erlaubt": ["Bolzen"]          optional: Namensteile, deren Durchdringung gewollt ist
}

Lage: 'lage' = Ursprung des Teils in der Baugruppe (mm). Drehung entweder 'drehen' (Liste von [Achse, Grad]
um die globalen Achsen, in dieser Reihenfolge) oder 'z' (+ optional 'x'): Richtung der Teil-Z- bzw. X-Achse.
Alle Komponenten werden fixiert (keine Verknüpfungen) – die Lage steht im Plan. Farben gelten nur in der
Baugruppe (Komponentenfarbe), die Teiledateien bleiben unverändert.

Bericht: Komponenten, Kollisionen (Volumen), fehlende Dateien, Fehlerzahl. Kollisionen zählen als Fehler,
außer sie betreffen 'kollisionen_erlaubt' oder sind als Gewindeeingriff erkannt.
"""
import json
import math
import os
import shutil
import sys

HIER = os.path.dirname(os.path.abspath(__file__))
CAD = os.path.join(os.path.dirname(os.path.dirname(HIER)), "iso-gps-bemassung", "scripts", "cad")
sys.path.insert(0, HIER)
sys.path.insert(0, CAD)

import pythoncom  # noqa: E402
from win32com.client import VARIANT  # noqa: E402

from cad_basis import MM, CadFehler, M, liste  # noqa: E402
from cad_solidworks import FARBEN, NUL, SolidWorks, byref_int  # noqa: E402

VORLAGE_BAUGRUPPE = 9  # swDefaultTemplateAssembly


def _arr(werte):
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(x) for x in werte])


def _norm(v):
    n = math.sqrt(sum(c * c for c in v)) or 1.0
    return [c / n for c in v]


def _kreuz(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _drehmatrix(schritte):
    """Produkt der Drehungen um globale Achsen (Reihenfolge wie angegeben) als 3×3 (Spalten = Bilder der
    Teilachsen)."""
    R = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    for achse, grad in schritte:
        w = math.radians(grad)
        c, s = math.cos(w), math.sin(w)
        D = {"X": [[1, 0, 0], [0, c, -s], [0, s, c]], "Y": [[c, 0, s], [0, 1, 0], [-s, 0, c]],
             "Z": [[c, -s, 0], [s, c, 0], [0, 0, 1]]}[str(achse).upper()]
        R = [[sum(D[i][k] * R[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    return R


def transformation(t):
    """Teil-Eintrag -> 16 Werte für MathUtility.CreateTransform (Zeilen = Bilder der Teilachsen X, Y, Z)."""
    if t.get("z"):
        z = _norm(t["z"])
        hilfe = t.get("x") or ([1, 0, 0] if abs(z[0]) < 0.9 else [0, 1, 0])
        y = _norm(_kreuz(z, hilfe))
        x = _kreuz(y, z)
    else:
        R = _drehmatrix(t.get("drehen", []))
        x, y, z = [R[i][0] for i in range(3)], [R[i][1] for i in range(3)], [R[i][2] for i in range(3)]
    p = t.get("lage", [0, 0, 0])
    return x + y + z + [c / MM for c in p] + [1.0, 0, 0, 0]


def bauen(plan_pfad, ordner=None):
    plan_pfad = os.path.abspath(plan_pfad)
    basis = os.path.dirname(plan_pfad)
    plan = json.load(open(plan_pfad, encoding="utf-8"))
    pfad = lambda p: os.path.normpath(p if os.path.isabs(p) else os.path.join(basis, p))  # noqa: E731
    aus = pfad(ordner or plan.get("ordner", "."))
    os.makedirs(aus, exist_ok=True)
    ziel = os.path.join(aus, plan["name"] + ".SLDASM")
    bericht = {"cad": "solidworks", "baugruppe": ziel, "fehler": 0, "schritte": [], "warnungen": []}

    def schritt(ok, info):
        bericht["schritte"].append({"ok": bool(ok), "info": info})
        if not ok:
            bericht["fehler"] += 1

    a = SolidWorks()
    a.verbinden()
    sw = a.sw
    if plan.get("basis"):
        quelle = pfad(plan["basis"])
        if os.path.normcase(quelle) != os.path.normcase(ziel):
            a._dokument_freigeben(ziel)
            shutil.copy2(quelle, ziel)
        asm = a.oeffnen(ziel)
        schritt(True, f"Basis {os.path.basename(quelle)} kopiert")
    else:
        a._dokument_freigeben(ziel)
        asm = sw.NewDocument(sw.GetUserPreferenceStringValue(VORLAGE_BAUGRUPPE), 0, 0, 0)
        if asm is None:
            raise CadFehler("SolidWorks konnte keine Baugruppe anlegen (Baugruppenvorlage prüfen)")
    titel = M(asm, "GetTitle")

    for teil in plan.get("entfernen", []):
        weg = []
        for c in liste(asm.GetComponents(True)) or []:
            name = M(c, "Name2")
            if teil in name:
                asm.ClearSelection2(True)
                if asm.Extension().SelectByID2(M(c, "GetSelectByIDString"), "COMPONENT", 0, 0, 0, False, 0,
                                               NUL(), 0):
                    asm.EditDelete()
                    weg.append(name)
        schritt(bool(weg), f"entfernt: {', '.join(weg)}" if weg else f"keine Komponente mit '{teil}' gefunden")

    mu = sw.GetMathUtility()
    neu = []
    for t in plan.get("teile", []):
        datei = pfad(t["datei"])
        if not os.path.exists(datei):
            schritt(False, f"Datei fehlt: {datei}")
            continue
        typ = 2 if datei.lower().endswith(".sldasm") else 1
        offen = sw.GetOpenDocumentByName(datei) is not None
        sw.OpenDoc6(datei, typ, 1, "", byref_int(), byref_int())  # AddComponent5 braucht das Teil geöffnet
        sw.ActivateDoc3(titel, False, 0, byref_int())
        c = asm.AddComponent5(datei, 0, "", False, "", 0, 0, 0)
        if c is None:
            schritt(False, f"{os.path.basename(datei)} nicht eingefügt")
            continue
        c.Transform2 = mu.CreateTransform(_arr(transformation(t)))
        if t.get("farbe"):
            f = t["farbe"]
            rgb = FARBEN.get(str(f).lower()) if isinstance(f, str) else [x / 255 if max(f) > 1 else x for x in f]
            if rgb is None:
                schritt(False, f"Farbe '{f}' unbekannt ({', '.join(FARBEN)})")
            else:
                c.SetMaterialPropertyValues2(_arr(list(rgb) + [1.0, 1.0, 0.5, 0.4, 0.0, 0.0]), 1, NUL())
        if not offen:
            a._merken(datei)  # 'cad.py schliessen' schließt es wieder
        neu.append(c)
        schritt(True, f"{M(c, 'Name2')} bei {t.get('lage', [0, 0, 0])}")
    asm.EditRebuild3()
    asm.ClearSelection2(True)
    for c in liste(asm.GetComponents(True)) or []:  # alles fixieren: die Lage kommt aus dem Plan
        c.Select4(True, NUL(), False)
    asm.FixComponent()
    asm.ClearSelection2(True)

    cpm = asm.Extension().CustomPropertyManager("")
    for k, v in plan.get("eigenschaften", {}).items():
        cpm.Add3(k, 30, str(v), 2)
    try:
        asm.ShowNamedView2("*Isometrisch", 7)
        asm.ViewZoomtofit2()
    except Exception:
        pass
    ok = asm.Extension().SaveAs3(ziel, 0, 1, NUL(), NUL(), byref_int(), byref_int())
    a._merken(ziel)
    schritt(ok, f"gespeichert: {ziel}")

    analyse = a._baugruppe(asm, ziel)
    erlaubt = plan.get("kollisionen_erlaubt", [])
    bericht["komponenten"] = [{"name": k["name"], "datei": os.path.basename(k["datei"]), "lage_mm": k.get("lage_mm")}
                              for k in analyse["komponenten"]]
    bericht["kollisionen"] = analyse["kollisionen"]
    for k in analyse["kollisionen"]:
        if "fehler" in k:
            bericht["warnungen"].append(k["fehler"])
        elif k.get("hinweis") or any(e in n for e in erlaubt for n in k["komponenten"]):
            bericht["warnungen"].append(f"Kollision (erlaubt): {' / '.join(k['komponenten'])}, "
                                        f"{k['volumen_mm3']} mm³")
        else:
            schritt(False, f"Kollision: {' / '.join(k['komponenten'])}, {k['volumen_mm3']} mm³")
    for f in analyse["fehlende"]:
        schritt(False, f"Datei fehlt: {f}")
    if analyse["normteile_toolbox"]:
        bericht["warnungen"].append("Toolbox-Normteile (Empfänger braucht die SolidWorks-Toolbox oder Kopien): "
                                    + ", ".join(analyse["normteile_toolbox"]))
    if plan.get("bild", True):
        png = os.path.splitext(ziel)[0] + "-vorschau.png"
        if asm.Extension().SaveAs3(png, 0, 1, NUL(), NUL(), byref_int(), byref_int()):
            bericht["vorschau"] = png
    return bericht


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(bauen(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None), ensure_ascii=False, indent=1))
