"""Bauskript SolidWorks: setzt einen Bauplan als Feature-Baum um (COM, Python + pywin32).

Wird von modell.py aufgerufen: bauen(auftrag) -> Bericht (dict), gleiches Format wie bau_freecad.py.
Getestet mit SolidWorks 2026 (deutsch). Alle Längen der SolidWorks-API sind in Metern.

SolidWorks-Eigenheiten, auf denen das beruht (aus Tests mit der Typbibliothek sldworks.tlb):
- Standardebenen in Baumreihenfolge: vorne = XY (Normale +Z), oben = XZ (+Y), rechts = YZ (+X).
- Skizzenkoordinaten sind Skizzenraum (oben: Skizzen-y = −Z) -> Umrechnung über ModelToSketchTransform.
- Extrusion läuft standardmäßig in Normalenrichtung, Schnitt entgegen. Versatz über den Start-Offset (T0 = 3).
- Eine aktive Auswahl beim STL-Export schreibt nur Teilflächen -> vor jedem Export Auswahl leeren.
- COM-Objekte nie doppelt in O() hüllen.
"""
import math
import os
import sys
import traceback

HIER = os.path.dirname(os.path.abspath(__file__))
CAD = os.path.join(os.path.dirname(os.path.dirname(HIER)), "iso-gps-bemassung", "scripts", "cad")
sys.path.insert(0, HIER)
sys.path.insert(0, CAD)

import pythoncom  # noqa: E402
from win32com.client import VARIANT, Dispatch  # noqa: E402

import bauplan as bp  # noqa: E402
from cad_basis import MM, M, liste, roh  # noqa: E402
from cad_solidworks import NUL, SolidWorks, byref_int, farbe_setzen  # noqa: E402

END_BLIND, END_DURCH, END_MITTE = 0, 1, 6
START_OFFSET = 3
# Benutzereinstellungen für den STL/3MF-Export (werden nach dem Export zurückgesetzt)
STL_EINHEIT, STL_QUALITAET = 211, 78       # swExportStlUnits (0 = mm), swSTLQuality (3 = benutzerdefiniert)
STL_ABWEICHUNG, STL_WINKEL = 2, 3          # swSTLDeviation (m), swSTLAngleTolerance (rad)
PLAN_ANSICHTEN = {  # Blickrichtung (zum Betrachter), Bildschirm-x – gleich wie fc_arbeiter.RICHTUNGEN
    "vorne": ((0, -1, 0), (1, 0, 0)), "hinten": ((0, 1, 0), (-1, 0, 0)),
    "oben": ((0, 0, 1), (1, 0, 0)), "unten": ((0, 0, -1), (1, 0, 0)),
    "rechts": ((1, 0, 0), (0, 1, 0)), "links": ((-1, 0, 0), (0, -1, 0)),
    "iso": ((1, -1, 1), (1, 1, 0)),
}


def m(v):
    return v / MM


class Bau:
    def __init__(self, plan, auftrag):
        self.plan, self.auftrag = plan, auftrag
        self.a = SolidWorks()
        self.version = self.a.verbinden()
        self.sw = self.a.sw
        self.nativ = os.path.join(auftrag["ordner"], _dateiname(plan["name"]) + ".SLDPRT")
        self._freigeben(self.nativ)
        self.a._gleichnamige_freigeben(self.nativ)
        self.part = self.sw.NewDocument(self.sw.GetUserPreferenceStringValue(8), 0, 0, 0)
        if self.part is None:
            raise RuntimeError("SolidWorks konnte kein neues Teil anlegen (Teilevorlage prüfen)")
        self._handles()
        self.log = []
        self.fehler = 0
        self.objekte, self.vorzeichen = {}, {}
        self._f, self._geneigt = None, None

    def _handles(self):
        """Zugriffe auf das aktuelle Teil (nach einem Import wechselt das Dokument)."""
        ebenen, f = [], M(self.part, "FirstFeature")
        while f is not None and len(ebenen) < 3:
            if M(f, "GetTypeName2") == "RefPlane":
                ebenen.append(f)
            f = M(f, "GetNextFeature")
        self.ebenen = dict(zip(("XY", "XZ", "YZ"), ebenen))
        self.fm = M(self.part, "FeatureManager")
        self.sm = M(self.part, "SketchManager")
        self.ext = M(self.part, "Extension")
        self.sel = M(self.part, "SelectionManager")

    def _freigeben(self, pfad):
        """Schließt das alte Teil und Dokumente, die es verwenden (z. B. eine offene Zeichnung), damit es
        überschrieben werden kann – aber nur ohne ungespeicherte Änderungen."""
        ziel = os.path.normcase(os.path.abspath(pfad))
        for doc in liste(self.sw.GetDocuments()):
            name = os.path.normcase(M(doc, "GetPathName") or "")
            abh = [os.path.normcase(str(x)) for x in liste(doc.GetDependencies2(True, True, False))]
            if name != ziel and ziel not in abh:
                continue
            if M(doc, "GetSaveFlag"):
                raise RuntimeError(f"{M(doc, 'GetTitle')} ist in SolidWorks mit ungespeicherten Änderungen offen "
                                   f"und verwendet das Teil – bitte speichern oder schließen")
            self.sw.CloseDoc(M(doc, "GetTitle"))

    # ------------------------------------------------------------------ Hilfen
    def SD(self):
        return self.sel.CreateSelectData()

    def koerper(self):
        return liste(self.part.GetBodies2(0, True))

    def _huelle(self):
        """Hülle (mm) aller Volumenkörper – ohne Skizzen, die GetPartBox mitzählt."""
        # GetBodyBox ist bei Freiformflächen (Loft, Zug) nicht eng -> Extrempunkte je Richtung
        out = [math.inf] * 3 + [-math.inf] * 3
        for b in self.koerper():
            for k in range(3):
                for vz in (-1, 1):
                    d = [0.0, 0.0, 0.0]
                    d[k] = float(vz)
                    try:
                        ok, x, y, z = Dispatch(roh(b)).GetExtremePoint(*d)  # Out-Parameter nur über CDispatch
                        w = (x, y, z)[k] * MM
                    except Exception:
                        bx = liste(M(b, "GetBodyBox"))
                        w = bx[k + (3 if vz > 0 else 0)] * MM
                    if vz < 0:
                        out[k] = min(out[k], w)
                    else:
                        out[k + 3] = max(out[k + 3], w)
        return out if out[0] != math.inf else [0.0] * 6

    def _hilfsskizzen_ausblenden(self):
        f = M(self.part, "FirstFeature")
        while f is not None:
            if M(f, "GetTypeName2") in ("3DProfileFeature",) and M(f, "Name").endswith(
                    ("_Achse", "_Punkte") + tuple(f"_Richtung{i}" for i in (1, 2))):
                self.part.ClearSelection2(True)
                f.Select2(False, 0)
                self.part.BlankSketch()
            f = M(f, "GetNextFeature")
        self.part.ClearSelection2(True)

    def volumen(self):
        if not self.koerper():
            return 0.0
        return M(self.ext, "CreateMassProperty").Volume() * 1e9

    def _letztes(self):
        f = self.part.FeatureByPositionReverse(0)
        return M(f, "Name") if f is not None else None

    def _zuruecksetzen(self, bis):
        """Löscht alle Features nach 'bis' (fehlgeschlagenes Feature samt Skizze)."""
        for _ in range(10):
            f = self.part.FeatureByPositionReverse(0)
            if f is None or M(f, "Name") == bis:
                break
            self.part.ClearSelection2(True)
            f.Select2(False, 0)
            self.part.EditDelete()
        self.part.ClearSelection2(True)

    def skizze(self, ebene, schleifen, achse=None):
        if bp.geneigt(ebene):  # Hilfsebene durch Ursprung + Versatz; Extrusion startet dort ohne Versatz
            if achse:
                raise RuntimeError("Dreh-Features auf geneigten Ebenen gibt es in SolidWorks nicht – frei-Feature")
            o_, u, v, n = bp.rahmen(ebene, self._f.get("versatz", 0) if self._f else 0)
            ebene_f, gleich = self._hilfsebene(o_, u, v, f"{self._f['id'] if self._f else 'Skizze'}_Ebene")
            self._geneigt = gleich
            self.part.ClearSelection2(True)
            ebene_f.Select2(False, 0)
            self._zeichne(schleifen, lambda uv: bp.add(o_, bp.add(bp.mul(u, uv[0]), bp.mul(v, uv[1]))))
            return
        self.part.ClearSelection2(True)
        self.ebenen[ebene].Select2(False, 0)
        self._zeichne(schleifen, lambda uv: bp.modellpunkt(ebene, 0, uv), (ebene, achse) if achse else None)

    def _zeichne(self, schleifen, punkt, achse=None):
        """Skizze auf der gewählten Ebene; punkt(uv) -> Modellpunkt mm. achse = (Standardebene, Achsname)."""
        self.sm.InsertSketch(True)
        self.sm.AddToDB = True
        sk = self.part.GetActiveSketch2()
        d = liste(M(M(sk, "ModelToSketchTransform"), "ArrayData"))
        R, t, s = d[0:9], d[9:12], d[12] or 1.0

        def S(uv):
            p = [m(c) for c in punkt(uv)]
            x = (p[0] * R[0] + p[1] * R[3] + p[2] * R[6]) * s + t[0]
            y = (p[0] * R[1] + p[1] * R[4] + p[2] * R[7]) * s + t[1]
            return x, y
        for sch in schleifen:
            for seg in sch:
                if seg[0] == "linie":
                    (x1, y1), (x2, y2) = S(seg[1]), S(seg[2])
                    self.sm.CreateLine(x1, y1, 0, x2, y2, 0)
                elif seg[0] == "bogen":
                    (x1, y1), (xm, ym), (x2, y2) = S(seg[1]), S(seg[2]), S(seg[3])
                    self.sm.Create3PointArc(x1, y1, 0, x2, y2, 0, xm, ym, 0)
                else:
                    (xc, yc) = S(seg[1])
                    self.sm.CreateCircleByRadius(xc, yc, 0, m(seg[2]))
        if achse:
            ebene, achse = achse
            u = bp.EBENEN[ebene][0]
            ende = (1000, 0) if bp.ACHSEN[achse] == u else (0, 1000)
            (x1, y1), (x2, y2) = S((-ende[0], -ende[1])), S(ende)
            self.sm.CreateCenterLine(x1, y1, 0, x2, y2, 0)
        self.sm.AddToDB = False
        self.sm.InsertSketch(True)

    def _start(self, f):
        if self._geneigt is not None:  # Versatz steckt schon in der Hilfsebene
            return 0, 0.0, False
        v = f.get("versatz", 0)
        return (START_OFFSET if v else 0), m(abs(v)), v < 0

    def _extrusion(self, f, hoehe, ende=END_BLIND, umkehren=False, entformung=None):
        t0, so, flip = self._start(f)
        if self._geneigt is False:  # Hilfsebene zeigt gegen die Plan-Normale
            umkehren = not umkehren
        beide = f.get("richtung") == "beide"
        dchk, dang = (True, math.radians(entformung)) if entformung else (False, 0.0)
        return self.fm.FeatureExtrusion3(True, False, umkehren, END_MITTE if beide else ende, 0, m(hoehe), 0,
                                         dchk, False, False, False, dang, 0, False, False, False, False,
                                         True, True, True, t0, so, flip)

    def _schnitt(self, f, tiefe, durch=False, umkehren=False, entformung=None, nach_innen=True):
        t0, so, flip = self._start(f)
        if self._geneigt is False:
            umkehren = not umkehren
        beide = f.get("richtung") == "beide"
        dchk, dang = (True, math.radians(entformung)) if entformung else (False, 0.0)
        if durch and beide:
            return self.fm.FeatureCut4(False, False, False, END_DURCH, END_DURCH, 0, 0, False, False, False, False,
                                       0, 0, False, False, False, False, False, True, True, True, True, False,
                                       t0, so, flip, False)
        ende = END_DURCH if durch else (END_MITTE if beide else END_BLIND)
        # Ddir1 = True heißt Formschräge nach außen (gemessen: Senkung wuchs sonst nach außen)
        return self.fm.FeatureCut4(True, False, umkehren, ende, 0, m(tiefe or 0.001), 0, dchk, False,
                                   not nach_innen, False, dang, 0, False, False, False, False, False, True, True,
                                   True, True, False, t0, so, flip, False)

    # ------------------------------------------------------------------ Geometriedaten
    def kanten_daten(self):
        out = []
        for i, e in enumerate(e for b in self.koerper() for e in liste(M(b, "GetEdges"))):
            cu = M(e, "GetCurve")
            cp = M(e, "GetCurveParams3")
            s, t = M(cp, "UMinValue"), M(cp, "UMaxValue")
            pts = [tuple(c * MM for c in liste(cu.Evaluate2(s + (t - s) * k / 6, 1))[:3]) for k in range(7)]
            k = {"i": i, "typ": "andere", "punkte": pts, "_e": e}
            if M(cu, "IsLine"):
                k["typ"] = "linie"
                k["richtung"] = bp.einheit(bp.sub(pts[-1], pts[0]))
            elif M(cu, "IsCircle"):
                c = liste(M(cu, "CircleParams"))
                k.update(typ="kreis", mitte=tuple(x * MM for x in c[0:3]), d=2 * c[6] * MM, achse=tuple(c[3:6]))
            if bp.laenge(bp.sub(pts[0], pts[-1])) > 1e-6:
                enden = []
                for par in (s, t):
                    ev = liste(cu.Evaluate2(par, 1))
                    tan = tuple(ev[3:6]) if len(ev) >= 6 and any(ev[3:6]) else None
                    if tan is None:
                        q = liste(cu.Evaluate2(par + (t - s) * (1e-4 if par == s else -1e-4), 0))[:3]
                        tan = bp.sub(tuple(x * MM for x in q), tuple(x * MM for x in ev[:3]))
                    enden.append((tuple(x * MM for x in ev[:3]), tan))
                k["enden"] = enden
            out.append(k)
        return out

    def flaechen_daten(self):
        out = []
        for i, fc in enumerate(fc for b in self.koerper() for fc in liste(M(b, "GetFaces"))):
            box = [v * MM for v in liste(M(fc, "GetBox"))]
            d = {"i": i, "typ": "andere", "punkt": tuple((box[k] + box[k + 3]) / 2 for k in range(3)), "_f": fc}
            s = M(fc, "GetSurface")
            if M(s, "IsPlane"):
                d.update(typ="ebene", normale=tuple(round(x, 9) for x in bp.einheit(liste(M(fc, "Normal")))))
            elif M(s, "IsCylinder"):
                c = liste(M(s, "CylinderParams"))
                d.update(typ="zylinder", d=2 * c[6] * MM, achse=tuple(c[3:6]))
            out.append(d)
        return out

    def waehle_kanten(self, auswahl, tangential=True):
        daten = self.kanten_daten()
        idx = bp.waehle_kanten(daten, auswahl)
        if tangential:
            idx = bp.tangential_erweitern(daten, idx)
        self.part.ClearSelection2(True)
        for i in idx:
            daten[i]["_e"].Select4(True, self.SD())
        return len(idx)

    def waehle_flaechen(self, auswahl):
        daten = self.flaechen_daten()
        idx = bp.waehle_flaechen(daten, auswahl)
        self.part.ClearSelection2(True)
        for i in idx:
            daten[i]["_f"].Select4(True, self.SD())
        return len(idx)

    # ------------------------------------------------------------------ Features
    def block(self, f):
        self.skizze(f["ebene"], f["_schleifen"])
        # 'schraege' positiv = verjüngt in Extrusionsrichtung (SolidWorks: Formschräge nach innen)
        return self._extrusion(f, f["hoehe"], umkehren=f["richtung"] == "-", entformung=f.get("schraege"))

    def tasche(self, f):
        self.skizze(f["ebene"], f["_schleifen"])
        return self._schnitt(f, f.get("tiefe"), bool(f.get("durch")), umkehren=f["richtung"] == "+",
                             entformung=f.get("schraege"))

    def _dreh(self, f, schnitt):
        self.skizze(f["ebene"], f["_schleifen"], achse=f["achse"])
        return self.fm.FeatureRevolve2(True, True, False, schnitt, False, False, 0, 0, math.radians(f["winkel"]),
                                       0, False, False, 0, 0, 0, 0, 0, True, True, True)

    def drehteil(self, f):
        return self._dreh(f, False)

    def drehnut(self, f):
        return self._dreh(f, True)

    def bohrung(self, f):
        pos = f["_positionen"]
        umk = f["richtung"] == "+"
        self.skizze(f["ebene"], [[("kreis", p, f["d"] / 2)] for p in pos])
        feat = self._schnitt(f, f.get("tiefe"), bool(f.get("durch")), umkehren=umk)
        if feat is None:
            return None
        feat.Name = f["id"]
        fs = f.get("flachsenkung")
        if fs:
            self.skizze(f["ebene"], [[("kreis", p, fs["d"] / 2)] for p in pos])
            s = self._schnitt(f, fs["tiefe"], umkehren=umk)
            if s is None:
                raise RuntimeError("Flachsenkung konnte nicht geschnitten werden")
            s.Name = f["id"] + "_Flachsenkung"
        sk = f.get("senkung")
        if sk:
            halb = sk["winkel"] / 2
            tiefe = (sk["d"] - f["d"]) / 2 / math.tan(math.radians(halb))
            self.skizze(f["ebene"], [[("kreis", p, sk["d"] / 2)] for p in pos])
            s = self._schnitt(f, tiefe, umkehren=umk, entformung=halb, nach_innen=True)
            if s is None:
                raise RuntimeError("Senkung konnte nicht geschnitten werden")
            s.Name = f["id"] + "_Senkung"
        g = f.get("_gewinde")
        if g:
            if bp.geneigt(f["ebene"]):
                raise RuntimeError("kosmetisches Gewinde auf geneigter Ebene: in SolidWorks noch nicht – "
                                   "Bohrung ohne Gewinde bauen und Gewinde im CAD ergänzen")
            self._gewinde(f, g, pos)
        return feat

    def _gewinde(self, f, g, pos):
        """Kosmetisches Gewinde an jeder Bohrungskante in der Startebene."""
        ebene = f["ebene"]
        achse = "XYZ"[[abs(c) for c in bp.EBENEN[ebene][2]].index(1)]
        lage = f.get("versatz", 0)
        if f.get("flachsenkung"):
            lage += f["flachsenkung"]["tiefe"] * (1 if f["richtung"] == "+" else -1)
        tiefe = f.get("gewindetiefe") or f.get("tiefe")
        ende = 0 if tiefe else 1
        for p in pos:
            ziel = bp.modellpunkt(ebene, lage, p)
            n = self.waehle_kanten({"d": f["d"], "in_ebene": {achse: lage}, "nahe": [ziel]}, tangential=False)
            if not n:
                raise RuntimeError(f"Bohrungskante für Gewinde bei {p} nicht gefunden")
            th = self.fm.InsertCosmeticThread3(0, "", "", m(g["d"]), ende, m(tiefe or 0), g["name"])
            if th is None:
                raise RuntimeError(f"Kosmetisches Gewinde {g['name']} nicht angelegt")

    def fase(self, f):
        n = self.waehle_kanten(f["kanten"], f.get("tangential", True))
        if not n:
            raise RuntimeError("Kantenauswahl trifft keine Kante")
        f["_anzahl"] = n
        return self.fm.InsertFeatureChamfer(4, 1, m(f["laenge"]), math.radians(f.get("winkel", 45)), 0, 0, 0, 0)

    def verrundung(self, f):
        n = self.waehle_kanten(f["kanten"], f.get("tangential", True))
        if not n:
            raise RuntimeError("Kantenauswahl trifft keine Kante")
        f["_anzahl"] = n
        return self.fm.FeatureFillet3(195, m(f["r"]), 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)

    def schale(self, f):
        if not self.waehle_flaechen(f["flaechen"]):
            raise RuntimeError("Flächenauswahl trifft keine Fläche")
        self.part.InsertFeatureShell(m(f["dicke"]), f.get("nach", "innen") != "innen")
        return self.part.FeatureByPositionReverse(0)

    # ------------------------------------------------------------------ Hilfsgeometrie
    def _hilfsebene(self, o, u, v, name):
        """Bezugsebene durch o mit den Richtungen u, v (über drei Punkte einer 3D-Skizze). Gibt (Ebene,
        gleichsinnig) zurück; gleichsinnig = Ebenennormale zeigt wie u × v."""
        n = bp.kreuz(u, v)
        pkt = [o, bp.add(o, bp.mul(u, 10)), bp.add(o, bp.mul(v, 10))]
        self.part.ClearSelection2(True)
        self.sm.Insert3DSketch(True)
        self.sm.AddToDB = True
        punkte = [self.sm.CreatePoint(*[m(c) for c in p]) for p in pkt]
        self.sm.AddToDB = False
        self.sm.Insert3DSketch(True)
        sk = self.part.FeatureByPositionReverse(0)
        sk.Name = name + "_Punkte"
        self.part.ClearSelection2(True)
        for i, sp in enumerate(punkte):
            sd = self.SD()
            sd.Mark = i
            if sp is None or not sp.Select4(True, sd):
                raise RuntimeError(f"Hilfspunkt {i + 1} der Ebene {name} nicht wählbar")
        e = self.fm.InsertRefPlane(4, 0, 4, 0, 4, 0)  # dreimal 'deckungsgleich'
        if e is None:
            raise RuntimeError(f"Hilfsebene {name} nicht angelegt")
        e.Name = name
        xf = liste(M(M(e, "GetSpecificFeature2"), "Transform").ArrayData())
        gleich = bp.dot(xf[6:9], n) > 0
        self.part.ClearSelection2(True)
        return e, gleich

    def _hilfslinie(self, a, b, name):
        """Gerade 3D-Skizzenlinie von a nach b (mm) als Richtung/Achse für Muster. Gibt den Auswahlnamen."""
        self.part.ClearSelection2(True)
        self.sm.Insert3DSketch(True)
        self.sm.AddToDB = True
        seg = self.sm.CreateLine(*[m(c) for c in a], *[m(c) for c in b])
        self.sm.AddToDB = False
        self.sm.Insert3DSketch(True)
        sk = self.part.FeatureByPositionReverse(0)
        sk.Name = name
        return f"{M(seg, 'GetName')}@{name}"

    def _waehle_linie(self, auswahl, marke, anhaengen):
        if not self.ext.SelectByID2(auswahl, "EXTSKETCHSEGMENT", 0, 0, 0, anhaengen, marke, NUL(), 0):
            raise RuntimeError(f"Hilfslinie {auswahl} nicht wählbar")

    def _originale(self, f):
        objs = []
        for v in f["von"]:
            if v not in self.objekte:
                raise RuntimeError(f"Feature '{v}' fehlt (weiter oben fehlgeschlagen oder nicht im Plan)")
            objs += self.objekte[v]
        f["_vorzeichen"] = {self.vorzeichen.get(v) for v in f["von"]}
        return objs

    # ------------------------------------------------------------------ Muster, Spiegeln
    def muster(self, f):
        orig = self._originale(f)
        if f.get("kreis"):
            k = f["kreis"]
            a = bp.ACHSEN[k["achse"].upper()]
            d = k.get("durch") or [0, 0, 0]
            linie = self._hilfslinie(d, bp.add(d, bp.mul(a, 50)), f["id"] + "_Achse")
            self.part.ClearSelection2(True)
            self._waehle_linie(linie, 1, False)
            for o in orig:
                o.Select2(True, 4)
            if k.get("teilung"):
                schritt, gleich, umk = math.radians(abs(k["teilung"])), False, k["teilung"] < 0
            else:
                w = k.get("winkel", 360)
                schritt, gleich, umk = math.radians(abs(w)), True, w < 0
            return self.fm.FeatureCircularPattern5(k["anzahl"], schritt, umk, "NULL", False, gleich, False, False,
                                                   False, False, 1, 0, "NULL", False)
        li = f["linear"] if isinstance(f["linear"], list) else [f["linear"]]
        if len(li) > 2:
            raise RuntimeError("höchstens zwei Musterrichtungen")
        self.part.ClearSelection2(True)
        linien = []
        for nr, r in enumerate(li):
            name = str(r["richtung"]).upper()
            vz = (-1 if name.startswith("-") else 1) * (-1 if r["abstand"] < 0 else 1)
            a = bp.mul(bp.ACHSEN[name.lstrip("+-")], 50 * vz)
            linien.append(self._hilfslinie((0, 0, 0), a, f"{f['id']}_Richtung{nr + 1}"))
        self.part.ClearSelection2(True)
        for nr, linie in enumerate(linien):
            self._waehle_linie(linie, nr + 1, nr > 0)
        for o in orig:
            o.Select2(True, 4)
        n1, s1 = li[0]["anzahl"], m(abs(li[0]["abstand"]))
        n2, s2 = (li[1]["anzahl"], m(abs(li[1]["abstand"]))) if len(li) > 1 else (1, 0.0)
        feat = self.fm.FeatureLinearPattern5(n1, s1, n2, s2, False, False, "NULL", "NULL", False, False, False,
                                             False, False, False, False, False, False, False, 0, 0, False, False)
        return feat

    def spiegeln(self, f):
        orig = self._originale(f)
        if f.get("versatz"):
            o_, u, v, n = bp.rahmen(f["ebene"], f["versatz"])
            ebene, _ = self._hilfsebene(o_, u, v, f["id"] + "_Ebene")
        else:
            ebene = self.ebenen[f["ebene"]]
        self.part.ClearSelection2(True)
        ebene.Select2(False, 2)
        for o in orig:
            o.Select2(True, 1)
        return self.fm.InsertMirrorFeature2(False, False, False, False, 0)

    # ------------------------------------------------------------------ Ausformung, Zug
    def _skizze_rahmen(self, o, u, v, schleifen, name, achse=None):
        """Skizze auf einer Hilfsebene durch o mit Achsen u, v; Punkte [a, b] -> o + a·u + b·v."""
        ebene, gleich = self._hilfsebene(o, u, v, name + "_Ebene")
        self.part.ClearSelection2(True)
        ebene.Select2(False, 0)
        self._zeichne(schleifen, lambda uv: bp.add(o, bp.add(bp.mul(u, uv[0]), bp.mul(v, uv[1]))))
        sk = self.part.FeatureByPositionReverse(0)
        sk.Name = name
        return sk, gleich

    def loft(self, f):
        skizzen = []
        for k, s in enumerate(f["schnitte"], 1):
            o_, u, v, n = bp.rahmen(s["ebene"], s["versatz"])
            sk, _ = self._skizze_rahmen(o_, u, v, s["_schleifen"], f"{f['id']}_Schnitt{k}")
            skizzen.append(sk)
        if f.get("geregelt"):
            f["_warnung"] = "'geregelt' gibt es in SolidWorks nicht – Übergang ist glatt"
        self.part.ClearSelection2(True)
        for sk in skizzen:
            sk.Select2(True, 1)
        geschlossen = bool(f.get("geschlossen"))
        if f.get("abziehen"):
            return self.fm.InsertCutBlend(geschlossen, False, False, 1.0, 0, 0, False, 0, 0, 0, True, True)
        return self.fm.InsertProtrusionBlend2(geschlossen, False, False, 1.0, 0, 0, 1, 1, True, True, False, 0, 0,
                                              0, True, True, True, 0)

    def zug(self, f):
        pf = f["pfad"]
        o_, u, v, plus = bp.rahmen(pf["ebene"], pf["versatz"])
        pfad, _ = self._skizze_rahmen(o_, u, v, [f["_pfad"]], f["id"] + "_Pfad")
        p0, t2 = bp.pfad_start(f["_pfad"])
        start = bp.add(o_, bp.add(bp.mul(u, p0[0]), bp.mul(v, p0[1])))
        tang = bp.add(bp.mul(u, t2[0]), bp.mul(v, t2[1]))
        sch = f["_schleifen"]
        kreis = len(sch) == 1 and len(sch[0]) == 1 and sch[0][0][0] == "kreis" and \
            all(abs(c) < 1e-9 for c in sch[0][0][1])
        self.part.ClearSelection2(True)
        if kreis:  # Rundprofil: SolidWorks zieht den Kreis selbst senkrecht zum Pfad
            d = m(2 * sch[0][0][2])
        else:
            # Profil am Pfadanfang senkrecht zum Pfad: u = quer nach links, v = Plus-Richtung der Pfadebene
            profil, _ = self._skizze_rahmen(start, bp.kreuz(plus, tang), plus, sch, f["id"] + "_Profil")
            self.part.ClearSelection2(True)
            profil.Select2(True, 1)
            d = 0.0
        pfad.Select2(True, 4)
        if f.get("abziehen"):
            return self.fm.InsertCutSwept5(False, True, 0, False, False, 0, 0, False, 0, 0, 0, 0, True, True, 0,
                                           True, False, False, False, kreis, d, 0)
        return self.fm.InsertProtrusionSwept4(False, True, 0, False, False, 0, 0, False, 0, 0, 0, 0, True, True,
                                              True, 0, True, kreis, d, 0)

    # ------------------------------------------------------------------ Schrift
    def text(self, f):
        o_, u, v, plus = bp.rahmen(f["ebene"], f["versatz"])
        ebene, gleich = self._hilfsebene(o_, u, v, f["id"] + "_Ebene")
        self.part.ClearSelection2(True)
        ebene.Select2(False, 0)
        self.sm.InsertSketch(True)
        sk = self.part.GetActiveSketch2()
        d = liste(M(M(sk, "ModelToSketchTransform"), "ArrayData"))
        R, t, s = d[0:9], d[9:12], d[12] or 1.0
        p = [m(c) for c in bp.add(o_, bp.add(bp.mul(u, f["position"][0]), bp.mul(v, f["position"][1])))]
        x = (p[0] * R[0] + p[1] * R[3] + p[2] * R[6]) * s + t[0]
        y = (p[0] * R[1] + p[1] * R[4] + p[2] * R[7]) * s + t[1]
        # Leseseite wie in FreeCAD: bei Gravur dort, wo der Schnitt beginnt, bei erhabener Schrift, wohin sie wächst
        leser = plus if (f["art"] == "gravur") == (f["richtung"] == "-") else bp.mul(plus, -1)
        n_sk = bp.kreuz(u, v) if gleich else bp.mul(bp.kreuz(u, v), -1)
        spiegeln = 1 if bp.dot(n_sk, leser) < 0 else 0
        ausr = {"links": 1, "mitte": 2, "rechts": 3}[f["ausrichtung"]]
        st = self.part.InsertSketchText(x, y, 0, str(f["text"]), ausr, 0, spiegeln, 100, 100)
        if st is None:
            self.sm.InsertSketch(True)
            raise RuntimeError("Skizzentext nicht angelegt")
        tf = st.GetTextFormat()
        tf.CharHeight = m(f["hoehe"])
        schrift = f.get("schrift")
        if schrift and not os.path.isabs(str(schrift)):
            tf.TypeFaceName = {"arialbd": "Arial", "arial": "Arial", "consola": "Consolas"}.get(schrift, schrift)
            tf.Bold = schrift.endswith("bd")
        st.SetTextFormat(False, tf)
        if f.get("winkel"):
            try:
                st.Angle = math.radians(f["winkel"])
            except Exception:
                f["_warnung"] = "Textwinkel in SolidWorks nicht gesetzt"
        self.sm.InsertSketch(True)
        # Richtung relativ zur Hilfsebene: '+' heißt in Plus-Richtung der Planebene
        mit_normale = (f["richtung"] == "+") == (bp.dot(n_sk, plus) > 0)
        f0 = dict(f, versatz=0, richtung="+")
        if f["art"] == "erhaben":
            return self._extrusion(f0, f["tiefe"], umkehren=not mit_normale)
        return self._schnitt(f0, f["tiefe"], umkehren=mit_normale)

    # ------------------------------------------------------------------ Fremdteil
    def importieren(self, f):
        """STEP/IGES als Ausgangskörper: Körper kopieren, im Speicher drehen/verschieben und als fester Körper
        ins neue Teil übernehmen (ein Verschiebe-Feature würde der STL-Export nicht mitnehmen)."""
        err = byref_int()
        doc = self.sw.LoadFile4(f["_datei"], "r", NUL(), err)
        if doc is None:
            raise RuntimeError(f"{os.path.basename(f['_datei'])} nicht importiert (Code {err.value})")
        try:
            koerper = liste(doc.GetBodies2(0, True))
            if len(koerper) != 1:
                raise RuntimeError(f"{os.path.basename(f['_datei'])} enthält {len(koerper)} Volumenkörper – gebraucht "
                                   f"wird genau einer (Baugruppen vorher trennen, Flächenmodelle schließen)")
            kopie = Dispatch(roh(koerper[0])).Copy()
            R = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
            for achse, grad in f.get("drehen", []):
                w = math.radians(grad)
                c, s_ = math.cos(w), math.sin(w)
                D = {"X": [[1, 0, 0], [0, c, -s_], [0, s_, c]], "Y": [[c, 0, s_], [0, 1, 0], [-s_, 0, c]],
                     "Z": [[c, -s_, 0], [s_, c, 0], [0, 0, 1]]}[str(achse).upper()]
                R = [[sum(D[i][k] * R[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
            t = [m(c) for c in (f.get("verschieben") or [0, 0, 0])]
            # Zeilen = Bilder der Achsen X, Y, Z (SolidWorks-Konvention), dann Verschiebung und Maßstab
            werte = [R[i][j] for j in range(3) for i in range(3)] + t + [1.0, 0, 0, 0]
            xf = self.a.mu.CreateTransform(VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(x) for x in werte]))
            if not kopie.ApplyTransform(roh(xf)):
                raise RuntimeError("Drehen/Verschieben des importierten Körpers fehlgeschlagen")
        finally:
            self.sw.CloseDoc(M(doc, "GetTitle"))
        self.sw.ActivateDoc3(M(self.part, "GetTitle"), False, 0, byref_int())
        feat = Dispatch(roh(self.part)).CreateFeatureFromBody3(kopie, False, 0)
        if feat is None:
            raise RuntimeError("importierter Körper ließ sich nicht ins Teil übernehmen")
        return feat

    def frei(self, f):
        code = f.get("solidworks")
        if not code:
            raise RuntimeError("kein SolidWorks-Code in diesem frei-Feature")
        ns = self.namensraum()
        exec(compile(code, f["id"], "exec"), ns)
        return ns.get("ergebnis") or self.part.FeatureByPositionReverse(0)

    def namensraum(self):
        return {"sw": self.sw, "part": self.part, "fm": self.fm, "sm": self.sm, "bau": self, "bp": bp,
                "math": math, "M": M, "liste": liste, "m": m, "feature": self.feature}

    # ------------------------------------------------------------------ Ablauf
    def feature(self, f):
        self._f, self._geneigt = f, None
        try:
            bp.einzeln(f)
        except bp.BauplanFehler as ex:
            self.fehler += 1
            self.log.append({"id": f.get("id", "?"), "ok": False, "fehler": "; ".join(ex.befunde)})
            return None
        grund = bp.nur_freecad(f)
        if grund:  # sauber melden statt mit einer COM-Fehlermeldung zu scheitern
            self.fehler += 1
            self.log.append({"id": f["id"], "typ": f["typ"], "ok": False,
                             "fehler": grund + " – dort bauen und die STEP-Datei in SolidWorks öffnen"})
            return None
        v0 = self.volumen()
        letztes = self._letztes()
        try:
            o = getattr(self, {"import": "importieren"}.get(f["typ"], f["typ"]))(f)
            if o is None:
                raise RuntimeError("SolidWorks konnte das Feature nicht bilden")
            if f["typ"] != "bohrung":
                o.Name = f["id"]
            self.objekte[f["id"]] = self._neue_features(letztes)
        except Exception as ex:
            self.fehler += 1
            msg = str(ex) if isinstance(ex, RuntimeError) else traceback.format_exc(limit=2)
            self.log.append({"id": f["id"], "ok": False, "fehler": msg})
            self._zuruecksetzen(letztes)
            return None
        self.part.ClearSelection2(True)
        v1 = self.volumen()
        e = {"id": f["id"], "typ": f["typ"], "ok": True, "volumen": round(v1, 3), "delta": round(v1 - v0, 3)}
        if f.get("_anzahl"):
            e["kanten"] = f["_anzahl"]
        if f.get("spitze"):
            e["warnung"] = "Bohrspitze wird in SolidWorks nicht gebaut (flacher Grund) – Volumen weicht von FreeCAD ab"
        if f.get("_warnung"):
            e["warnung"] = f["_warnung"]
        erwartung = self._erwartung(f)
        self.vorzeichen[f["id"]] = erwartung
        if erwartung and (v1 - v0) * erwartung <= 1e-6:
            e.update(ok=False, fehler="Feature ändert das Volumen nicht in die erwartete Richtung "
                                      "(Richtung, Versatz oder Lage prüfen)")
            self.fehler += 1
        n = len(self.koerper())
        if n > 1:
            e.update(ok=False, fehler=f"Körper zerfällt in {n} Teile")
            self.fehler += 1
        self.log.append(e)
        return o

    def _neue_features(self, letztes):
        """Volumen-Features, die seit 'letztes' entstanden sind (für Muster/Spiegeln), in Baureihenfolge."""
        out = []
        for i in range(200):
            f = self.part.FeatureByPositionReverse(i)
            if f is None or M(f, "Name") == letztes:
                break
            if M(f, "GetTypeName2") not in ("ProfileFeature", "3DProfileFeature", "RefPlane", "CosmeticThread",
                                            "RefAxis"):
                out.append(f)
        return list(reversed(out))

    @staticmethod
    def _erwartung(f):
        """+1: Feature muss Volumen aufbauen, -1: abtragen, None: offen (wie bau_freecad)."""
        t = f["typ"]
        if t in ("loft", "zug"):
            return -1 if f.get("abziehen") else 1
        if t == "text":
            return 1 if f["art"] == "erhaben" else -1
        if t in ("muster", "spiegeln"):
            vz = set(f.get("_vorzeichen", set()))
            return vz.pop() if len(vz) == 1 and None not in vz else None
        return {"block": 1, "drehteil": 1, "import": 1, "tasche": -1, "drehnut": -1, "bohrung": -1,
                "schale": -1}.get(t)

    def bauen(self):
        for f in self.plan["features"]:
            self.feature(f)
            if self.fehler:
                break

    def _plan_ansichten(self):
        """Benannte Ansichten 'Plan vorne' … im Bauplan-Sinn (Z oben), wie in FreeCAD und der Vorschau.
        SolidWorks' eigene Normansichten gehen von Y oben aus; die Zeichnungsanbindung nimmt diese hier zuerst.
        Orientierung: Zeilen = Bildschirm-(x, y, zum Betrachter)-Anteile der Modellachsen X, Y, Z."""
        for name, (D, X) in PLAN_ANSICHTEN.items():
            D, X = bp.einheit(D), bp.einheit(X)
            Y = bp.kreuz(D, X)
            rot = [X[0], Y[0], D[0], X[1], Y[1], D[1], X[2], Y[2], D[2]]
            mv = self.part.ActiveView()
            daten = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(x) for x in rot] + [0, 0, 0, 1.0, 0, 0, 0])
            mv.Orientation3 = self.a.mu.CreateTransform(daten)  # ohne Double-Array: stillschweigend Einheitsmatrix
            self.part.NameView("Plan " + name)
        self.part.ShowNamedView2("Plan iso", -1)
        self.part.ViewZoomtofit2()

    def _speichern(self, pfad, kopie=True, netz=None):
        """netz = (Abweichung mm, Winkel °) für STL/3MF; Benutzereinstellungen werden danach zurückgesetzt."""
        if os.path.exists(pfad):
            os.remove(pfad)
        self.part.ClearSelection2(True)
        alt = None
        if netz:
            sw = self.sw
            alt = (sw.GetUserPreferenceIntegerValue(STL_EINHEIT), sw.GetUserPreferenceIntegerValue(STL_QUALITAET),
                   sw.GetUserPreferenceDoubleValue(STL_ABWEICHUNG), sw.GetUserPreferenceDoubleValue(STL_WINKEL))
            sw.SetUserPreferenceIntegerValue(STL_EINHEIT, 0)
            sw.SetUserPreferenceIntegerValue(STL_QUALITAET, 3)
            sw.SetUserPreferenceDoubleValue(STL_ABWEICHUNG, m(netz[0]))
            sw.SetUserPreferenceDoubleValue(STL_WINKEL, math.radians(netz[1]))
        try:
            err = self.part.SaveAs3(pfad, 0, 1 | (2 if kopie else 0))
        finally:
            if alt:
                self.sw.SetUserPreferenceIntegerValue(STL_EINHEIT, alt[0])
                self.sw.SetUserPreferenceIntegerValue(STL_QUALITAET, alt[1])
                self.sw.SetUserPreferenceDoubleValue(STL_ABWEICHUNG, alt[2])
                self.sw.SetUserPreferenceDoubleValue(STL_WINKEL, alt[3])
        if err or not os.path.exists(pfad):
            raise RuntimeError(f"Speichern als {os.path.basename(pfad)} fehlgeschlagen (Code {err})")
        return pfad

    def abschluss(self):
        a = self.auftrag
        name = _dateiname(self.plan["name"])
        ordner = a["ordner"]
        os.makedirs(ordner, exist_ok=True)
        b = {"cad": "solidworks", "version": self.version, "name": self.plan["name"], "features": self.log,
             "fehler": self.fehler, "dateien": [], "warnungen": []}
        if not self.koerper():
            b["fehler"] += 1
            b["features"].append({"id": "ergebnis", "ok": False, "fehler": "kein Volumenkörper entstanden"})
            return b
        huelle = self._huelle()
        mp = M(self.ext, "CreateMassProperty")
        b["koerper"] = len(self.koerper())
        b["huelle"] = [round(x, 4) for x in huelle]
        b["groesse"] = [round(huelle[k + 3] - huelle[k], 4) for k in range(3)]
        b["volumen_mm3"] = round(mp.Volume() * 1e9, 3)
        b["oberflaeche_mm2"] = round(mp.SurfaceArea() * 1e6, 3)
        rho = bp.dichte(self.plan)
        if rho:
            b["masse_kg"] = round(b["volumen_mm3"] * rho / 1e6, 4)
        if self.fehler:  # Hülle eines halb gebauten Teils sagt nichts aus
            b.setdefault("warnungen", []).append("Soll-Vergleich übersprungen, weil Features fehlgeschlagen sind")
        else:
            abw = bp.soll_vergleich(self.plan, huelle, b["volumen_mm3"])
            if abw:
                b["fehler"] += len(abw)
                b["soll_abweichungen"] = abw
        if self.plan.get("farbe"):
            try:
                farbe_setzen(self.part, self.plan["farbe"])
            except Exception as ex:
                b["warnungen"].append(f"Farbe nicht gesetzt: {ex}")
        cpm = self.ext.CustomPropertyManager("")
        for k, v in (("Benennung", self.plan["name"]), ("Werkstoff", self.plan.get("werkstoff"))):
            if v:
                cpm.Add3(k, 30, str(v), 2)
        try:
            self._hilfsskizzen_ausblenden()
        except Exception:
            pass
        try:
            self._plan_ansichten()
        except Exception as ex:
            b["warnungen"].append(f"Benannte Plan-Ansichten nicht angelegt: {ex}")
        self._speichern(self.nativ, kopie=False)
        self.a._merken(self.nativ)  # 'cad.py schliessen' schließt es später
        b["dateien"].append(self.nativ)
        formate = [x.lower() for x in a.get("formate", [])]
        if b["fehler"]:
            b["warnungen"].append("Austauschformate wegen Fehlern nicht erzeugt")
            formate = []
        netz = (a.get("stl_toleranz", 0.01), a.get("stl_winkel", 5))
        for fmt, endung in (("step", ".step"), ("stl", ".stl"), ("3mf", ".3mf")):
            if fmt in formate:
                p = self._speichern(os.path.join(ordner, name + endung), netz=netz if fmt != "step" else None)
                b["dateien"].append(p)
                if fmt == "stl":
                    b["warnungen"] += _stl_pruefen(p, huelle)
        if a.get("vorschau_stl"):
            diag = math.dist(huelle[:3], huelle[3:])
            self._speichern(a["vorschau_stl"], netz=(max(diag / 2000, 0.005), 11.5))
            b["warnungen"] += _stl_pruefen(a["vorschau_stl"], huelle)
        return b


def _stl_pruefen(pfad, huelle):
    """Vergleicht die Hülle der exportierten STL mit dem Modell (Einheiten, Teilexport)."""
    import vorschau
    pts = [p for t in vorschau.lies_stl(pfad) for p in t]
    if not pts:
        return ["STL-Export ist leer"]
    for k in range(3):
        soll = huelle[k + 3] - huelle[k]
        ist = max(p[k] for p in pts) - min(p[k] for p in pts)
        if soll > 0.1 and abs(ist - soll) > max(0.05, soll * 0.01):
            return [f"STL-Hülle weicht vom Modell ab ({'XYZ'[k]}: {ist:.3f} statt {soll:.3f} mm) – Exporteinheit prüfen"]
    return []


def _dateiname(s):
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in s).strip("_") or "Teil"


def bauen(auftrag):
    bericht = {"cad": "solidworks", "fehler": 1, "features": []}
    bau = None
    try:
        plan = bp.laden(auftrag["plan"], skript=bool(auftrag.get("skript")), parameter=auftrag.get("parameter"))
        if auftrag.get("name"):
            plan["name"] = auftrag["name"]
        bau = Bau(plan, auftrag)
        bau.bauen()
        if auftrag.get("skript") and not bau.fehler:
            ns = bau.namensraum()
            try:
                exec(compile(open(auftrag["skript"], encoding="utf-8").read(), auftrag["skript"], "exec"), ns)
                bau.log.append({"id": "skript", "ok": True, "volumen": round(bau.volumen(), 3)})
            except Exception:
                bau.fehler += 1
                bau.log.append({"id": "skript", "ok": False, "fehler": traceback.format_exc(limit=3)})
        bericht = bau.abschluss()
    except bp.BauplanFehler as ex:
        bericht = {"cad": "solidworks", "fehler": len(ex.befunde), "plan_befunde": ex.befunde, "features": []}
    except RuntimeError as ex:
        bericht["features"] = [{"id": "start", "ok": False, "fehler": str(ex)}]
    except Exception:
        bericht["absturz"] = traceback.format_exc()
    if bau is not None and bericht.get("absturz") and not M(bau.part, "GetPathName"):
        try:  # eigenes, nie gespeichertes Teil nach Absturz nicht offen liegen lassen
            bau.sw.CloseDoc(M(bau.part, "GetTitle"))
        except Exception:
            pass
    return bericht
