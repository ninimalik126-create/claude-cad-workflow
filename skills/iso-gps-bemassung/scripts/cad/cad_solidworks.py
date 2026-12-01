"""SolidWorks-Adapter (COM-API, getestet mit SolidWorks 2026 deutsch).

Alle Längen der SolidWorks-API sind in Metern; nach außen wird in mm gearbeitet.
"""
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import winreg

import pythoncom
import win32com.client
from win32com.client import VARIANT

from cad_basis import (MM, Adapter, CadFehler, M, O, achsname, b64, dot, liste, norm, roh, runde, unb64,
                       zusammenfassen)

DOC_PART, DOC_ASM, DOC_DRW = 1, 2, 3
VIEW_EDGE, VIEW_SILHOUETTE = 1, 4
TOL = {"keine": 0, "basis": 1, "bilateral": 2, "grenzmass": 3, "symmetrisch": 4, "passung": 7,
       "passung_mit_abmassen": 8, "nur_abmasse": 9}
GTOL_SYM = {
    "geradheit": "<IGTOL-STRAIGHT>", "ebenheit": "<IGTOL-FLAT>", "rundheit": "<IGTOL-CIRC>",
    "zylinderform": "<IGTOL-CYL>", "linienprofil": "<IGTOL-LPROF>", "flaechenprofil": "<IGTOL-SPROF>",
    "parallelitaet": "<IGTOL-PARA>", "rechtwinkligkeit": "<IGTOL-PERP>", "neigung": "<IGTOL-ANGULAR>",
    "position": "<IGTOL-POSI>", "koaxialitaet": "<IGTOL-CONC>", "symmetrie": "<IGTOL-SYMMETRY>",
    "lauf": "<IGTOL-SRUN>", "gesamtlauf": "<IGTOL-TRUN>",
}
# Sonderzeichen im Text -> SolidWorks-Symbolcodes
SYM_TEXT = [("⌀", "<MOD-DIAM>"), ("{D}", "<MOD-DIAM>"), ("Ⓜ", "<MOD-MMC>"), ("{M}", "<MOD-MMC>"),
            ("Ⓛ", "<MOD-LMC>"), ("{L}", "<MOD-LMC>"), ("Ⓟ", "<MOD-PTZ>"), ("{P}", "<MOD-PTZ>"),
            ("Ⓔ", "<MOD-EP>"), ("{E}", "<MOD-EP>"), ("Ⓕ", "<MOD-FREES>"), ("{F}", "<MOD-FREES>"),
            ("Ⓣ", "<MOD-TANP>"), ("{T}", "<MOD-TANP>"), ("□", "<MOD-BOX>"), ("{SQ}", "<MOD-BOX>"),
            ("⌴", "<HOLE-SPOT>"), ("{CB}", "<HOLE-SPOT>"), ("⌵", "<HOLE-SINK>"), ("{CS}", "<HOLE-SINK>"),
            ("↧", "<HOLE-DEPTH>"), ("{DP}", "<HOLE-DEPTH>"), ("±", "<MOD-PM>"), ("°", "<MOD-DEG>")]
VIEW_NAMES = {  # Normansicht -> mögliche Namen (englisch/deutsch)
    "vorne": ["*Front", "*Vorderseite", "*Vorne"], "hinten": ["*Back", "*Rückseite", "*Hinten"],
    "oben": ["*Top", "*Oben", "*Draufsicht"], "unten": ["*Bottom", "*Unten", "*Unterseite"],
    "links": ["*Left", "*Links"], "rechts": ["*Right", "*Rechts"],
    "iso": ["*Isometric", "*Isometrisch"],
}
# Blattgröße -> (swDwgPaperSizes_e, Breite m, Höhe m); A4 = hochkant (wie ISO 5457), A4Q = quer
PAPER = {"A4H": (7, 0.210, 0.297), "A4": (7, 0.210, 0.297), "A4Q": (6, 0.297, 0.210), "A3": (8, 0.420, 0.297),
         "A2": (9, 0.594, 0.420), "A1": (10, 0.841, 0.594), "A0": (11, 1.189, 0.841)}


def sw_text(s):
    s = str(s)
    for a, b in SYM_TEXT:
        s = s.replace(a, b)
    return s


def byref_int():
    return VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)


class SolidWorks(Adapter):
    name = "solidworks"
    getestet = True
    endung_teil = ".SLDPRT"

    @classmethod
    def verfuegbar(cls):
        try:
            winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "SldWorks.Application").Close()
        except OSError:
            return False, False, "nicht installiert"
        laeuft = False
        try:
            win32com.client.GetActiveObject("SldWorks.Application")
            laeuft = True
        except Exception:
            pass
        return True, laeuft, "COM SldWorks.Application"

    # ------------------------------------------------------------------ Verbindung
    # Das Plugin merkt sich in einer Zustandsdatei, welche SolidWorks-Instanz es selbst gestartet und welche
    # Dokumente es selbst geöffnet hat. 'schliessen' fasst nur diese an – nie Dokumente des Nutzers.
    def verbinden(self, sichtbar=True):
        pythoncom.CoInitialize()
        z = _zustand_laden()
        try:
            raw = win32com.client.GetActiveObject("SldWorks.Application")
            neu = False
        except Exception:
            laufend = _sw_pids()
            if laufend:
                eigen = z.get("selbst") and z.get("pid") in laufend
                raise CadFehler(
                    "SolidWorks läuft, ist aber über COM nicht erreichbar (unsichtbare Instanz). "
                    + ("Sie wurde vom Plugin gestartet: 'cad.py schliessen' beendet sie." if eigen else
                       "Bitte SolidWorks sichtbar öffnen oder selbst beenden und dann erneut versuchen."))
            raw = win32com.client.Dispatch("SldWorks.Application")
            neu = True
        self.sw = O(raw)
        pid = self.sw.GetProcessID()
        if neu:
            z = {"pid": pid, "selbst": True, "dokumente": []}
        elif z.get("pid") != pid:
            z = {"pid": pid, "selbst": False, "dokumente": []}
        _zustand_speichern(z)
        self.zustand = z
        if neu or sichtbar:  # ein vom Nutzer geöffnetes SolidWorks nie unsichtbar schalten
            self.sw.Visible = sichtbar
        self.mu = self.sw.GetMathUtility()
        self.version = self.sw.RevisionNumber()
        return self.version

    def _merken(self, pfad):
        """Dokument als vom Plugin geöffnet vormerken (nur diese schließt 'schliessen')."""
        p = os.path.normcase(os.path.abspath(pfad))
        if p not in self.zustand["dokumente"]:
            self.zustand["dokumente"].append(p)
            _zustand_speichern(self.zustand)

    def schliessen(self):
        """Schließt nur die Dokumente, die das Plugin selbst geöffnet hat (ohne Speichern – das Plugin
        speichert seine Ergebnisse selbst). SolidWorks wird nur beendet, wenn das Plugin es gestartet hat
        und danach kein anderes Dokument mehr offen ist."""
        z = self.zustand
        eigene = set(z.get("dokumente", []))
        zu = []
        for d in liste(self.sw.GetDocuments()) or []:
            try:
                p = M(d, "GetPathName") or ""
            except Exception:  # schon mit der Baugruppe entladen
                continue
            if p and os.path.normcase(p) in eigene:
                try:
                    self.sw.CloseDoc(M(d, "GetTitle"))
                    zu.append(p)
                except Exception:
                    pass  # schon mit einer Baugruppe/Zeichnung zusammen geschlossen
        rest = []
        for d in liste(self.sw.GetDocuments()) or []:
            try:
                rest.append({"datei": M(d, "GetPathName") or M(d, "GetTitle"),
                             "ungespeichert": bool(M(d, "GetSaveFlag"))})
            except Exception:
                continue
        beendet = False
        if z.get("selbst") and not rest:
            self.sw.ExitApp()
            beendet = True
            z = {"pid": None, "selbst": False, "dokumente": []}
        else:
            z["dokumente"] = []
        _zustand_speichern(z)
        self.zustand = z
        return {"geschlossen": zu, "offen_gelassen": rest, "solidworks_beendet": beendet}

    @staticmethod
    def haengende_beenden():
        """Beendet eine vom Plugin gestartete, aber nicht mehr erreichbare (unsichtbare) Instanz."""
        z = _zustand_laden()
        try:  # erreichbar = nicht hängend; dann nie hart beenden (der Nutzer könnte darin arbeiten)
            pythoncom.CoInitialize()
            win32com.client.GetActiveObject("SldWorks.Application")
            return None
        except Exception:
            pass
        if z.get("selbst") and z.get("pid") in _sw_pids():
            subprocess.run(["taskkill", "/PID", str(z["pid"]), "/F"], capture_output=True, timeout=30)
            _zustand_speichern({"pid": None, "selbst": False, "dokumente": []})
            return z["pid"]
        return None

    def _gleichnamige_freigeben(self, pfad):
        """SolidWorks öffnet keine zwei Dateien gleichen Namens. Ein gleichnamiges Dokument des Plugins (ohne
        ungespeicherte Änderungen) wird geschlossen; eines des Nutzers bleibt – dann meldet oeffnen den Konflikt."""
        name = os.path.basename(pfad).lower()
        eigene = set(self.zustand.get("dokumente", []))
        for d in liste(self.sw.GetDocuments()) or []:
            try:
                p = M(d, "GetPathName") or ""
            except Exception:
                continue
            if p and os.path.basename(p).lower() == name and os.path.normcase(p) in eigene \
                    and not M(d, "GetSaveFlag"):
                self.sw.CloseDoc(M(d, "GetTitle"))

    def oeffnen(self, pfad):
        pfad = os.path.abspath(pfad)
        ext = os.path.splitext(pfad)[1].lower()
        typ = {".sldprt": DOC_PART, ".sldasm": DOC_ASM, ".slddrw": DOC_DRW}.get(ext)
        if typ is None:
            raise CadFehler(f"Dateityp {ext} wird von SolidWorks nicht direkt geöffnet")
        if not os.path.exists(pfad):
            raise CadFehler(f"Datei nicht gefunden: {pfad}")
        schon_offen = self.sw.GetOpenDocumentByName(pfad) is not None
        if not schon_offen:
            self._gleichnamige_freigeben(pfad)
        err, warn = byref_int(), byref_int()
        doc = self.sw.OpenDoc6(pfad, typ, 1, "", err, warn)
        if doc is None:
            if err.value == 65536:
                raise CadFehler(f"In SolidWorks ist schon eine andere Datei namens {os.path.basename(pfad)} offen "
                                f"(aus einem anderen Ordner) – bitte dort schließen")
            raise CadFehler(f"SolidWorks konnte {pfad} nicht öffnen (Fehlercode {err.value})")
        if not schon_offen:
            self._merken(pfad)
        self.sw.ActivateDoc3(M(doc, "GetTitle"), False, 0, byref_int())
        return doc

    # ------------------------------------------------------------------ Testteil
    def testteil(self, pfad):
        """Welle aus beispiele/welle.json als Rotationsteil (Achse = X)."""
        part = self.sw.NewDocument(self.sw.GetUserPreferenceStringValue(8), 0, 0, 0)
        if part is None:
            raise CadFehler("Neues Teil konnte nicht angelegt werden (Teilevorlage prüfen)")
        planes = []
        f = M(part, "FirstFeature")
        while f is not None:
            if M(f, "GetTypeName2") == "RefPlane":
                planes.append(f)
            f = M(f, "GetNextFeature")
        planes[0].Select2(False, 0)
        sm = M(part, "SketchManager")
        sm.InsertSketch(True)
        sm.AddToDB = True
        prof = [(0, 0), (0, 9), (1, 10), (20, 10), (20, 12.5), (40, 12.5), (40, 16), (120, 16), (120, 12.5),
                (140, 12.5), (140, 8), (159, 8), (160, 7), (160, 0), (0, 0)]
        for (x1, y1), (x2, y2) in zip(prof, prof[1:]):
            sm.CreateLine(x1 / MM, y1 / MM, 0, x2 / MM, y2 / MM, 0)
        sm.CreateCenterLine(-5 / MM, 0, 0, 165 / MM, 0, 0)
        sm.AddToDB = False
        sm.InsertSketch(True)
        feat = M(part, "FeatureManager").FeatureRevolve2(True, True, False, False, False, False, 0, 0,
                                                          2 * math.pi, 0, False, False, 0, 0, 0, 0, 0,
                                                          True, True, True)
        if feat is None:
            raise CadFehler("Rotation fehlgeschlagen")
        feat.Name = "Welle"
        cpm = M(part, "Extension").CustomPropertyManager("")
        for k, v in (("Benennung", "Antriebswelle"), ("Zeichnungsnummer", "MF-1001-01"),
                     ("Werkstoff", "C45+N (1.0503)"), ("Ersteller", "N. N.")):
            cpm.Add3(k, 30, v, 2)
        os.makedirs(os.path.dirname(os.path.abspath(pfad)), exist_ok=True)
        self._dokument_freigeben(pfad)
        self._gleichnamige_freigeben(pfad)
        if part.SaveAs3(os.path.abspath(pfad), 0, 1):
            raise CadFehler(f"Testteil nicht gespeichert: {pfad} (gleichnamige Datei in SolidWorks offen?)")
        self._merken(pfad)
        return os.path.abspath(pfad)

    # ------------------------------------------------------------------ Analyse
    def analysieren(self, pfad):
        doc = self.oeffnen(pfad)
        if M(doc, "GetType") == DOC_ASM:
            return self._baugruppe(doc, pfad)
        if M(doc, "GetType") != DOC_PART:
            raise CadFehler("Analyse ist für Teile (.SLDPRT) und Baugruppen (.SLDASM) ausgelegt")
        ext = M(doc, "Extension")
        bodies = liste(doc.GetBodies2(0, True))
        if not bodies:
            raise CadFehler("Teil enthält keinen Volumenkörper")
        flaechen = []
        n = 0
        for bi, body in enumerate(bodies):
            for face in liste(M(body, "GetFaces")):
                n += 1
                flaechen.append(self._flaeche(ext, face, f"F{n}", bi))
        feats = []
        f = M(doc, "FirstFeature")
        while f is not None:
            t = M(f, "GetTypeName2")
            if t not in ("RefPlane", "OriginProfileFeature", "MaterialFolder", "SensorFolder", "DocsFolder",
                         "DetailCabinet", "SurfaceBodyFolder", "SolidBodyFolder", "CommentsFolder",
                         "HistoryFolder", "EnvFolder", "InkMarkupFolder", "EqnFolder", "SelectionSetFolder",
                         "FavoriteFolder", "AmbientLight", "DirectionLight", "MBD3DPMI", "BlockFolder",
                         "DimXpertManager", "MateReferenceGroupFolder"):
                feats.append({"name": f.Name(), "typ": t})
            f = M(f, "GetNextFeature")
        mp = M(ext, "CreateMassProperty")
        props = {}
        try:
            cpm = ext.CustomPropertyManager("")
            for k in liste(M(cpm, "GetNames")):
                props[k] = cpm.Get(k)
        except Exception:
            pass
        box = liste(doc.GetPartBox(True)) if hasattr(doc, "GetPartBox") else []
        modell = {
            "cad": "solidworks",
            "datei": os.path.abspath(pfad),
            "einheit": "mm",
            "werkstoff": self._werkstoff(doc),
            "masse_kg": runde(mp.Mass(), 4) if mp else None,
            "volumen_mm3": runde(mp.Volume() * 1e9, 1) if mp else None,
            "huelle_mm": runde([v * MM for v in box], 3) if box else None,
            "eigenschaften": props,
            "features": feats,
            "flaechen": flaechen,
        }
        modell["merkmale"] = zusammenfassen(flaechen)
        self._flaechen_cache = {f["id"]: f for f in flaechen}
        return modell

    def _baugruppe(self, doc, pfad):
        """Baugruppe: Komponenten (Pfad, Lage, unterdrückt, fehlend, Normteil), Masse und Kollisionen."""
        try:
            doc.ResolveAllLightWeightComponents(False)
        except Exception:
            pass
        komps = []
        for c in liste(doc.GetComponents(False)) or []:
            p = M(c, "GetPathName") or ""
            k = {"name": M(c, "Name2"), "datei": p, "unterdrueckt": bool(M(c, "IsSuppressed")),
                 "fehlt": bool(p) and not os.path.exists(p), "konfiguration": M(c, "ReferencedConfiguration")}
            try:
                xf = liste(M(M(c, "Transform2"), "ArrayData"))
                k["lage_mm"] = runde([v * MM for v in xf[9:12]], 3)
                k["drehung"] = runde(xf[0:9], 6)
            except Exception:
                pass
            md = M(c, "GetModelDoc2")
            toolbox = "solidworks data" in p.lower() or "toolbox" in p.lower()
            if md is not None:
                try:
                    toolbox = toolbox or bool(M(M(md, "Extension"), "ToolboxPartType"))
                except Exception:
                    pass
                if M(md, "GetType") == DOC_PART:
                    k["werkstoff"] = self._werkstoff(md)
            k["normteil_toolbox"] = toolbox
            komps.append(k)
        mp = M(M(doc, "Extension"), "CreateMassProperty")
        kollisionen = []
        try:
            idm = M(doc, "InterferenceDetectionManager")
            idm.TreatCoincidenceAsInterference = False
            idm.IncludeMultibodyPartInterferences = False
            for i in liste(idm.GetInterferences()) or []:
                namen = [M(c, "Name2") for c in liste(M(i, "Components"))]
                k = {"komponenten": namen, "volumen_mm3": runde(M(i, "Volume") * 1e9, 3)}
                if any(re.search(r"gewinde|schraube|screw|bolt|stift|zapfen|mutter|nut", n, re.I) for n in namen):
                    k["hinweis"] = "vermutlich Gewindeeingriff (Bolzen gegen Kernloch) – meist gewollt"
                kollisionen.append(k)
            idm.Done()
        except Exception as ex:
            kollisionen = [{"fehler": f"Kollisionsprüfung nicht möglich: {ex}"}]
        modell = {"cad": "solidworks", "typ": "baugruppe", "datei": os.path.abspath(pfad), "einheit": "mm",
                  "masse_kg": runde(mp.Mass(), 4) if mp else None, "komponenten": komps,
                  "fehlende": [k["datei"] for k in komps if k["fehlt"]],
                  "normteile_toolbox": sorted({os.path.basename(k["datei"]) for k in komps if k["normteil_toolbox"]}),
                  "kollisionen": kollisionen, "flaechen": [], "merkmale": {"achsen": [], "durchmesser": []}}
        self._flaechen_cache = {}
        return modell

    def _werkstoff(self, doc):
        try:
            v = M(doc, "MaterialIdName")
            return v.split("|")[1] if v and "|" in v else (v or None)
        except Exception:
            return None

    def _flaeche(self, ext, face, fid, body_index):
        surf = M(face, "GetSurface")
        box = [v * MM for v in liste(M(face, "GetBox"))]
        rec = {"id": fid, "koerper": body_index, "flaeche_mm2": runde(M(face, "GetArea") * 1e6, 2),
               "kanten": M(face, "GetEdgeCount"), "box": runde(box, 3)}
        if M(surf, "IsPlane"):
            p = liste(M(surf, "PlaneParams"))
            nrm = norm(liste(M(face, "Normal")))  # zeigt aus dem Material heraus
            pt = [v * MM for v in p[3:6]]
            rec.update(typ="ebene", normale=runde(nrm, 6), lage=runde(dot(pt, nrm), 4))
            ax = achsname(nrm)
            if ax:
                rec["normale_achse"] = ax
                rec[ax[1].lower()] = runde(pt["XYZ".index(ax[1])], 4)
        elif M(surf, "IsCylinder"):
            c = liste(M(surf, "CylinderParams"))
            a, o = self._achse(c[0:3], c[3:6])
            rec.update(typ="zylinder", art=self._art(face, o, a), d=runde(2 * c[6] * MM, 4),
                       achse={"punkt": runde(o, 4), "richtung": runde(a, 6)})
            rec["bereich"] = self._axialbereich(box, o, a)
            ax = achsname(a)
            if ax:
                rec["achse"]["name"] = ax[1]
        elif M(surf, "IsCone"):
            c = liste(M(surf, "ConeParams"))
            a, o = self._achse(c[0:3], c[3:6])
            rec.update(typ="kegel", art=self._art(face, o, a), halber_winkel_grad=runde(math.degrees(c[7]), 4),
                       achse={"punkt": runde(o, 4), "richtung": runde(a, 6)})
            rec["bereich"] = self._axialbereich(box, o, a)
        elif M(surf, "IsSphere"):
            s = liste(M(surf, "SphereParams"))
            rec.update(typ="kugel", mitte=runde([v * MM for v in s[0:3]], 4), d=runde(2 * s[3] * MM, 4))
        elif M(surf, "IsTorus"):
            t = liste(M(surf, "TorusParams"))
            rec.update(typ="torus", mitte=runde([v * MM for v in t[0:3]], 4), achse=runde(norm(t[3:6]), 6),
                       r_gross=runde(t[6] * MM, 4), r_klein=runde(t[7] * MM, 4))
        else:
            rec["typ"] = "freiform"
        try:
            rec["ref"] = b64(ext.GetPersistReference3(face))
        except Exception:
            rec["ref"] = None
        return rec

    @staticmethod
    def _achse(o_m, a_raw):
        """Achse einheitlich ausrichten (größte Komponente positiv), Punkt = Lotfußpunkt zum Ursprung, mm."""
        a = norm(a_raw)
        i = max(range(3), key=lambda k: abs(a[k]))
        if a[i] < 0:
            a = [-x for x in a]
        o = [v * MM for v in o_m]
        t = dot(o, a)
        return a, [o[k] - t * a[k] for k in range(3)]

    @staticmethod
    def _art(face, o, a):
        """'aussen' (Welle, Bund) oder 'innen' (Bohrung) aus Tessellationspunkt und -normale."""
        pts = liste(M(face, "GetTessTriangles", True))
        nrm = liste(M(face, "GetTessNorms"))
        if len(pts) < 3 or len(nrm) < 3:
            return "unbekannt"
        p = [pts[k] * MM - o[k] for k in range(3)]
        t = dot(p, a)
        radial = [p[k] - t * a[k] for k in range(3)]
        return "aussen" if dot(radial, nrm[0:3]) > 0 else "innen"

    @staticmethod
    def _axialbereich(box, o, a):
        xs = [box[0], box[3]]
        ys = [box[1], box[4]]
        zs = [box[2], box[5]]
        ts = [dot([x - o[0], y - o[1], z - o[2]], a) for x in xs for y in ys for z in zs]
        return runde([min(ts), max(ts)], 3)

    def flaeche_aus_ref(self, doc, ref):
        err = byref_int()
        pid = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_UI1, unb64(ref))
        obj = M(doc, "Extension").GetObjectByPersistReference3(pid, err)
        if obj is None:
            raise CadFehler(f"Fläche nicht mehr auffindbar (Code {err.value}) – Teil neu analysieren")
        return obj

    # ------------------------------------------------------------------ Zeichnung
    def zeichnen(self, auftrag, basis="."):
        """Erzeugt aus einem Zeichnungsauftrag eine SolidWorks-Zeichnung (.SLDDRW + PDF).

        Neu angelegt (Blatt aus Vorlage/Blattformat) oder – mit blatt.zeichnung – eine vorhandene Zeichnung
        überarbeitet: Kopie, Blattformat und Schriftfeld bleiben, alte Ansichten und Beschriftungen gehen."""
        prot = Protokoll()
        teil = _pfad(auftrag["teil"], basis)
        aus = auftrag.get("ausgabe") or {}
        if isinstance(aus, str):
            aus = {"name": aus}
        ordner = _pfad(aus.get("ordner", os.path.dirname(teil)), basis)
        name = aus.get("name") or auftrag.get("eigenschaften", {}).get("Zeichnungsnummer") \
            or os.path.splitext(os.path.basename(teil))[0]
        os.makedirs(ordner, exist_ok=True)
        ziel = os.path.join(ordner, name + ".SLDDRW")
        if len(ziel) > 250:
            raise CadFehler(f"Pfad zu lang für SolidWorks ({len(ziel)} Zeichen): {ziel}")
        if auftrag.get("teil_kopie"):
            teil = self._teil_kopie(teil, auftrag["teil_kopie"], ordner, prot)
        modell = self.analysieren(teil)
        self.fl = {f["id"]: f for f in modell["flaechen"]}
        part = self.oeffnen(teil)
        b = auftrag.get("blatt", {})
        s1, s2 = _massstab(b.get("massstab", "1:1"))
        if b.get("zeichnung"):
            drw, sheet, paper, W, H = self._ueberarbeiten(_pfad(b["zeichnung"], basis), ziel, auftrag, prot)
            sheet.SetProperties2(paper, 12, s1, s2, True, W, H, True)
        else:
            fmt = str(b.get("format", "A3")).upper()
            if fmt not in PAPER:
                raise CadFehler(f"Blattformat {fmt} unbekannt ({', '.join(PAPER)})")
            paper, W, H = PAPER[fmt]
            vorlage = _pfad(b["vorlage"], basis) if b.get("vorlage") else self.sw.GetUserPreferenceStringValue(10)
            drw = self.sw.NewDocument(vorlage, paper, W, H)
            if drw is None:
                raise CadFehler(f"Zeichnung konnte nicht angelegt werden (Vorlage {vorlage})")
            self.drw = drw
            blattformat = _pfad(b["blattformat"], basis) if b.get("blattformat") else self._standard_blattformat(fmt)
            sheet = drw.GetCurrentSheet()
            drw.SetupSheet6(sheet.GetName(), paper, 12, s1, s2, True, blattformat or "", W, H, "Standard", True,
                            0, 0, 0, 0, 0, 0)
            sheet.SetProperties2(paper, 12, s1, s2, True, W, H, True)
            prot.ok("Blatt", f"{fmt}, {s1}:{s2}, Format {os.path.basename(blattformat or '(Vorlage)')}")
        self.blatt_mm = (W * MM, H * MM)
        self._vorher = self._annotationsnamen()

        # Ansichten
        self.ansichten = {}
        for va in auftrag.get("ansichten", []):
            try:
                info = self._neue_ansicht(va, teil, part, (s1, s2))
                prot.ok("Ansicht", info)
            except Exception as ex:
                prot.fehler("Ansicht", f"{va.get('id', va.get('richtung'))}: {ex}")
            finally:
                drw.ClearSelection2(True)
        sheet.SetProperties2(paper, 12, s1, s2, True, W, H, True)  # Ansichten setzen den Blattmaßstab zurück
        drw.EditRebuild3()
        for a in self.ansichten.values():
            a.aktualisieren()

        if auftrag.get("mittellinien", "auto") == "auto":
            self._mittellinien(modell, prot)

        self.masse = {}
        self.ersatztexte = []
        for m in auftrag.get("masse", []):
            self._schritt(prot, "Maß", m, self._mass)
        for d in auftrag.get("bezuege", []):
            self._schritt(prot, "Bezug", d, self._bezug)
        for g in auftrag.get("rahmen", []):
            self._schritt(prot, "Toleranzrahmen", g, self._rahmen)
        for s in auftrag.get("oberflaechen", []):
            self._schritt(prot, "Oberfläche", s, self._oberflaeche)
        if auftrag.get("sammel_oberflaeche"):
            self._schritt(prot, "Oberfläche", auftrag["sammel_oberflaeche"], self._sammel_oberflaeche)
        for n in auftrag.get("hinweise", []):
            self._schritt(prot, "Hinweis", n, self._hinweis)
        for n in auftrag.get("beschriftungen", []):
            self._schritt(prot, "Beschriftung", n, self._beschriftung)
        if auftrag.get("stueckliste"):
            self._schritt(prot, "Stückliste", auftrag["stueckliste"], lambda st: self._stueckliste(st, part, prot))
        if auftrag.get("positionsnummern"):
            self._schritt(prot, "Positionsnummern", auftrag["positionsnummern"],
                          lambda pn: self._positionsnummern(pn, prot))
        if auftrag.get("format_texte"):
            self._format_texte(auftrag["format_texte"], prot)

        self._eigenschaften(part, drw, auftrag.get("eigenschaften", {}), modell, prot)
        drw.ClearSelection2(True)
        drw.ForceRebuild3(False)
        for dd, text in self.ersatztexte:  # SolidWorks ergänzt bei Durchmessern beim Neuaufbau wieder ⌀
            dd.SetText(1, text)
        drw.EditRebuild3()
        if auftrag.get("ueberlappung_pruefen", True):
            try:
                self._ueberlappungen(prot)
            except Exception as ex:
                prot.warnung("Überlappung", f"Prüfung nicht möglich: {ex}")

        # Speichern
        err, warn = byref_int(), byref_int()
        ok = drw.Extension().SaveAs3(ziel, 0, 1, NUL(), NUL(), err, warn)
        if ok:
            self._merken(ziel)
        prot.eintrag("Speichern", ok, ziel if ok else f"Fehlercode {err.value}")
        if aus.get("pdf", True):
            pdf = os.path.splitext(ziel)[0] + ".pdf"
            err = byref_int()
            ok = drw.Extension().SaveAs3(pdf, 0, 1, self.sw.GetExportFileData(1), NUL(), err, byref_int())
            prot.eintrag("PDF", ok, pdf if ok else f"Fehlercode {err.value}")
        if aus.get("dxf"):
            dxf = os.path.splitext(ziel)[0] + ".dxf"
            err = byref_int()
            ok = drw.Extension().SaveAs3(dxf, 0, 1, NUL(), NUL(), err, byref_int())
            prot.eintrag("DXF", ok, dxf if ok else f"Fehlercode {err.value}")
        return prot.ergebnis(ziel)

    def exportieren(self, pfad, formate=("pdf",)):
        """Vorhandene Zeichnung öffnen und als PDF/DXF ausgeben (z. B. für /zeichnung-pruefen)."""
        drw = self.oeffnen(pfad)
        if drw.GetType() != DOC_DRW:
            raise CadFehler("Export ist für Zeichnungen (.SLDDRW) gedacht")
        aus = []
        for f in formate:
            ziel = os.path.splitext(os.path.abspath(pfad))[0] + "." + f
            daten = self.sw.GetExportFileData(1) if f == "pdf" else NUL()
            err = byref_int()
            if drw.Extension().SaveAs3(ziel, 0, 1 | 2, daten, NUL(), err, byref_int()):
                aus.append(ziel)
            else:
                raise CadFehler(f"Export {f} fehlgeschlagen (Code {err.value})")
        return aus

    # ---- Überarbeiten, Teilekopie
    def _teil_kopie(self, teil, kopie, ordner, prot):
        """Teil in den Ausgabeordner kopieren und dort ändern (Gewindetiefen, Eigenschaften, Farbe) – das
        Original bleibt unberührt. Für Zeichnungen, die zusammen mit den 3D-Dateien weitergegeben werden."""
        ziel = os.path.join(ordner, os.path.basename(teil))
        if os.path.normcase(os.path.abspath(ziel)) != os.path.normcase(os.path.abspath(teil)):
            self._dokument_freigeben(ziel)
            shutil.copy2(teil, ziel)
        doc = self.oeffnen(ziel)
        gew = {g["feature"]: g["tiefe"] for g in kopie.get("gewinde", [])}
        f = M(doc, "FirstFeature")
        while f is not None and gew:
            if M(f, "Name") in gew:
                d = f.GetDefinition()
                d.AccessSelections(doc, NUL())
                alt = d.ThreadDepth() * MM
                d.ThreadDepth = gew[M(f, "Name")] / MM
                ok = f.ModifyDefinition(d, doc, NUL())
                doc.ForceRebuild3(False)
                neu = f.GetDefinition().ThreadDepth() * MM
                prot.eintrag("Gewinde", ok and abs(neu - gew[M(f, "Name")]) < 0.01,
                             f"{M(f, 'Name')}: Gewindetiefe {_zahl(alt)} -> {_zahl(neu)} mm")
            f = M(f, "GetNextFeature")
        cpm = doc.Extension().CustomPropertyManager("")
        for k, v in kopie.get("eigenschaften", {}).items():
            for n in EIGENSCHAFTEN.get(k, [k]):
                cpm.Add3(n, 30, str(v), 2)
        if kopie.get("farbe"):
            farbe_setzen(doc, kopie["farbe"])
        ok = doc.Extension().SaveAs3(ziel, 0, 1, NUL(), NUL(), byref_int(), byref_int())
        prot.eintrag("Teilekopie", ok, ziel)
        return ziel

    def _dokument_freigeben(self, pfad):
        """Ein offenes Dokument dieses Pfads schließen, damit es überschrieben werden kann – aber nur ohne
        ungespeicherte Änderungen."""
        d = self.sw.GetOpenDocumentByName(os.path.abspath(pfad))
        if d is None:
            return
        if M(d, "GetSaveFlag"):
            raise CadFehler(f"{pfad} ist in SolidWorks mit ungespeicherten Änderungen offen – bitte speichern "
                            f"oder schließen")
        self.sw.CloseDoc(M(d, "GetTitle"))

    def _ueberarbeiten(self, quelle, ziel, auftrag, prot):
        """Vorhandene Zeichnung als Träger: Kopie öffnen, Ansichten und lose Beschriftungen löschen.
        Formattexte (Schriftfeld) und Notizen bleiben, außer ihr Text steht in blatt.loesch_texte."""
        if not os.path.exists(quelle):
            raise CadFehler(f"Zeichnung nicht gefunden: {quelle}")
        if os.path.normcase(os.path.abspath(quelle)) != os.path.normcase(os.path.abspath(ziel)):
            self._dokument_freigeben(ziel)
            shutil.copy2(quelle, ziel)
        drw = self.oeffnen(ziel)
        if drw.GetType() != DOC_DRW:
            raise CadFehler("blatt.zeichnung muss eine .SLDDRW sein")
        self.drw = drw
        blatt = drw.GetFirstView()
        tabellen = 0
        if not auftrag.get("blatt", {}).get("tabellen_behalten"):  # alte Stücklisten überleben das Löschen
            drw.ClearSelection2(True)                               # der Ansichten und verlören ihre Texte
            v = blatt
            while v is not None:
                for t in liste(v.GetTableAnnotations()) or []:
                    t = t if isinstance(t, O) else O(t)
                    if t.GetAnnotation().Select3(True, drw.SelectionManager().CreateSelectData()):
                        tabellen += 1
                v = v.GetNextView()
            if tabellen:
                drw.EditDelete()
        namen = []
        v = blatt.GetNextView()
        while v is not None:
            namen.append(v.GetName2())
            v = v.GetNextView()
        drw.ClearSelection2(True)
        for n in namen:
            drw.Extension().SelectByID2(n, "DRAWINGVIEW", 0, 0, 0, True, 0, NUL(), 0)
        if namen:
            drw.EditDelete()
        weg_texte = set(auftrag.get("blatt", {}).get("loesch_texte", []))
        weg = 0
        drw.ClearSelection2(True)
        for an in liste(blatt.GetAnnotations()) or []:
            an = an if isinstance(an, O) else O(an)
            txt = ""
            if an.GetType() == 6:
                try:
                    txt = (an.GetSpecificAnnotation().GetText() or "").strip()
                except Exception:
                    pass
            # 2 Bezug, 4 Maß, 5 Toleranzrahmen, 7 Oberfläche. Notizen (6) nur auf Wunsch – sonst gingen
            # Schriftfeldtexte verloren.
            if an.GetType() in (2, 4, 5, 7) or (txt and txt in weg_texte):
                an.Select3(True, drw.SelectionManager().CreateSelectData())
                weg += 1
        if weg:
            drw.EditDelete()
        sheet = drw.GetCurrentSheet()
        pr = liste(sheet.GetProperties2())
        W, H = float(pr[5]), float(pr[6])
        prot.ok("Blatt", f"überarbeitet aus {os.path.basename(quelle)}: {len(namen)} Ansichten, {tabellen} Tabellen "
                         f"und {weg} lose Beschriftungen entfernt, Blatt {W * MM:.0f} × {H * MM:.0f} mm")
        return drw, sheet, int(pr[0]), W, H

    def _annotationsnamen(self):
        out = set()
        v = self.drw.GetFirstView()
        while v is not None:
            for an in liste(v.GetAnnotations()) or []:
                try:
                    out.add((v.GetName2(), M(an, "GetName")))
                except Exception:
                    pass
            v = v.GetNextView()
        return out

    # ---- Ansichten
    def _neue_ansicht(self, va, teil, part, blatt_massstab):
        drw = self.drw
        vid, typ = va.get("id", va.get("richtung", "vorne")), va.get("typ", "modell")
        W, H = self.blatt_mm
        x, y = va.get("pos", [W / 2, H / 2])
        if typ == "modell":
            if va.get("normale"):
                v = self._ansicht_nach_normale(teil, part, va, x, y)
            else:
                name = self._modellansicht(part, va.get("richtung", "vorne"))
                v = drw.CreateDrawViewFromModelView3(teil, name, x / MM, y / MM, 0)
            if v is not None and not va.get("massstab"):
                v.ScaleDecimal = blatt_massstab[0] / blatt_massstab[1]
        elif typ == "schnitt":
            pa = self._ansicht_id(va["von"])
            drw.ClearSelection2(True)
            drw.ActivateView(pa.name)
            sk = drw.SketchManager()
            if va.get("durch") is not None:
                c = _skizzenpunkt(pa, va["durch"])
                h = va.get("halblaenge", 50) / MM / pa.s
                pts = [[c[0], c[1] + h], [c[0], c[1] - h]] if va.get("blatt", "senkrecht") == "senkrecht" \
                    else [[c[0] - h, c[1]], [c[0] + h, c[1]]]
            else:
                pts = [_skizzenpunkt(pa, p) for p in va["linie"]]
            if va.get("umkehren"):
                pts.reverse()
            segs = [sk.CreateLine(p0[0], p0[1], 0, p1[0], p1[1], 0) for p0, p1 in zip(pts, pts[1:])]
            drw.ClearSelection2(True)
            for s_ in segs:
                s_.Select4(True, NUL())
            v = drw.CreateSectionViewAt5(x / MM, y / MM, 0, va.get("label", "A"), va.get("optionen", 0), NUL(), 0)
        elif typ == "detail":
            pa = self._ansicht_id(va["von"])
            drw.ClearSelection2(True)
            drw.ActivateView(pa.name)
            c = _skizzenpunkt(pa, va["mitte"])
            kreis = drw.SketchManager().CreateCircleByRadius(c[0], c[1], 0, va["r"] / MM)
            drw.ClearSelection2(True)
            kreis.Select4(False, NUL())
            m1, m2 = _massstab(va.get("massstab", "2:1"))
            v = drw.CreateDetailViewAt4(x / MM, y / MM, 0, 0, m1, m2, va.get("label", "Z"), 0, True, False, False, 5)
            va = dict(va)
            va.pop("massstab", None)
        elif typ == "ausbruch":
            pa = self._ansicht_id(va["in"])
            drw.ClearSelection2(True)
            drw.ActivateView(pa.name)
            sk = drw.SketchManager()
            if va.get("rechteck"):
                p0, p1 = (_skizzenpunkt(pa, p) for p in va["rechteck"])
                ents = sk.CreateCornerRectangle(p0[0], p0[1], 0, p1[0], p1[1], 0)
                drw.ClearSelection2(True)
                for e in liste(ents):
                    (e if isinstance(e, O) else O(e)).Select4(True, NUL())
            else:
                c = _skizzenpunkt(pa, va["mitte"])
                kreis = sk.CreateCircleByRadius(c[0], c[1], 0, va["r"] / MM)
                drw.ClearSelection2(True)
                kreis.Select4(False, NUL())
            if drw.CreateBreakOutSection(va["tiefe"] / MM) is None:
                raise CadFehler("Ausbruch nicht erzeugt (Kontur muss ganz in der Ansicht liegen)")
            drw.EditRebuild3()
            pa.aktualisieren()
            return f"Ausbruch in {va['in']}, Tiefe {_zahl(va['tiefe'])} mm"
        else:
            raise CadFehler(f"Ansichtstyp '{typ}' unbekannt (modell, schnitt, detail, ausbruch)")
        if v is None:
            raise CadFehler(f"SolidWorks hat die Ansicht ({typ}) nicht erzeugt – Lage/Linie prüfen")
        if va.get("massstab"):
            m1, m2 = _massstab(va["massstab"])
            v.ScaleDecimal = m1 / m2
        if va.get("drehen"):
            v.Angle = math.radians(va["drehen"])
        if va.get("hlv") is not None:  # verdeckte Kanten: 1 = sichtbar (gestrichelt), 2 = entfernt
            v.SetDisplayMode3(False, 1 if va["hlv"] else 2, False, True)
        v.Position = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [x / MM, y / MM])
        drw.EditRebuild3()
        if va.get("label_pos"):
            for an in liste(v.GetAnnotations()) or []:
                an = an if isinstance(an, O) else O(an)
                if an.GetType() == 6:
                    an.SetPosition2(va["label_pos"][0] / MM, va["label_pos"][1] / MM, 0)
        a = _Detailansicht(v, self, va["mitte"], va.get("probe")) if typ == "detail" else _Ansicht(v)
        self.ansichten[vid] = a
        return (f"{vid}: {typ} {v.GetName2()} bei {x:.0f}/{y:.0f} mm, 1:{1 / v.ScaleDecimal():.3g}, "
                f"Blick {[round(c, 2) for c in a.normale()]}")

    def _ansicht_id(self, vid):
        if vid not in self.ansichten:
            raise CadFehler(f"Ansicht '{vid}' existiert (noch) nicht")
        return self.ansichten[vid]

    def _ansicht_nach_normale(self, teil, part, va, x, y):
        """Normansicht suchen, deren Blickrichtung 'normale' (und optional Blatt-rechts 'rechts') ist –
        unabhängig davon, wie das Modell im Raum liegt."""
        for r in ("vorne", "hinten", "oben", "unten", "links", "rechts"):
            try:
                name = self._modellansicht(part, r)
            except CadFehler:
                continue
            v = self.drw.CreateDrawViewFromModelView3(teil, name, x / MM, y / MM, 0)
            if v is None:
                continue
            a = _Ansicht(v)
            if _nah(a.normale(), va["normale"]) and (not va.get("rechts") or _nah(a.rechts(), va["rechts"])):
                return v
            self.drw.ClearSelection2(True)
            self.drw.Extension().SelectByID2(v.GetName2(), "DRAWINGVIEW", 0, 0, 0, False, 0, NUL(), 0)
            self.drw.EditDelete()
        raise CadFehler(f"keine Normansicht mit Blickrichtung {va['normale']}"
                        + (f" und rechts {va['rechts']}" if va.get("rechts") else "")
                        + " – ohne 'rechts' versuchen und mit 'drehen' ausrichten")

    # ---- Baugruppenzeichnung
    def _stueckliste(self, st, part, prot):
        a = self._ansicht_id(st.get("ansicht") or next(iter(self.ansichten)))
        self.drw.ClearSelection2(True)
        self.drw.Extension().SelectByID2(a.name, "DRAWINGVIEW", 0, 0, 0, False, 0, NUL(), 0)
        typ = {"teile": 1, "oberste": 2, "eingerueckt": 3}.get(st.get("typ", "oberste"), st.get("typ", 2))
        anker = {"oben_links": 1, "oben_rechts": 2, "unten_links": 3, "unten_rechts": 4}.get(
            st.get("anker", "unten_links"), st.get("anker", 3))
        konf = st.get("konfiguration") or M(M(M(part, "ConfigurationManager"), "ActiveConfiguration"), "Name")
        vorlage = st.get("vorlage") or self._stuecklistenvorlage()
        x, y = st["pos"]
        t = a.v.InsertBomTable4(False, x / MM, y / MM, anker, typ, konf, vorlage, False, 0, False)
        if t is None:
            raise CadFehler(f"Stückliste nicht eingefügt (Vorlage {vorlage}, Konfiguration {konf})")
        t = t if isinstance(t, O) else O(t)
        for i, w in enumerate(st.get("spaltenbreiten", [])):
            if w:
                t.SetColumnWidth(i, w / MM, 0)
        if st.get("zeilenhoehe"):
            for r in range(t.RowCount()):
                t.SetRowHeight(r, st["zeilenhoehe"] / MM, 0)
        ersetzen = []
        for such, werte in st.get("zeilen", {}).items():  # Zellen der Zeile, die 'such' enthält, überschreiben
            treffer = [r for r in range(t.RowCount())
                       if any(such in (t.Text(r, c) or "") for c in range(t.ColumnCount()))]
            if not treffer:
                prot.warnung("Stückliste", f"keine Zeile enthält '{such}'")
            ersetzen += [(r, int(c), w) for r in treffer for c, w in werte.items()]
        for r, c, txt in ersetzen:
            did = t._o.GetIDsOfNames("Text")
            t._o.Invoke(did, 0, pythoncom.DISPATCH_PROPERTYPUT, False, r, c, txt)
        return f"{t.RowCount() - 1} Zeilen, Typ {typ}, Konfiguration {konf}"

    def _stuecklistenvorlage(self):
        exe = self.sw.GetExecutablePath()  # je nach Version Ordner (8.3-Kurzname) oder Programmdatei
        wurzel = exe if os.path.isdir(exe) else os.path.dirname(exe)
        for sp in (self.sw.GetCurrentLanguage(), "german", "english"):
            for n in ("bom-standard.sldbomtbt", "bom-all.sldbomtbt"):
                p = os.path.join(wurzel, "lang", sp, n)
                if os.path.exists(p):
                    return p
        raise CadFehler("keine Stücklistenvorlage gefunden – 'vorlage' angeben")

    def _positionsnummern(self, pn, prot):
        a = self._ansicht_id(pn.get("ansicht") or next(iter(self.ansichten)))
        self.drw.ClearSelection2(True)
        self.drw.Extension().SelectByID2(a.name, "DRAWINGVIEW", 0, 0, 0, False, 0, NUL(), 0)
        opt = self.drw.CreateAutoBalloonOptions()
        opt.Layout = {"quadrat": 1, "kreis": 2, "oben": 3, "unten": 4, "rechts": 5, "links": 6}.get(
            pn.get("anordnung", "kreis"), 2)
        if self.drw.AutoBalloon5(opt) is None:
            raise CadFehler("keine Positionsnummern erzeugt (Stückliste vorher anlegen)")
        lage = pn.get("lage", {})
        gesetzt = []
        for an in liste(a.v.GetAnnotations()) or []:
            an = an if isinstance(an, O) else O(an)
            if an.GetType() != 6:
                continue
            try:
                txt = (an.GetSpecificAnnotation().GetText() or "").strip()
            except Exception:
                continue
            if txt in lage:
                an.SetPosition2(lage[txt][0] / MM, lage[txt][1] / MM, 0)
                gesetzt.append(txt)
        fehlt = sorted(set(lage) - set(gesetzt))
        if fehlt:
            prot.warnung("Positionsnummern",
                         f"nicht gefunden (verdeckt?): {', '.join(fehlt)} – als Hinweis eintragen")
        return f"{a.name}: {len(gesetzt)} Nummern gesetzt"

    # ---- weitere Beschriftungen
    def _beschriftung(self, b):
        """Hinweislinie mit Text an Fläche, Punkt oder Maß (z. B. Rändel, Kantenangabe ISO 13715)."""
        a, anker = self._anhaengen(b)
        zeilen = b["text"] if isinstance(b["text"], list) else [b["text"]]
        note = self.drw.InsertNote(sw_text("\n".join(zeilen)))
        if note is None:
            raise CadFehler("Notiz nicht eingefügt")
        pos = self._lage(a, anker, b, [10, 10])
        note.GetAnnotation().SetPosition2(pos[0], pos[1], 0)
        return zeilen[0]

    def _sammel_oberflaeche(self, so):
        """Sammelangabe neben dem Schriftfeld (ISO 21920-1): Symbol mit Wert, dahinter '( √ )'."""
        self.drw.ClearSelection2(True)
        self.drw.ActivateSheet(self.drw.GetCurrentSheet().GetName())
        x, y = so["pos"]
        art = {"abtragen": 1, "beliebig": 0, "ohne": 2}[so.get("art", "abtragen")]
        sf = self.drw.Extension().InsertSurfaceFinishSymbol3(art, 2, x / MM, y / MM, 0, 0, 1,
                                                            "", "", "", "", "", "", "")
        if sf is None:
            raise CadFehler("Sammelangabe nicht eingefügt")
        if so.get("als_notiz"):  # SolidWorks druckt Rz-Werte im Symbol teils nicht ins PDF
            dx, dy = so["als_notiz"] if isinstance(so["als_notiz"], list) else (6, 4)
            nt = self.drw.InsertNote(sw_text(so["text"]))
            nt.GetAnnotation().SetPosition2((x + dx) / MM, (y + dy) / MM, 0)
        else:
            sf.SetText(8, sw_text(so["text"]))
        if so.get("klammer"):
            nt = self.drw.InsertNote("( √ )")
            nt.GetAnnotation().SetPosition2((x + so["klammer"]) / MM, (y + 3) / MM, 0)
        return "Sammelangabe " + so["text"]

    def _format_texte(self, eintraege, prot):
        """Texte im Blattformat (Schriftfeld) ändern: Treffer über 'suche' (Textteil, auch $PRP-Verweis)
        oder 'pos' [x, y] mm (±1 mm). Leerer Text leert das Feld."""
        drw = self.drw
        blatt = drw.GetFirstView()
        drw.EditTemplate()
        gefunden = set()
        try:
            n = blatt.GetFirstNote()
            while n is not None:
                p = [c * MM for c in liste(n.GetTextPoint2())[:2]]
                roh_text = n.PropertyLinkedText() or ""
                for i, e in enumerate(eintraege):
                    treffer = (e["suche"] in roh_text) if e.get("suche") else \
                        (abs(p[0] - e["pos"][0]) < 1.0 and abs(p[1] - e["pos"][1]) < 1.0)
                    if treffer:
                        n.SetText(sw_text(e["text"]))
                        gefunden.add(i)
                        prot.ok("Format", f"{e.get('suche') or e.get('pos')} -> {e['text']!r}")
                n = n.GetNext()
        finally:
            drw.EditSheet()
        for i, e in enumerate(eintraege):
            if i not in gefunden:
                prot.fehler("Format", f"kein Formattext zu {e.get('suche') or e.get('pos')}")

    # ---- Überlappungen
    def _ueberlappungen(self, prot):
        """Grobe Kollisionsprüfung der Beschriftungstexte (Hüllrechtecke aus Textlage und -höhe, Breite
        geschätzt) untereinander, mit fremden Ansichten und dem Blattrand. Ergebnis sind Warnungen; die
        Sichtprüfung des PDFs bleibt nötig."""
        W, H = self.blatt_mm
        kaesten, ansichten = [], []
        v = self.drw.GetFirstView()
        erste = True
        while v is not None:
            vname = v.GetName2()
            if not erste:
                try:
                    rund = v.GetDetail() is not None  # Einzelheit: runder Ausschnitt im eckigen Umriss
                except Exception:
                    rund = False
                ansichten.append((vname, [c * MM for c in liste(v.GetOutline())], rund))
            for an in liste(v.GetAnnotations()) or []:
                an = an if isinstance(an, O) else O(an)
                try:
                    if an.GetType() not in (2, 4, 5, 6, 7):
                        continue
                    name = an.GetName()
                    if (vname, name) in self._vorher:
                        continue  # Schriftfeld/Format: nicht Teil dieses Auftrags
                    box = _textkasten(an)
                except Exception:
                    continue
                if box:
                    kaesten.append((f"{vname}/{name}", vname, box))
            kaesten += [(f"{vname}/{k}", vname, b) for k, b in _kennbuchstaben(v)]
            erste = False
            v = v.GetNextView()
        n = 0
        for i, (na, va, ba) in enumerate(kaesten):
            if ba[0] < 0 or ba[1] < 0 or ba[2] > W or ba[3] > H:
                prot.warnung("Überlappung", f"{na} ragt über den Blattrand")
                n += 1
            for nb, _, bb in kaesten[i + 1:]:
                if _ueberschneidung(ba, bb) > 0.5:
                    prot.warnung("Überlappung", f"{na} überdeckt {nb}")
                    n += 1
            flaeche = max((ba[2] - ba[0]) * (ba[3] - ba[1]), 1e-6)
            for vn, ol, rund in ansichten:  # Umriss ist ein Rechteck: erst ab 30 % Überdeckung melden
                if vn == va:
                    continue
                if rund:
                    cx, cy, r = (ol[0] + ol[2]) / 2, (ol[1] + ol[3]) / 2, min(ol[2] - ol[0], ol[3] - ol[1]) / 2
                    nx, ny = min(max(cx, ba[0]), ba[2]), min(max(cy, ba[1]), ba[3])
                    trifft = math.hypot(nx - cx, ny - cy) < r - 1.0
                else:
                    trifft = _ueberschneidung(ba, ol) > 0.3 * flaeche
                if trifft:
                    prot.warnung("Überlappung", f"{na} liegt in Ansicht {vn}")
                    n += 1
        if not n:
            prot.ok("Überlappung", f"{len(kaesten)} Beschriftungen ohne Überschneidung (geschätzte Textkästen)")

    # ---- Hilfen Zeichnung
    def _schritt(self, prot, art, spec, fn):
        try:
            info = fn(spec)
            prot.ok(art, info)
        except Exception as ex:  # einzelne Angaben dürfen scheitern, der Rest läuft weiter
            prot.fehler(art, f"{spec.get('id') or spec.get('zellen') or spec.get('text') or spec}: {ex}")
        finally:
            self.drw.ClearSelection2(True)

    def _standard_blattformat(self, fmt):
        tmpl = self.sw.GetUserPreferenceStringValue(10)
        base = os.path.dirname(os.path.dirname(tmpl)) if tmpl else ""
        sprachen = []
        try:
            sprachen.append(self.sw.GetCurrentLanguage())
        except Exception:
            pass
        sprachen += ["german", "english"]
        name = {"A4H": "a4 - iso", "A4": "a4 - iso", "A4Q": "a4 - landscape"}.get(fmt, f"{fmt.lower()} - iso")
        for sp in sprachen:
            p = os.path.join(base, "lang", sp, "sheetformat", name + ".slddrt")
            if os.path.exists(p):
                return p
        return None

    def _modellansicht(self, part, richtung):
        vorhanden = liste(part.GetModelViewNames())
        if richtung in vorhanden:
            return richtung
        if f"Plan {richtung}" in vorhanden:  # Teil aus dem Bauplan: Ansichten mit Z oben wie in FreeCAD
            return f"Plan {richtung}"
        for n in VIEW_NAMES.get(str(richtung).lower(), [richtung]):
            if n in vorhanden:
                return n
        raise CadFehler(f"Ansicht '{richtung}' nicht gefunden (vorhanden: {', '.join(vorhanden)})")

    def _ansicht(self, spec):
        vid = spec.get("ansicht") or next(iter(self.ansichten))
        if vid not in self.ansichten:
            raise CadFehler(f"Ansicht '{vid}' existiert nicht")
        a = self.ansichten[vid]
        self.drw.ActivateView(a.name)
        return a

    def _f(self, fid):
        if fid not in self.fl:
            raise CadFehler(f"Fläche {fid} nicht in der Analyse")
        return self.fl[fid]

    def _waehle(self, punkt, typen, anhaengen=False):
        sm = self.drw.SelectionManager()
        vorher = sm.GetSelectedObjectCount2(-1) if anhaengen else 0
        # SolidWorks trifft Konturen je nach Lage nur mit bestimmtem Typ oder knapp neben der Linie
        erlaubt = {SEL_TYP[t] for t in typen if t in SEL_TYP}
        d = 0.0003
        for typ in list(typen) + [""]:
            for dx, dy in ((0, 0), (0, -d), (0, d), (-d, 0), (d, 0)):
                if not self.drw.Extension().SelectByID2("", typ, punkt[0] + dx, punkt[1] + dy, 0, anhaengen, 0,
                                                        NUL(), 0):
                    continue
                n = sm.GetSelectedObjectCount2(-1)
                if n > vorher and sm.GetSelectedObjectType3(n, -1) in erlaubt:
                    return typ
                if n > vorher:  # falsches Element erwischt: wieder abwählen
                    sm.DeSelect2(n, -1)
        raise CadFehler(f"an Blattpunkt {punkt[0] * MM:.1f}/{punkt[1] * MM:.1f} mm nichts auswählbar")

    def _anhaengepunkt(self, a, spec):
        """Blattpunkt (m) auf der sichtbaren Kontur der Fläche und passende Auswahltypen."""
        if spec.get("punkt"):
            return a.p(spec["punkt"]), ["EDGE", "SILHOUETTE", "FACE"]
        f = self._f(spec["flaeche"])
        if f["typ"] in ("zylinder", "kegel"):
            oben, unten, seitlich = a.zylinderpunkte(f, spec.get("bei"))
            if not seitlich:
                return oben, ["EDGE"]
            return (unten if spec.get("seite") == "unten" else oben), ["SILHOUETTE", "EDGE"]
        if f["typ"] == "ebene":
            p, kante = a.ebenenpunkt(f, spec.get("anteil", 0.8))
            return p, (["EDGE", "SILHOUETTE"] if kante else ["FACE"])
        return a.p(_mitte(f["box"])), ["EDGE", "FACE", "SILHOUETTE"]

    def _lage(self, a, anker, spec, standard):
        """Position einer Beschriftung in m: 'pos' absolut (mm) oder 'versatz' [dx, dy] mm zum Anker."""
        if spec.get("pos"):
            return [spec["pos"][0] / MM, spec["pos"][1] / MM]
        dx, dy = spec.get("versatz", standard)
        return [anker[0] + dx / MM, anker[1] + dy / MM]

    def _mass(self, m):
        if m.get("typ") == "bohrung":
            return self._bohrungsangabe(m)
        a = self._ansicht(m)
        typ = m.get("typ", "abstand")
        if typ == "abstand":
            pa, ta = self._anhaengepunkt(a, {"flaeche": m["von"]} if "von" in m else {"punkt": m["punkt_a"]})
            pb, tb = self._anhaengepunkt(a, {"flaeche": m["bis"]} if "bis" in m else {"punkt": m["punkt_b"]})
            self._waehle(pa, ta)
            self._waehle(pb, tb, True)
            ol = a.outline()
            if m.get("pos"):
                loc = [m["pos"][0] / MM, m["pos"][1] / MM]
            else:
                seite, ab = m.get("lage", "unten"), m.get("abstand", 12) / MM
                mx, my = (pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2
                loc = {"unten": [mx, ol[1] - ab], "oben": [mx, ol[3] + ab],
                       "links": [ol[0] - ab, my], "rechts": [ol[2] + ab, my]}[seite]
            dd = self.drw.AddDimension2(loc[0], loc[1], 0)
        elif typ == "durchmesser":
            f = self._f(m["flaeche"])
            oben, unten, seitlich = a.zylinderpunkte(f, m.get("bei"))
            if seitlich:
                self._waehle(oben, ["SILHOUETTE", "EDGE"])
                self._waehle(unten, ["SILHOUETTE", "EDGE"], True)
                verschiebung = m.get("textpos", f["d"] * 0.3)
                mitte = [(oben[0] + unten[0]) / 2, (oben[1] + unten[1]) / 2]
                rich = a.richtung(f["achse"]["richtung"])
                quer = [-rich[1], rich[0]]
                loc = [mitte[0] + quer[0] * verschiebung / MM * a.s, mitte[1] + quer[1] * verschiebung / MM * a.s]
                if m.get("pos"):
                    loc = [m["pos"][0] / MM, m["pos"][1] / MM]
            else:
                self._waehle(oben, ["EDGE"])
                loc = self._lage(a, oben, m, [12, 12])
            dd = self.drw.AddDimension2(loc[0], loc[1], 0)
            if dd is not None and not m.get("text") and "<MOD-DIAM>" not in (dd.GetText(1) or ""):
                dd.SetText(1, "<MOD-DIAM>" + (dd.GetText(1) or ""))
        elif typ == "punkte":
            self._waehle(a.p(m["a"]), m.get("auswahl", ["EDGE", "SILHOUETTE"]))
            self._waehle(a.p(m["b"]), m.get("auswahl", ["EDGE", "SILHOUETTE"]), True)
            dd = self.drw.AddDimension2(m["pos"][0] / MM, m["pos"][1] / MM, 0)
        elif typ in ("radius", "kante"):
            self._waehle(a.p(m["punkt"]), ["EDGE", "SILHOUETTE"])
            dd = self.drw.AddDimension2(m["pos"][0] / MM, m["pos"][1] / MM, 0)
        else:
            raise CadFehler(f"Maßtyp '{typ}' unbekannt")
        if dd is None:
            raise CadFehler("SolidWorks hat kein Maß erzeugt (Auswahl prüfen)")
        wert = dd.GetDimension2(0).GetSystemValue2("") * MM
        soll = self._soll(m, typ)
        if soll is not None and abs(wert - soll) > m.get("soll_tol", 0.005):
            dd.GetAnnotation().Select3(False, self.drw.SelectionManager().CreateSelectData())
            self.drw.EditDelete()
            raise CadFehler(f"Maß zeigt {_zahl(wert)} statt {_zahl(soll)} mm – die Auswahl hat eine Nachbarkante "
                            f"getroffen (Maß wieder entfernt). 'bei'/'anteil' ändern, andere Ansicht oder "
                            f"'punkte'-Maß nehmen")
        self._toleranz(dd, m, wert)
        if m.get("pruef"):  # Prüfmaß (ISO 129-1): ovaler Rahmen
            dd.Inspection = True
            if not dd.Inspection():
                raise CadFehler("Prüfmaß-Rahmen nicht gesetzt")
        if m.get("id"):
            self.masse[m["id"]] = (dd, a, m)
        return f"{m.get('id', typ)} = {_zahl(wert)} mm" + (" (Prüfmaß)" if m.get("pruef") else "")

    def _bohrungsangabe(self, m):
        """Bohrungsangabe als Hinweis mit Hinweislinie an der Bohrungskante, Text waagrecht (ISO 129-1).
        Der Durchmesser der getroffenen Kante muss zu 'd' oder zum Gewinde-Nenndurchmesser passen."""
        a = self._ansicht(m)
        p = a.p(m["punkt"])
        self._waehle(p, ["EDGE", "SILHOUETTE"])
        ist, grund = None, ""
        try:
            obj = self.drw.SelectionManager().GetSelectedObject6(1, -1)
            kurve = obj.GetCurve()
            if kurve.IsCircle():
                ist = 2 * liste(kurve.CircleParams())[6] * MM
            else:
                grund = "keine Kreiskante getroffen"
        except Exception:  # Zeichnungskante ohne Kurvenzugriff: Durchmesser über ein Hilfsmaß messen
            try:
                dd = self.drw.AddDimension2(p[0] + 0.01, p[1] + 0.01, 0)
                if dd is not None:
                    ist = dd.GetDimension2(0).GetSystemValue2("") * MM
                    dd.GetAnnotation().Select3(False, self.drw.SelectionManager().CreateSelectData())
                    self.drw.EditDelete()
                    self.drw.ClearSelection2(True)
                    self._waehle(p, ["EDGE", "SILHOUETTE"])
                else:
                    grund = "kein Maß an der Kante möglich"
            except Exception as ex:
                grund = str(ex)[:80]
        erlaubt = [x for x in (m.get("d"), _nenndurchmesser(m.get("gewinde"))) if x]
        if ist is not None and erlaubt and not any(abs(ist - x) < 0.01 for x in erlaubt):
            raise CadFehler(f"Kante hat ⌀{_zahl(ist)} – passt nicht zu {', '.join(_zahl(x) for x in erlaubt)}; "
                            f"'punkt' auf die Bohrungskante legen")
        oben, unten = _bohrungstext(m)
        note = self.drw.InsertNote(sw_text(oben + ("\n" + unten if unten else "")))
        if note is None:
            raise CadFehler("Bohrungsangabe nicht eingefügt")
        pos = self._lage(a, p, m, [15, 15])
        note.GetAnnotation().SetPosition2(pos[0], pos[1], 0)
        return f"{m.get('id', 'Bohrung')}: {oben}" + (f" / {unten}" if unten else "") + \
            (f" (Kante ⌀{_zahl(ist)} geprüft)" if ist else f" (Kante nicht geprüft: {grund})")

    def _soll(self, m, typ):
        """Sollwert aus der Analyse (Durchmesser, Abstand paralleler Ebenen) oder aus 'soll'."""
        if m.get("soll") is not None:
            return float(m["soll"])
        try:
            if typ == "durchmesser":
                return float(self._f(m["flaeche"])["d"])
            if typ == "abstand" and "von" in m and "bis" in m:
                fa, fb = self._f(m["von"]), self._f(m["bis"])
                if fa["typ"] == fb["typ"] == "ebene":
                    k = dot(fa["normale"], fb["normale"])
                    if abs(abs(k) - 1) < 1e-6:
                        return abs(fa["lage"] - k * fb["lage"])
        except (KeyError, TypeError, CadFehler):
            pass
        return None

    def _toleranz(self, dd, m, wert):
        dim = dd.GetDimension2(0)
        tol = dim.Tolerance()
        nks = _nachkomma(wert)
        tnks = -1
        t = m.get("tol")
        if m.get("ted"):
            tol.Type = TOL["basis"]
        elif isinstance(t, dict) or (isinstance(t, str) and "/" in t and re.match(r"^\s*[+\-−]", t)):
            o, u = (t["oben"], t["unten"]) if isinstance(t, dict) else [x.strip() for x in t.split("/", 1)]
            tol.Type = TOL["bilateral"]
            tol.SetValues(_wert(u) / MM, _wert(o) / MM)
            tnks = max(_nk_text(o), _nk_text(u))
        elif isinstance(t, str) and t.strip().startswith(("±", "+-")):
            x = _wert(t.strip().lstrip("±+-"))
            tol.Type = TOL["symmetrisch"]
            tol.SetValues(-x / MM, x / MM)
            tnks = _nk_text(t)
        elif isinstance(t, str) and re.match(r"^[A-Za-z]{1,2}\d{1,2}$", t.strip()):
            feld = t.strip()
            tol.Type = TOL["passung_mit_abmassen"] if m.get("abmasse", True) else TOL["passung"]
            if feld[0].isupper():
                tol.SetFitValues(feld, "")
            else:
                tol.SetFitValues("", feld)
            tnks = 3
        elif t:
            raise CadFehler(f"Toleranzangabe '{t}' nicht erkannt")
        dd.SetPrecision3(nks, -1, tnks, -1)
        if m.get("hilfsmass"):
            dd.ShowParenthesis = True
        if m.get("text"):  # vollständiger Ersatztext, z. B. "M16" oder "M16×1,5"
            dd.ShowDimensionValue = False
            dd.SetText(1, sw_text(m["text"]))
            self.ersatztexte.append((dd, sw_text(m["text"])))
        elif m.get("vor"):
            dd.SetText(1, sw_text(m["vor"]) + (dd.GetText(1) or ""))
        if m.get("nach"):
            dd.SetText(2, (dd.GetText(2) or "") + " " + sw_text(m["nach"]))

    def _anhaengen(self, spec):
        """Wählt Maß ('an') oder Fläche/Punkt; gibt Ansicht und Ankerpunkt (m) zurück."""
        if spec.get("an"):
            if spec["an"] not in self.masse:
                raise CadFehler(f"Maß '{spec['an']}' nicht vorhanden")
            dd, a, m = self.masse[spec["an"]]
            self.drw.ActivateView(a.name)
            sd = self.drw.SelectionManager().CreateSelectData()
            if not dd.GetAnnotation().Select3(False, sd):
                raise CadFehler("Maß ließ sich nicht auswählen")
            if m.get("typ") == "durchmesser":
                oben, unten, _ = a.zylinderpunkte(self._f(m["flaeche"]), m.get("bei"))
                return a, oben
            pos = liste(dd.GetAnnotation().GetPosition())
            return a, pos[0:2]
        a = self._ansicht(spec)
        p, typen = self._anhaengepunkt(a, spec)
        self._waehle(p, typen)
        return a, p

    def _bezug(self, d):
        if d.get("an") and d["an"] in self.masse and self.masse[d["an"]][2].get("typ") == "durchmesser":
            # Achsbezug: Bezugsdreieck auf der Kontur in Verlängerung der Maßlinie (ISO 5459).
            # SolidWorks hängt Bezugssymbole per API nicht an Maße; diese Darstellung ist gleichwertig.
            _, a, m = self.masse[d["an"]]
            self.drw.ActivateView(a.name)
            oben, unten, _ = a.zylinderpunkte(self._f(m["flaeche"]), m.get("bei"))
            anker = unten if d.get("seite") == "unten" else oben
            self._waehle(anker, ["SILHOUETTE", "EDGE"])
            standard = [0, -12] if d.get("seite") == "unten" else [0, 12]
        else:
            a, anker = self._anhaengen(d)
            standard = [0, 12]
        dt = self.drw.InsertDatumTag2()
        if dt is None:
            raise CadFehler("Bezugssymbol nicht eingefügt")
        dt.SetLabel(d["buchstabe"])
        an = dt.GetAnnotation()
        pos = self._lage(a, anker, d, standard)
        an.SetPosition2(pos[0], pos[1], 0)
        if an.GetAttachedEntityCount3() == 0:
            raise CadFehler("Bezugssymbol ist nicht angehängt")
        return f"{d['buchstabe']} an {d.get('an') or d.get('flaeche') or d.get('punkt')}"

    def _rahmen(self, g):
        a, anker = self._anhaengen(g)
        gt = self.drw.InsertGtol()
        if gt is None:
            raise CadFehler("Toleranzrahmen nicht eingefügt")
        reihen = g["zellen"] if isinstance(g["zellen"][0], list) else [g["zellen"]]
        for i, z in enumerate(reihen, start=1):
            art = str(z[0]).lower().replace("ä", "ae")
            if art not in GTOL_SYM:
                raise CadFehler(f"Toleranzart '{z[0]}' unbekannt")
            dia, mc, wert = _toleranzzelle(z[1] if len(z) > 1 else "")
            bez = [_bezugszelle(x) for x in (list(z[2:]) + ["", "", ""])[:3]]
            gt.SetFrameSymbols2(i, GTOL_SYM[art], dia, mc, False, "", bez[0][1], bez[1][1], bez[2][1])
            gt.SetFrameValues2(i, wert, "", bez[0][0], bez[1][0], bez[2][0])
        if g.get("darueber"):
            gt.SetText(3, sw_text(g["darueber"]))
        pos = self._lage(a, anker, g, [12, 14])
        gt.SetPosition(pos[0], pos[1], 0)
        return "|".join(str(x) for x in reihen[0])

    def _oberflaeche(self, s):
        a, anker = self._anhaengen(s)
        art = {"abtragen": 1, "beliebig": 0, "ohne": 2}[s.get("art", "abtragen")]
        pos = self._lage(a, anker, s, [10, 12])
        sf = self.drw.Extension().InsertSurfaceFinishSymbol3(art, 2, pos[0], pos[1], 0, 0, 1,
                                                            "", "", sw_text(s.get("verfahren", "")), "", "", "", "")
        if sf is None:
            raise CadFehler("Oberflächensymbol nicht eingefügt")
        sf.SetText(8, sw_text(s["text"]))  # Position a (ISO 1302 / 21920-1)
        return s["text"]

    def _hinweis(self, n):
        self.drw.ActivateSheet(self.drw.GetCurrentSheet().GetName())
        zeilen = n["text"] if isinstance(n.get("text"), list) else [n["text"]]
        note = self.drw.InsertNote(sw_text("\n".join(zeilen)))
        if note is None:
            raise CadFehler("Notiz nicht eingefügt")
        x, y = n.get("pos", [20, 60])
        note.GetAnnotation().SetPosition2(x / MM, y / MM, 0)
        return zeilen[0]

    def _mittellinien(self, modell, prot):
        for vid, a in self.ansichten.items():
            for achse in modell["merkmale"]["achsen"]:
                if abs(dot(achse["richtung"], a.normale())) > 0.1:
                    continue  # Achse zeigt in Blickrichtung: Mittelkreuz statt Mittellinie
                n = 0
                self.drw.ActivateView(a.name)
                self.drw.ClearSelection2(True)
                for fid in achse["flaechen"]:
                    f = self.fl[fid]
                    t = sum(f["bereich"]) / 2
                    p = [f["achse"]["punkt"][k] + t * f["achse"]["richtung"][k] for k in range(3)]
                    if self.drw.Extension().SelectByID2("", "FACE", *a.p(p), 0, True, 0, NUL(), 0):
                        n += 1
                if n and self.drw.InsertCenterLine2() is not None:
                    prot.ok("Mittellinie", f"{vid}: Achse über {n} Flächen")
                self.drw.ClearSelection2(True)

    def _eigenschaften(self, part, drw, eig, modell, prot):
        if not eig:
            return
        werte = dict(eig)
        if werte.get("Masse") == "auto" and modell.get("masse_kg"):
            werte["Masse"] = f"{modell['masse_kg']:.3f} kg".replace(".", ",")
        # Zeichnung: alle Felder ($PRP); Teil nur, was Schriftfelder per $PRPSHEET aus dem Modell lesen.
        # Das Teil wird dabei nicht gespeichert.
        for doc, nur in ((drw, None), (part, TEIL_EIGENSCHAFTEN)):
            cpm = doc.Extension().CustomPropertyManager("")
            for k, v in werte.items():
                if nur is not None and k not in nur:
                    continue
                for name in EIGENSCHAFTEN.get(k, [k]):
                    cpm.Add3(name, 30, str(v), 2)
        prot.ok("Eigenschaften", ", ".join(werte))


class _Ansicht:
    def __init__(self, v):
        self.v = v
        self.name = v.GetName2()
        self.aktualisieren()

    def aktualisieren(self):
        xf = liste(self.v.ModelToViewTransform().ArrayData())
        self.R, self.t, self.s = xf[0:9], xf[9:12], xf[12]

    def p(self, pm):
        """Modellpunkt (mm) -> Blattpunkt (m)."""
        q = [x / MM for x in pm]
        return [sum(q[i] * self.R[i * 3 + j] for i in range(3)) * self.s + self.t[j] for j in range(2)]

    def richtung(self, d):
        v = [sum(d[i] * self.R[i * 3 + j] for i in range(3)) for j in range(2)]
        n = math.hypot(*v) or 1.0
        return [v[0] / n, v[1] / n]

    def normale(self):
        return [self.R[2], self.R[5], self.R[8]]

    def oben(self):
        return [self.R[1], self.R[4], self.R[7]]

    def rechts(self):
        return [self.R[0], self.R[3], self.R[6]]

    def outline(self):
        return liste(self.v.GetOutline())

    def zylinderpunkte(self, f, bei=None):
        a, o = f["achse"]["richtung"], f["achse"]["punkt"]
        r = f.get("d", 2 * f.get("r_basis", 0)) / 2
        t = bei if bei is not None else sum(f["bereich"]) / 2
        z = self.normale()
        if abs(dot(a, z)) > 0.9:  # Blick entlang der Achse
            rr = self.rechts()
            c = [o[k] + t * a[k] for k in range(3)]
            return self.p([c[k] + r * rr[k] for k in range(3)]), self.p(c), False
        u = norm([z[1] * a[2] - z[2] * a[1], z[2] * a[0] - z[0] * a[2], z[0] * a[1] - z[1] * a[0]])
        if dot(u, self.oben()) < -1e-9 or (abs(dot(u, self.oben())) < 1e-9 and dot(u, self.rechts()) < 0):
            u = [-x for x in u]
        c = [o[k] + t * a[k] for k in range(3)]
        return (self.p([c[k] + r * u[k] for k in range(3)]), self.p([c[k] - r * u[k] for k in range(3)]), True)

    def ebenenpunkt(self, f, anteil=0.8):
        """Punkt auf der Projektion einer Ebene; bei Kantenansicht auf der Linie (oberer Bereich)."""
        bx = f["box"]
        ecken = [[x, y, z] for x in (bx[0], bx[3]) for y in (bx[1], bx[4]) for z in (bx[2], bx[5])]
        if abs(dot(f["normale"], self.normale())) > 0.9:
            return self.p(_mitte(bx)), False
        pts = [self.p(e) for e in ecken]
        d = self.richtung(f["normale"])
        entlang = [-d[1], d[0]]
        if entlang[1] < 0 or (abs(entlang[1]) < 1e-9 and entlang[0] < 0):
            entlang = [-entlang[0], -entlang[1]]
        ts = [p[0] * entlang[0] + p[1] * entlang[1] for p in pts]
        p0 = pts[ts.index(min(ts))]
        p1 = pts[ts.index(max(ts))]
        q = [p0[k] + (p1[k] - p0[k]) * anteil for k in range(2)]
        # auf die Linie der Ebene projizieren (Mittel der Normalkomponente)
        nm = sum(p[0] * d[0] + p[1] * d[1] for p in pts) / len(pts)
        cur = q[0] * d[0] + q[1] * d[1]
        return [q[0] + d[0] * (nm - cur), q[1] + d[1] * (nm - cur)], True


class _Detailansicht(_Ansicht):
    """Einzelheit: ModelToViewTransform passt in SolidWorks nicht immer zum Ausschnitt. Der Versatz wird
    über eine Probeauswahl ('probe' = Modellpunkt auf einer sichtbaren Kante der Einzelheit) bestimmt."""

    def __init__(self, v, adapter, mitte, probe=None):
        self.adapter, self.mitte, self.probe = adapter, mitte, probe
        self.versatz = [0.0, 0.0]
        _Ansicht.__init__(self, v)

    def aktualisieren(self):
        _Ansicht.aktualisieren(self)
        t0 = list(self.t)
        c = self.p(self.mitte)
        ol = liste(self.v.GetOutline())
        pos = liste(self.v.Position())
        kandidaten = [[0.0, 0.0], [(ol[0] + ol[2]) / 2 - c[0], (ol[1] + ol[3]) / 2 - c[1]],
                      [pos[0] - c[0], pos[1] - c[1]]]
        if self.probe:
            drw = self.adapter.drw
            drw.ActivateView(self.name)
            for off in kandidaten:
                self.t = [t0[0] + off[0], t0[1] + off[1], t0[2]]
                drw.ClearSelection2(True)
                try:
                    self.adapter._waehle(self.p(self.probe), ["EDGE", "SILHOUETTE"])
                    self.versatz = off
                    drw.ClearSelection2(True)
                    return
                except Exception:
                    continue
        self.versatz = kandidaten[1]  # Mitte der Einzelheit = Mitte des Ausschnitts
        self.t = [t0[0] + self.versatz[0], t0[1] + self.versatz[1], t0[2]]


class Protokoll:
    def __init__(self):
        self.eintraege = []

    def eintrag(self, art, ok, info):
        self.eintraege.append({"art": art, "ok": bool(ok), "info": info})

    def ok(self, art, info):
        self.eintrag(art, True, info)

    def fehler(self, art, info):
        self.eintrag(art, False, info)

    def warnung(self, art, info):
        self.eintraege.append({"art": art, "ok": True, "warnung": True, "info": info})

    def ergebnis(self, ziel):
        fehler = [e for e in self.eintraege if not e["ok"]]
        warn = [e for e in self.eintraege if e.get("warnung")]
        return {"zeichnung": ziel, "fehler": len(fehler), "warnungen": len(warn), "schritte": self.eintraege}


SEL_TYP = {"EDGE": 1, "FACE": 2, "VERTEX": 3, "SILHOUETTE": 46}
TEIL_EIGENSCHAFTEN = {"Benennung", "Werkstoff", "Oberflaeche"}
EIGENSCHAFTEN = {  # Auftragsschlüssel -> Eigenschaftsnamen, die gängige Schriftfelder verwenden
    "Benennung": ["Description", "Benennung", "Beschreibung"],
    "Zeichnungsnummer": ["PartNo", "Number", "Zeichnungsnummer", "Teilenummer"],
    "Werkstoff": ["Material", "Werkstoff"],
    "Masse": ["Weight", "Gewicht", "Masse"],
    "Gezeichnet": ["DrawnBy", "Gezeichnet", "Ersteller"],
    "Datum": ["DrawnDate", "Datum"],
    "Geprueft": ["CheckedBy", "Geprueft"],
    "Genehmigt": ["EngineeringApproval", "Genehmigt"],
    "Index": ["Revision", "Index"],
    "Eigentuemer": ["COMPANYNAME", "Firma", "Eigentuemer"],
    "Oberflaeche": ["Finish", "Oberflaeche"],
}


def NUL():
    return VARIANT(pythoncom.VT_DISPATCH, None)


ZUSTAND = os.path.join(tempfile.gettempdir(), "ccw_solidworks.json")


def _zustand_laden():
    try:
        with open(ZUSTAND, encoding="utf-8") as f:
            z = json.load(f)
        z.setdefault("dokumente", [])
        return z
    except (OSError, ValueError):
        return {"pid": None, "selbst": False, "dokumente": []}


def _zustand_speichern(z):
    try:
        with open(ZUSTAND, "w", encoding="utf-8") as f:
            json.dump(z, f)
    except OSError:
        pass


def _sw_pids():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq SLDWORKS.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, encoding="oem", errors="replace",
                             timeout=30).stdout or ""
    except Exception:
        return []
    pids = []
    for z in out.splitlines():
        t = [x.strip('"') for x in z.split('","')]
        if len(t) > 1 and t[0].lower() == "sldworks.exe" and t[1].isdigit():
            pids.append(int(t[1]))
    return pids


def _nenndurchmesser(gewinde):
    mt = re.match(r"^\s*M\s*(\d+(?:[.,]\d+)?)", str(gewinde or ""))
    return float(mt.group(1).replace(",", ".")) if mt else None


def _bohrungstext(m):
    """Bohrungsangabe nach ISO 129-1 / ISO 6410: (oben, unten), z. B. ('4× M8 ↧10', '⌀6,8 ↧13')."""
    n = m.get("anzahl", 1)
    vor = f"{n}× " if n and n > 1 else ""
    d, t, durch = m.get("d"), m.get("tiefe"), m.get("durch")
    if m.get("gewinde"):
        gt = m.get("gewindetiefe")
        oben = vor + m["gewinde"] + (f" ↧{_zahl(gt)}" if gt and not durch else "")
        unten = [f"⌀{_zahl(d)}" + (f" ↧{_zahl(t)}" if t and not durch else "")] if d else []
    else:
        if d is None:
            raise CadFehler("Bohrungsangabe braucht 'gewinde' oder 'd'")
        oben = vor + f"⌀{_zahl(d)}" + (f" ↧{_zahl(t)}" if t and not durch else "")
        unten = []
    if m.get("senkung"):
        s = m["senkung"]
        unten.append(f"⌵ ⌀{_zahl(s['d'])} × {_zahl(s.get('winkel', 90))}°")
    if m.get("flachsenkung"):
        s = m["flachsenkung"]
        unten.append(f"⌴ ⌀{_zahl(s['d'])} ↧{_zahl(s['tiefe'])}")
    return oben, "\n".join(unten)


def _skizzenpunkt(a, pm):
    """Modellpunkt (mm) -> Skizzenkoordinate einer Zeichenansicht (m, Modellmaß, Ursprung Ansichtsmitte)."""
    s = a.p(pm)
    pos = liste(a.v.Position())
    return [(s[0] - pos[0]) / a.s, (s[1] - pos[1]) / a.s]


def _nah(a, b, tol=1e-3):
    return all(abs(x - y) < tol for x, y in zip(a, b))


def _textkasten(an):
    """Geschätztes Hüllrechteck (mm, Blatt) aller Texte einer Beschriftung aus den Anzeigedaten."""
    dd = an.GetDisplayData()
    if dd is None:
        return None
    pos = liste(an.GetPosition())
    xs, ys = [], []
    for i in range(dd.GetTextCount()):
        txt = re.sub(r"<[^>]+>", "X", dd.GetTextAtIndex(i) or "")
        if not txt.strip():
            continue
        p = liste(dd.GetTextPositionAtIndex(i))
        h = dd.GetTextHeightAtIndex(i) * MM
        w = 0.68 * h * len(txt) + 0.5
        x0, y0 = p[0] * MM, p[1] * MM
        if abs(x0) < 1e-6 and abs(y0) < 1e-6 and pos:
            x0, y0 = pos[0] * MM, pos[1] * MM
        winkel = dd.GetTextAngleAtIndex(i)
        if abs(math.sin(winkel)) > 0.7:  # senkrecht laufender Text
            xs += [x0 - h, x0]
            ys += [y0, y0 + w]
        else:
            xs += [x0, x0 + w]
            ys += [y0, y0 + h]
    if not xs:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def _kennbuchstaben(v):
    """Kennbuchstaben von Schnittlinien und Einzelheitkreisen einer Ansicht als (Name, Kasten mm)."""
    out = []
    for sl in liste(v.GetSectionLines()) or []:
        try:
            ti = liste(sl.GetTextInfo())
            h = sl.GetTextFormat().CharHeight() * MM
            lab = sl.GetLabel() or "A"
            for k in range(0, len(ti) - 2, 3):
                x, y = ti[k] * MM, ti[k + 1] * MM  # linke obere Ecke
                out.append((f"Schnitt {lab}", [x, y - h, x + 0.62 * h * len(lab), y]))
        except Exception:
            pass
    for dc in liste(v.GetDetailCircles()) or []:
        try:
            p = liste(dc.GetLabelPosition())
            h = dc.GetTextFormat().CharHeight() * MM
            lab = dc.GetLabel() or "Z"
            x, y = p[0] * MM, p[1] * MM
            out.append((f"Einzelheit {lab}", [x - 0.31 * h * len(lab), y - h / 2, x + 0.31 * h * len(lab), y + h / 2]))
        except Exception:
            pass
    return out


def _ueberschneidung(a, b):
    """Fläche (mm²) der Überschneidung zweier Rechtecke [x0, y0, x1, y1]."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


FARBEN = {"schwarz": (0.17, 0.17, 0.19), "stahl": (0.78, 0.78, 0.80), "alu": (0.85, 0.86, 0.88),
          "messing": (0.80, 0.65, 0.30), "rot": (0.80, 0.10, 0.10), "blau": (0.15, 0.35, 0.75),
          "gruen": (0.15, 0.55, 0.25), "gelb": (0.95, 0.80, 0.10), "weiss": (0.95, 0.95, 0.95),
          "grau": (0.55, 0.55, 0.57), "orange": (0.95, 0.50, 0.10)}


def farbe_setzen(doc, farbe):
    """Teilfarbe setzen: Name aus FARBEN oder [r, g, b] (0…1 oder 0…255)."""
    rgb = FARBEN.get(str(farbe).lower()) if isinstance(farbe, str) else tuple(farbe)
    if rgb is None:
        raise CadFehler(f"Farbe '{farbe}' unbekannt ({', '.join(FARBEN)})")
    if max(rgb) > 1:
        rgb = tuple(c / 255 for c in rgb)
    werte = list(rgb) + [1.0, 1.0, 0.5, 0.4, 0.0, 0.0]  # Umgebung, diffus, Glanz, Glanzgrad, Transparenz, Emission
    doc.MaterialPropertyValues = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(x) for x in werte])
    return rgb


def _pfad(p, basis):
    return os.path.abspath(p if os.path.isabs(p) else os.path.join(basis, p))


def _massstab(s):
    a, b = str(s).replace("/", ":").split(":")
    return float(a.replace(",", ".")), float(b.replace(",", "."))


def _mitte(bx):
    return [(bx[0] + bx[3]) / 2, (bx[1] + bx[4]) / 2, (bx[2] + bx[5]) / 2]


def _wert(s):
    return float(str(s).replace("−", "-").replace(",", ".").replace(" ", ""))


def _nk_text(s):
    m = re.search(r"[,.](\d+)", str(s))
    return len(m.group(1)) if m else 0


def _nachkomma(v):
    for n in range(4):
        if abs(round(v, n) - v) < 1e-6:
            return n
    return 4


def _zahl(v):
    return f"{v:.{_nachkomma(v)}f}".replace(".", ",")


def _toleranzzelle(s):
    s = str(s).strip()
    dia = s.startswith(("⌀", "Ø", "{D}"))
    s = re.sub(r"^(⌀|Ø|\{D\})\s*", "", s)
    mc = ""
    for sym, code in (("Ⓜ", "<MOD-MMC>"), ("{M}", "<MOD-MMC>"), ("Ⓛ", "<MOD-LMC>"), ("{L}", "<MOD-LMC>")):
        if sym in s:
            mc = code
            s = s.replace(sym, "")
    return dia, mc, sw_text(s.strip())


def _bezugszelle(s):
    s = str(s).strip()
    mc = ""
    for sym, code in (("Ⓜ", "<MOD-MMC>"), ("{M}", "<MOD-MMC>"), ("Ⓛ", "<MOD-LMC>"), ("{L}", "<MOD-LMC>")):
        if sym in s:
            mc = code
            s = s.replace(sym, "")
    return s.strip(), mc
