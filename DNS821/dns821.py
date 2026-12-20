"""Prototyp: DNS FC-821 (HDXU/HDXN) - Prozesslog + Alarme + H-Server-Log zusammenfuehren.

Ebene 1 (H-Server):  YYMMDD.log / .al / .lot, auch gepackt als .gz  (Losnummern, TOOL ALARM, Pause, Bad-Status)
Ebene 2 (Anlage):    proc-*.csv (Process.NNNN.Log-Export) und al-*.csv (Alarmhistorie)

Start: DNS821.bat doppelklicken -> Bedienung im Browser wie makro3 (0.10, dns821_web.py) oder
    python dns821.py konsole           alte Bedienung im schwarzen Fenster (fragt nach Anlage oder Ordner und Zeitraum)
    python dns821.py ANLAGE VON [BIS]  z. B. hdxu1 01.06.2026 30.09.2026: nur H-Server (H:), ohne Rueckfrage
                                       (mehrere Anlagen mit Komma oder "alle")
    python dns821.py ORDNER            z. B. ...\\sammlung\\hdxu1 (fragt nach dem Zeitraum)
    python dns821.py ORDNER VON [BIS]  z. B. ... hdxu1 01.06.2026 30.09.2026 (ohne Rueckfrage)
    python dns821.py ANLAGE PROC.csv AL.csv HSERVER_ORDNER AUSGABE.xlsx
Der Ordner darf proc-*.csv / al-*.csv direkt oder in ZIPs enthalten, dazu die H-Server-Dateien YYMMDD.log.
Ergebnis: ORDNER\\Auswertung\\<ANLAGE>_<von>-<bis>.xlsx (vorhandene Dateien werden nie ueberschrieben).
"""
import datetime as dt
import gzip
import io
import os
import re
import statistics
import sys
from collections import Counter, defaultdict

# 0.9.4: openpyxl liegt im Ordner vendor bei (Firmenrechner ohne Internet/pip); ein installiertes hat Vorrang.
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

VERSION = "0.15.0"

# 0.10: Browser-Oberflaeche (dns821_web.py) setzt diese beiden; leer = wie bisher.
AUSGABE = None        # fester Ausgabeordner statt "Auswertung" (Einstellungen)
HS_ORDNER = {}        # ANLAGE -> H-Server-Logordner, falls nicht H:\frlx<anlage>z\usr3\log\<anlage>

# Positionen der FC-821 (Thomas, 06.10.2026): gleich bei allen HDXU/HDXN
POS = {"POS1": "CTC", "POS2": "LPD", "POS3": "ONB1", "POS4": "CHB1", "POS5": "ONB2", "POS6": "CHB2"}

MON = {m: i + 1 for i, m in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}


def _clean(s):
    return s.strip().strip('\r').strip()


def _dt(d, t):
    """'2026/10/06','14:54:04' oder 'Oct.06.26','09:38:03[:f]' -> datetime."""
    d, t = _clean(d), _clean(t)
    if not d or not t:
        return None
    t = ":".join(t.split(":")[:3])
    if "/" in d:
        y, m, dd = (int(x) for x in d.split("/"))
    else:
        mo, dd, y = d.split(".")
        y = int(y)
        m, dd, y = MON[mo[:3]], int(dd), (1900 + y if 69 <= y < 100 else 2000 + y if y < 100 else y)
    if y < 2000:
        # 0.13.0: Die Anlage schreibt 31.12.1969 16:00 (= Zeit 0, Uhr auf US-Pazifikzeit), wenn ein Wert nie
        # gesetzt wurde - z. B. Wet Process End, wenn der Lauf nicht regulaer endet (Automatik verlassen).
        # Frueher wurde 'Dec.31.69' als 2069 gelesen.
        return None
    h, mi, se = (int(x) for x in t.split(":"))
    return dt.datetime(y, m, dd, h, mi, se)


def _ist_1969(d):
    """Datumstext der Anlage fuer 'nie gesetzt' (1969/12/31 bzw. Dec.31.69)."""
    d = _clean(d or "")
    return d.startswith("1969/") or d.endswith(".69")


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _dur(s):
    s = _clean(s)
    if not s:
        return None
    try:
        h, m, sec = (int(x) for x in s.split(":"))
    except ValueError:          # '##:##:##' = Zeit nicht erfasst (Schritt uebersprungen/abgebrochen)
        return None
    return dt.timedelta(hours=h, minutes=m, seconds=sec)


# ---------------------------------------------------------------- Prozesslog
class Run:
    def __init__(self):
        self.nr = None
        self.lots = []
        self.waf = []
        self.recipe = ""
        self.load = self.unload = self.wet_start = self.wet_end = None
        self.steps = []          # FlowStep
        self.alarms = []         # zugeordnete Alarme
        self.hs = None           # H-Server-Info
        self.held = []           # [(Event, Art, Wartezeit min)] - durch Abbruch eines anderen Laufs angehalten
        self.events = []
        self.ende_1969 = False   # 0.13.0: Wet Process End = 31.12.1969 (nie geschrieben)
        self.ablauf = []         # 0.13.0: Ereignisse aus event.NN.Log der Anlage (HDXU5)
        self.ev_hinweise = []    # 0.13.0: Automatik verlassen, Prozessauswahl neu gestartet, Rezept gewechselt ...
        self.chemie = []         # 0.13.0: [(Chemie, Status, Text)]

    @property
    def interrupts(self):
        return [(fs, us) for fs in self.steps for us in fs.units if us.get("interrupt")]

    def flags(self):
        c = Counter()
        for fs in self.steps:
            for us in fs.units:
                for k in ("interrupt", "temp_alarm", "chem_alarm", "res_alarm"):
                    if us.get(k):
                        c[k] += 1
        return c


class FlowStep:
    def __init__(self, no, unit=""):
        self.no = no
        self.unit = unit
        self.recipe = ""
        self.set_time = self.proc_time = None
        self.start = self.end = None
        self.estimated = False
        self.units = []          # Unit-Schritte (dict)
        self.attempt = 1         # Versuch-Nr: gleicher Flow-Schritt nach Unterbrechung nochmal = Weiterfahrversuch
        self.recipe_log = None   # 0.13.0: Name im Prozesslog, wenn das Ereignislog einen anderen zeigt

    @property
    def aborted(self):
        return any(u.get("interrupt") for u in self.units)

    def ran(self):
        """tatsaechlich gelaufene Zeit (bei Abbruch: Summe der Unit-Schritte bis zum Abbruch)."""
        return self.proc_time or sum((u.get("time") or dt.timedelta() for u in self.units), dt.timedelta())

    def label(self):
        return "%02d %s %s" % (self.no, self.unit, self.recipe)


def read_proc(path):
    """Alle drei Formate: XU1/XU3 (Top/Bottom), XN (+Flow Step Start/End), XU5 (alt, '>')."""
    runs = []
    run = fs = us = None
    kopf = False            # Lauf hat eine Kopfzeile ("Top -----" oder ">")
    with open(path, encoding="latin-1") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            p = [x.strip() for x in line.split(",")]
            key = p[0]
            if key == "LotID 1" and not kopf:
                # 19.12.2026: Rohdatei der Anlage (HDXU1 rohdaten\Process.7427.Log) = ein Lauf ohne Kopfzeile
                run = Run()
                m = re.search(r"Process\.(\d+)\.Log$", path, re.I)
                run.nr = int(m.group(1)) if m else None
                runs.append(run)
                fs = us = None
            if key.startswith("Top -----") or key == ">":
                run = Run()
                m = re.search(r"Process\.(\d+)\.Log", key)
                run.nr = int(m.group(1)) if m else None
                runs.append(run)
                fs = us = None
                kopf = True
                continue
            if run is None or key.startswith("Bottom"):
                continue
            if key in ("LotID 1", "LotID 2"):
                if p[1]:
                    run.lots.append(p[1])
            elif key == "LotID":                       # XU5
                run.lots += [x for x in p[1:] if x]
            elif key in ("Wafer Quantity 1", "Wafer Quantity 2", "Wafer Quantity"):
                run.waf += [int(x) for x in p[1:] if x.isdigit()]
            elif key == "Lot Loading":
                run.load = _dt(p[1], p[2]) if len(p) > 2 else None
            elif key in ("Lot Unloading", "Lot Unloaing"):
                run.unload = _dt(p[1], p[2]) if len(p) > 2 else None
            elif key == "Wet Process Start":
                run.wet_start = _dt(p[1], p[2]) if len(p) > 2 else None
            elif key == "Wet Process End":
                run.wet_end = _dt(p[1], p[2]) if len(p) > 2 else None
                if len(p) > 2 and _ist_1969(p[1]):
                    run.ende_1969 = True      # 0.13.0: Lauf nicht regulaer beendet
            elif key == "Flow Recipe" and fs is None:
                run.recipe = p[1]
            elif key == "[Flow Recipe Step":
                fs = FlowStep(int(p[1].rstrip("]")))
                run.steps.append(fs)
                us = None
            elif key.startswith("Flow Recipe Step "):      # XU5: 'Flow Recipe Step  2,ONB1'
                fs = FlowStep(int(key.split()[-1]), p[1])
                run.steps.append(fs)
                us = None
            elif key == "LPD DRY STEP":
                fs = FlowStep((run.steps[-1].no + 1) if run.steps else 99, "LPD")
                fs.recipe = "LPD DRY"
                run.steps.append(fs)
                us = {"step": "DRY"}
                fs.units.append(us)
            elif fs is None:
                continue
            elif key == "Unit Name":
                fs.unit = p[1]
            elif key == "Unit Recipe":
                fs.recipe = p[1]
            elif key == "Flow Step Set Time":
                fs.set_time = _dur(p[1])
            elif key == "Flow Step Process Time":
                fs.proc_time = _dur(p[1])
            elif key == "Flow Step Start Time":
                fs.start = _dt(p[1], p[2]) if len(p) > 2 else None
            elif key == "Flow Step End Time":
                fs.end = _dt(p[1], p[2]) if len(p) > 2 else None
            elif re.match(r"<(Pre-|Post-)?Step \d+>|STEP\d+$", key):
                us = {"step": key.strip("<>")}
                fs.units.append(us)
            elif us is not None:
                if key in ("Process Time", "Dry Time"):
                    us["time"] = _dur(p[1])
                elif key in ("Process Content", "Process Contents"):
                    us["content"] = ",".join(x for x in p[1:] if x)
                elif key == "Process Temperature":
                    us["temp"] = p[1:6]
                elif key == "Concentration 1":
                    us["conc"] = p[1:6]
                    us.setdefault("x", {})[key] = p[1:6]
                elif key == "Process Interruption":
                    us["interrupt"] = p[1] not in ("", "0")
                elif key == "Temperature Alarm":
                    us["temp_alarm"] = p[1] not in ("", "0")
                elif key == "Chemical Alarm":
                    us["chem_alarm"] = p[1] not in ("", "0")
                elif key == "Resistivity Alarm":
                    us["res_alarm"] = p[1] not in ("", "0")
                elif key == "Life Time":
                    us["life"] = p[1]
                    us.setdefault("x", {})[key] = p[1:2]
                else:                    # alle weiteren Messwerte wie in der Access-DB (UnitSteps)
                    us.setdefault("x", {})[key] = p[1:6]
    for r in runs:
        seen = Counter()
        for fs in r.steps:
            seen[fs.no] += 1
            fs.attempt = seen[fs.no]
        _estimate_steps(r)
    return runs


def _estimate_steps(r):
    """XU-Format hat keine Schrittzeiten: ab Wet Process Start aufsummieren (wie die Access-DB,
    die aber ab Lot Loading rechnete). Gegen HDXN1 geprueft: Median 2 min, 90 % unter 13 min daneben,
    weil Wartezeiten zwischen den Becken fehlen. Bei einer Unterbrechung wird bis zum Abbruch vorwaerts
    und ab dem Weiterfahren rueckwaerts ab Wet Process End gerechnet; dazwischen liegt der Stillstand.
    Markierung 'geschaetzt'."""
    if all(fs.start for fs in r.steps if fs.proc_time) or not r.wet_start:
        return
    cut = next((i for i, fs in enumerate(r.steps) if fs.aborted), None)
    head = r.steps if cut is None or not r.wet_end else r.steps[:cut + 1]
    t = r.wet_start
    for fs in head:
        fs.start, fs.end, fs.estimated = t, t + fs.ran(), True
        t = fs.end
    if len(head) < len(r.steps):
        t = r.wet_end
        for fs in reversed(r.steps[len(head):]):
            fs.end, fs.start, fs.estimated = t, t - fs.ran(), True
            t = fs.start


# ---------------------------------------------------------------- Alarme Anlage
# ---------------------------------------------------------------- Alarmzuordnung
# Quelle: Alarmzuordnung-fuer-DNS-Abbruchforms.xls (Blatt "Alarm zuordnung zum Fabview cod" -> dns821_alarme.csv,
# Kategorien wie im Abbruchformular, Blatt "Listen"). Gilt fuer FC821-2 (4-stellige Codes wie B30P).
_ALARMTAB = None


def alarm_info(code):
    """(Text, FabView-Code) zum Anlagen-Alarmcode, sonst (None, None)."""
    global _ALARMTAB
    if _ALARMTAB is None:
        _ALARMTAB = {}
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dns821_alarme.csv")
        if os.path.exists(path):
            import csv
            with open(path, encoding="utf-8") as f:
                for row in csv.DictReader(f, delimiter=";"):
                    _ALARMTAB[row["Code"]] = (row["Text"], int(row["FabView"]) if row["FabView"] else None)
    return _ALARMTAB.get((code or "").strip(), (None, None))


KATEGORIEN = [   # Abbruchformular (Listen): Praefix des Alarmtexts -> Kategorie
    ("Be-/Entladung", ("ST1", "ST2", "ST3", "ST4", "ST5", "ST6", "Lot ")),
    ("ONB1-2 / LPD", ("POS2", "POS3", "POS5", "LPD", "ONB1", "ONB2")),
    ("Chemie CHB1-2", ("POS4", "POS6", "CH1", "CH2", "CHB1", "CHB2", "Concentration", "ConcMonitor")),
    ("Spiking", ("SPK",)),
    ("Handling", ("CTC", "WTR", "CCL", "LFS", "CSS", "CTR", "Robot", "Chuck", "Wafer", "Front")),
    ("Versorgung Chemie/FAC", ("CSB", "H-DIW", "N2 ", "Air ", "O3", "Piping", "Exhaust", "FFU", "MAIN", "UPS", "Power")),
]


def kategorie(text):
    t = (text or "").strip()
    if "facilities preparation" in t:
        return "Versorgung Chemie/FAC"
    for name, pre in KATEGORIEN:
        if t.startswith(pre):
            return name
    return "Anderes"


class Alarm:
    def __init__(self, on, text, code, level="", lots=(), recipe="", unit=""):
        self.on, self.off = on, None
        self.text, self.code, self.level = text, code, level
        self.lots, self.recipe = [x for x in lots if x], recipe
        self.unit = unit or POS.get(text[:4], "")
        self.run = self.step = None
        self.how = ""
        self.hs_time = None


def read_alarms(path):
    rows = []
    with open(path, encoding="latin-1") as f:
        for raw in f:
            p = [x.strip() for x in raw.rstrip("\r\n").split(",")]
            if len(p) < 4 or not p[0]:
                continue
            if _dt(p[0], p[1]) is None:   # 0.13.7: HDXU2 hat Zeilen mit 1988/01/01 (Uhr nach Neustart nicht gestellt)
                continue
            if p[3] in ("ON", "OFF"):     # 19.12.2026: Rohdatei ALARM_1.Log (HDXU1) hat keinen Alarmtext
                p.insert(2, alarm_info(p[2])[0] or "")
            rows.append(p)
    alarms = []
    if rows and rows[0][4] in ("ON", "OFF"):          # XU1/XU3/XN: ON/OFF-Paare
        open_ = {}
        for p in sorted(rows, key=lambda p: (_dt(p[0], p[1]), p[4] == "ON")):
            t = _dt(p[0], p[1])
            if p[4] == "ON":
                a = Alarm(t, p[2], p[3], p[5], (p[6], p[7]), p[8] if len(p) > 8 else "")
                alarms.append(a)
                open_[p[3]] = a
            elif p[3] in open_:
                open_.pop(p[3]).off = t
    else:                                             # XU5: nur Auftreten, Einheit, Level
        for p in rows:
            alarms.append(Alarm(_dt(p[0], p[1]), p[2], p[3].upper(), p[9], unit=p[8]))
    alarms.sort(key=lambda a: a.on)
    return alarms


# ---------------------------------------------------------------- H-Server
def hserver_ordner(eq):
    """Log-Pfad wie HoodMacr/LRLog: H:\\frlx<anlage>z\\usr3\\log\\<anlage>. Andere Wurzel ueber DNS821_H."""
    if eq.upper() in HS_ORDNER:
        return HS_ORDNER[eq.upper()]
    root = os.environ.get("DNS821_H", "H:\\")
    return os.path.join(root, "frlx%sz" % eq.lower(), "usr3", "log", eq.lower())


def _hs_liste(folder, ext):
    """0.10.1: {YYMMDD: Dateiname} fuer YYMMDD.<ext> und YYMMDD.<ext>.gz (gz wie auf H: fuer aeltere Tage).
    Gibt es beides, gilt die unkomprimierte Datei."""
    out = {}
    for fn in os.listdir(folder):
        m = re.match(r"(\d{6})\.%s(\.gz)?$" % ext, fn, re.I)
        if m and (m[1] not in out or not m[2]):
            out[m[1]] = fn
    return out


def _hs_open(path):
    """0.10.1: Textdatei oeffnen, .gz wird beim Lesen entpackt (nichts wird auf die Platte geschrieben).
    0.10.2: Ist die .gz beschaedigt oder abgeschnitten (z. B. halb kopiert), bricht die Auswertung nicht ab:
    gelesen wird bis zur letzten vollstaendigen Zeile, sonst bleibt der Tag leer, mit WARNUNG im Protokoll."""
    if not path.lower().endswith(".gz"):
        return open(path, encoding="latin-1")
    zeilen = []
    try:
        with gzip.open(path, "rt", encoding="latin-1") as f:
            for line in f:
                zeilen.append(line)
    except (OSError, EOFError, ValueError) as e:     # BadGzipFile, abgeschnitten, zlib-Fehler
        if zeilen and not zeilen[-1].endswith("\n"):
            zeilen.pop()                             # letzte Zeile nur halb -> weglassen
        print("  WARNUNG: %s ist beschaedigt (%s), %s" % (
            os.path.basename(path), e,
            "gelesen bis Zeile %d, Rest des Tages fehlt" % len(zeilen) if zeilen else "Tag wird uebersprungen"))
    return io.StringIO("".join(zeilen))


def _al_code(alid):
    """H-Server ALID -> Alarmcode der Anlage. HDXU1-3/HDXN: 4 ASCII-Bytes (1177695287 = "F247").
    0.13.5: HDXU5 schickt den Code als Zahl (1823 = 0x071F = "ONB1 processing interrupt error" in der
    Alarmliste der Anlage) -> 4-stellig hex, damit H-Server- und Anlagenalarme zusammenpassen."""
    if alid > 0xFFFFFF:
        return alid.to_bytes(4, "big").decode("latin-1")
    return "%04X" % alid if alid <= 0xFFFF else str(alid)


def _al_nachtrag(folder, days, bekannt):
    """0.10.1: Alarme aus YYMMDD.al (auch .al.gz), die in der .log fehlen.
    bekannt: [(Zeit, Code, gesetzt)] der TOOL-ALARM-Zeilen aus der .log. Zeile der .al: 'HH:MM:SS: ANLAGE,alid,alcd,Text'.
    Ein Alarm gilt als doppelt, wenn die .log denselben Code und Zustand (gesetzt/aus) auf 5 s genau hat (eins zu eins).
    Ergebnis: [(Zeit, Code, gesetzt, Text)]."""
    frei = {}
    for t, code, gesetzt in bekannt:
        frei.setdefault((code, gesetzt), []).append(t)
    neu = []
    for day, path in _hs_dateien(folder, "al", days):
        last = day
        with _hs_open(path) as f:
            for line in f:
                m = re.match(r"(\d\d):(\d\d):(\d\d): [^,]*,(\d+),(\d+),(.*)", line)
                if not m:
                    continue
                t = day + dt.timedelta(hours=int(m[1]), minutes=int(m[2]), seconds=int(m[3]))
                if t < last - dt.timedelta(hours=1):     # Tageswechsel innerhalb der Datei
                    t += dt.timedelta(days=1)
                last = t
                code, gesetzt = _al_code(int(m[4])), m[5].startswith("8")
                lst = frei.get((code, gesetzt), [])
                for i, tl in enumerate(lst):
                    if abs((tl - t).total_seconds()) <= 5:
                        del lst[i]
                        break
                else:
                    neu.append((t, code, gesetzt, m[6].strip()))
    return neu


def read_hserver(folder, eq, days=None):
    """TOOL ALARM (.log) plus Alarme der .al, Losnummern, Entladen, Pause, Logout-Daten aus YYMMDD.log (nur `days`, wenn angegeben)."""
    ev = []          # (zeit, art, daten)
    bekannt = []     # 0.10.1: Alarme aus der .log, zum Abgleich mit der .al
    for tag, fn in sorted(_hs_liste(folder, "log").items()):
        day = dt.datetime.strptime(tag, "%y%m%d")
        if days is not None and day.date() not in days:
            continue
        last = day
        with _hs_open(os.path.join(folder, fn)) as f:
            for line in f:
                mt = re.match(r"(\d\d):(\d\d):(\d\d): (.*)", line)
                if mt:
                    last = day + dt.timedelta(hours=int(mt[1]), minutes=int(mt[2]), seconds=int(mt[3]))
                    txt = mt[4]
                else:
                    txt = line.strip()
                m2 = re.match(r"TOOL ALARM: alid=(\d+), alcd=(\d+), altx='(.*)'", txt)
                if m2:
                    alid = int(m2[1])
                    code = alid.to_bytes(4, "big").decode("latin-1") if alid > 0xFFFFFF else str(alid)
                    ev.append((last, "alarm", {"code": code, "set": m2[2].startswith("8"), "text": m2[3]}))
                    bekannt.append((last, code, m2[2].startswith("8")))
                    continue
                m2 = re.search(r"-S(\d): Received lot number (\d+)", txt) or \
                    re.match(r"GARVXU\d: GARVXU\d (\d+)()", txt)
                if m2:
                    lot = m2[2] or m2[1]
                    ev.append((last, "lot", {"lot": lot}))
                    continue
                m2 = re.search(r"Lot (\d+) unloaded into pod", txt)
                if m2:
                    ev.append((last, "unload", {"lot": m2[1]}))
                    continue
                m2 = re.match(r"(\d+): Lot successfully put on hold", txt)
                if m2:
                    ev.append((last, "hold", {"lot": m2[1]}))
                    continue
                m2 = re.search(r"process state changed to (\d\d) - (\S+)", txt)
                if m2:
                    ev.append((last, "state", {"state": m2[2]}))
                    continue
                m2 = re.match(r"([\d-]+): S-MA2=.*S-RECIPE=(\S+)", txt)
                if m2:
                    ev.append((last, "logout", {"lots": m2[1].split("-"), "recipe": m2[2]}))
    # 0.9.2: neuer Run aus der .lot (HDXU3: Lose ohne Barcode-Zeile GARVXU3 im .log)
    for tag, fn in sorted(_hs_liste(folder, "lot").items()):
        day = dt.datetime.strptime(tag, "%y%m%d")
        if days is not None and day.date() not in days:
            continue
        with _hs_open(os.path.join(folder, fn)) as f:
            for line in f:
                m2 = re.match(r"(\d\d):(\d\d):(\d\d) .*Lots fuer neuen Run:\s+(.*)", line)
                if m2:
                    t = day + dt.timedelta(hours=int(m2[1]), minutes=int(m2[2]), seconds=int(m2[3]))
                    for lot in re.findall(r"lot\.\d=(\d+)", m2[4]):
                        ev.append((t, "lotrun", {"lot": lot}))
    for t, code, gesetzt, text in _al_nachtrag(folder, days, bekannt):     # 0.10.1: .al dazu
        ev.append((t, "alarm", {"code": code, "set": gesetzt, "text": text}))
    ev.sort(key=lambda e: e[0])
    return ev


# ---------------------------------------------------------------- Abgleich
def clock_offset(alarms, ev):
    """Uhrzeit-Versatz H-Server minus Anlage aus gleichen Alarmcodes (ON <-> alcd=80)."""
    hs = [(t, d["code"]) for t, k, d in ev if k == "alarm" and d["set"]]
    diffs = []
    for t, code in hs:
        cand = [a for a in alarms if a.code == code and abs((t - a.on).total_seconds()) < 900]
        if cand:
            a = min(cand, key=lambda a: abs((t - a.on).total_seconds()))
            diffs.append((t - a.on).total_seconds())
            a.hs_time = t
    return (round(statistics.median(diffs)) if diffs else 0), diffs


def assign(runs, alarms):
    by_lot = defaultdict(list)
    for r in runs:
        for lot in r.lots:
            by_lot[lot].append(r)
    for a in alarms:
        # 1) Los steht im Alarm (Anlage schreibt Los/Rezept beim ON) -> sicher
        cands = [r for lot in a.lots for r in by_lot.get(lot, []) if r.load and r.load <= a.on + dt.timedelta(minutes=5)]
        if cands:
            r = max(cands, key=lambda r: r.load)
            a.run, a.how = r, "Los im Alarm"
        else:
            # 2) Zeitfenster Wet Process (nass) - nur wenn genau ein Lauf aktiv
            act = [r for r in runs if r.wet_start and r.wet_start <= a.on <= (r.wet_end or r.unload or a.on)]
            if len(act) == 1:
                a.run, a.how = act[0], "Zeit (1 Lauf aktiv)"
            elif act:
                # mehrere Laeufe parallel: Lauf mit Unterbrechung bevorzugen
                intr = [r for r in act if r.interrupts]
                if len(intr) == 1:
                    a.run, a.how = intr[0], "Zeit + Unterbrechung"
                else:
                    a.how = "%d Laeufe parallel" % len(act)
        if a.run:
            a.run.alarms.append(a)
            # Schritt mit Unterbrechungs-Flag ist sicherer als die (bei HDXU geschaetzte) Schrittzeit
            st = [fs for fs, us in a.run.interrupts]
            if st:
                a.step = st[0]
            else:
                for fs in a.run.steps:
                    if fs.start and fs.start <= a.on <= fs.end + dt.timedelta(seconds=30):
                        a.step = fs


def link_hserver(runs, ev, off):
    lotev = defaultdict(list)
    for t, k, d in ev:
        if k == "lot":
            lotev[d["lot"]].append(("lot", t))
        elif k == "unload":
            lotev[d["lot"]].append(("unload", t))
        elif k == "lotrun":
            lotev[d["lot"]].append(("lotrun", t))
    pauses, cur = [], None
    for t, k, d in ev:
        if k == "state":
            if d["state"].startswith("PAUSE/PAUSED") and cur is None:
                cur = t
            elif d["state"].startswith("EXECUTING") and cur is not None:
                pauses.append((cur, t))
                cur = None
    for r in runs:
        if not r.load:
            continue
        lo = r.load + dt.timedelta(seconds=off)
        hi = (r.unload or r.wet_end or r.load) + dt.timedelta(seconds=off)
        info = {}
        for lot in r.lots:
            for k, t in lotev.get(lot, []):
                if k == "lot" and lo - dt.timedelta(minutes=60) <= t <= lo + dt.timedelta(minutes=10):
                    info.setdefault("hs_lot", t)
                if k == "unload" and hi - dt.timedelta(minutes=10) <= t <= hi + dt.timedelta(minutes=30):
                    info["hs_unload"] = t
        if "hs_lot" not in info:        # 0.9.2: kein Barcode -> Zeit aus .lot "Lots fuer neuen Run"
            for lot in r.lots:
                for k, t in lotev.get(lot, []):
                    if k == "lotrun" and lo - dt.timedelta(minutes=60) <= t <= lo + dt.timedelta(minutes=10):
                        info.setdefault("hs_lot", t)
                        info["ohne_barcode"] = True
        p = [(a, b) for a, b in pauses if a <= hi and b >= lo]
        if p:
            info["pause_min"] = sum((min(b, hi) - max(a, lo)).total_seconds() for a, b in p) / 60
        r.hs = info


# ---------------------------------------------------------------- Stoerereignisse
FOLGE = ("processing interrupt",)       # Folgemeldung: Anlage hat den Prozess angehalten


class Event:
    def __init__(self, nr, alarms):
        self.nr = nr
        self.alarms = alarms
        self.start = alarms[0].on
        offs = [a.off for a in alarms if a.off]
        self.off = max(offs) if offs else None
        self.causes = [a for a in alarms if not any(k in a.text for k in FOLGE)]
        self.follow = [a for a in alarms if any(k in a.text for k in FOLGE)]
        self.runs = []
        for a in alarms:
            if a.run and a.run not in self.runs:
                self.runs.append(a.run)
        self.pause = None        # (Beginn, Weiterfahrt) H-Server, Anlagenzeit
        self.holds = []
        self.others = []         # mitbetroffene Laeufe (gleichzeitig in der Anlage)


def build_events(runs, alarms, ev, off, gap=120):
    """Alarme, die innerhalb von `gap` s nacheinander kommen, sind ein Stoerereignis
    (z. B. CSB5 flow rate error + POS5 processing interrupt)."""
    groups = []
    for a in alarms:
        if groups and (a.on - groups[-1][-1].on).total_seconds() <= gap:
            groups[-1].append(a)
        else:
            groups.append([a])
    sh = dt.timedelta(seconds=off)
    pauses, cur = [], None
    for t, k, d in ev:
        if k == "state":
            if d["state"].startswith("PAUSE/PAUSED") and cur is None:
                cur = t
            elif d["state"].startswith("EXECUTING") and cur is not None:
                pauses.append((cur - sh, t - sh))
                cur = None
    holds = [(t - sh, d["lot"]) for t, k, d in ev if k == "hold"]
    events = []
    for g in groups:
        e = Event(len(events) + 1, g)
        for a in g:
            a.event = e
        p = [pp for pp in pauses if pp[0] - dt.timedelta(minutes=3) <= e.start <= pp[1]]
        e.pause = p[0] if p else None
        e.holds = sorted({lot for t, lot in holds if abs((t - e.start).total_seconds()) <= 180})
        events.append(e)
    for r in runs:
        r.events = sorted({a.event.nr for a in r.alarms if getattr(a, "event", None)})
        # geschaetzte Zeiten abgebrochener Versuche an den Alarm haengen (Abbruch = Beginn der Stoerung)
        ab = [fs for fs in r.steps if fs.aborted and fs.estimated]
        st = sorted((e for e in events if r in e.runs and e.follow), key=lambda e: e.start)
        for fs, e in zip(ab, st):
            fs.end = e.start
            fs.start = e.start - fs.ran()
    for e in events:
        if e.follow and (e.runs or e.pause):
            _mitbetroffen(e, runs)
    return events


def _soll_min(r):
    return sum((fs.set_time or fs.ran() for fs in r.steps), dt.timedelta()).total_seconds() / 60


def _mitbetroffen(e, runs, min_wait=10):
    """Thomas 07.10.: Die Anlage plant die Laeufe so, dass sie nacheinander in den Trockner kommen.
    Bricht ein Lauf ab, haelt die Anlage auch die anderen geladenen Laeufe an (HDXU: bis zu 3 Runs / 6 Lose),
    bis jemand weiterfaehrt. Mitbetroffen = zum Stoerungsbeginn geladen und noch nicht entladen.
    Art: 'im Prozess angehalten' (nass begonnen) oder 'Start zurueckgehalten' (noch nicht nass)."""
    main = e.runs[0] if e.runs else None
    nxt = [fs.start for fs in (main.steps if main else []) if fs.start and fs.start > e.start and fs.attempt > 1]
    e.resume = e.pause[1] if e.pause else (min(nxt) if nxt else None)
    for r in runs:
        if r is main or r in e.runs or not r.load or r.held:
            continue
        end = r.unload or r.wet_end
        if not (r.load <= e.start and end and end > e.start):
            continue
        if r.wet_start and r.wet_start < e.start:
            if r.interrupts:      # 0.13.0: eigener Abbruch erklaert die Wartezeit (HDXU5 28.11.)
                continue
            art = "im Prozess angehalten"
            wait = ((r.wet_end - r.wet_start).total_seconds() / 60 - _soll_min(r)) if r.wet_end else None
        else:
            art = "Start zurueckgehalten"
            wait = (r.wet_start - e.start).total_seconds() / 60 if r.wet_start else None
        if wait is None or wait < min_wait:
            continue
        r.held.append((e, art, wait))
        e.others.append(r)
        if art == "im Prozess angehalten" and r.steps and r.steps[0].estimated and r.wet_end:
            # Schritte bis zur Stoerung vorwaerts, danach rueckwaerts ab Wet Process End -> Wartezeit liegt am Halt
            t = r.wet_end
            for fs in reversed(r.steps):
                if fs.start and fs.start < e.start:
                    break
                fs.end, fs.start = t, t - fs.ran()
                t = fs.start


def held_text(r):
    out = []
    for e, art, wait in r.held:
        m = e.runs[0] if e.runs else None
        stop = ""
        if art == "im Prozess angehalten":
            done = [fs for fs in r.steps if fs.end and fs.end <= e.start + dt.timedelta(minutes=1)]
            if done:
                stop = " nach %s" % done[-1].label()
        rest = "danach normal fertig" if not r.interrupts else "danach selbst unterbrochen"
        out.append("Stoerung %d%s: %s%s, Wartezeit ca. %d min, %s" % (
            e.nr, (" (Lauf %s, %s)" % (m.nr, " / ".join(m.lots)) if m.nr is not None else " (%s)" % " / ".join(m.lots))
            if m else "", art, stop, wait, rest))
    return "; ".join(out)


def retries(r):
    """Weiterfahrversuche je Lauf: Flow-Schritte, die nach einer Unterbrechung nochmal kommen."""
    out = []
    by_no = defaultdict(list)
    for fs in r.steps:
        by_no[fs.no].append(fs)
    for no, lst in by_no.items():
        if len(lst) < 2 and not lst[0].aborted:
            continue
        parts = []
        for fs in lst:
            if fs.aborted:
                us = next(u for u in fs.units if u.get("interrupt"))
                lief = (fs.end - fs.start) if fs.start and fs.end and not fs.estimated else fs.ran()
                parts.append("%d. Versuch abgebrochen in %s (%s, nach %s)" % (
                    fs.attempt, us["step"], us.get("content") or "", lief))
            else:
                parts.append("%d. Versuch vollstaendig (%s)" % (fs.attempt, fs.ran()))
            if fs.start and fs.end and not fs.estimated:      # 0.13.0: echte Zeiten aus dem Ereignislog
                parts[-1] = parts[-1][:-1] + ", %s-%s%s)" % (fs.start.strftime("%H:%M:%S"), fs.end.strftime("%H:%M:%S"),
                                                             ", als " + fs.recipe if fs.recipe != lst[0].recipe else "")
        last = lst[-1]
        after = [fs for fs in r.steps if r.steps.index(fs) > r.steps.index(last)]
        rec = [fs for fs in after if not re.search(r"RINS|DRY|QDR|LPD-OR", fs.recipe, re.I)]
        weg = sorted(chemie_von(lst[0]) - chemie_von(last))
        if not last.aborted and len(lst) > 1 and weg:
            # 0.13.0 (HDXU5 28.11.): letzter "Versuch" ist ein anderes Unit-Rezept ohne die Chemie (z. B. suisen)
            erst = lst[0].recipe if lst[0].recipe != last.recipe else "Schritt %02d" % lst[0].no
            res = "nach %d Versuch(en) abgebrochen, %s nicht fertig - zuletzt nur %s gefahren (ohne %s)" % (
                len(lst) - 1, erst, last.recipe or "?", ", ".join(weg))
        elif last.aborted and after and not rec:
            res = "nach %d Versuch(en) abgebrochen, danach nur gespuelt/getrocknet (%s)" % (
                len(lst), ", ".join(dict.fromkeys(fs.recipe for fs in after)))
        elif last.aborted:
            res = ("nach %d Versuch(en) aufgegeben, nicht weitergefahren" % len(lst)) if not after else \
                ("nach %d Versuch(en) aufgegeben, restliche Schritte gefahren" % len(lst))
        else:
            res = "weitergefahren, Schritt wiederholt" + (", Rezept zu Ende" if after else "")
        out.append({"step": lst[0], "n": len(lst), "text": "; ".join(parts), "result": res,
                    "resume": lst[1].start if len(lst) > 1 else None})
    return out



# ---------------------------------------------------------------- Ereignislog der Anlage (0.13.0)
# HDXU5 28.11.2026 (Thomas 30.11.): Lose ohne HCl. Im Prozesslog (Process.NN.Log / proc-*.csv) fehlen dann
# Zeiten und Namen: Wet Process End = 31.12.1969, das Unit-Rezept eines abgebrochenen Schritts wird mit dem
# zuletzt gewaehlten Rezept ueberschrieben (HCL-180R -> suisen), die Trocknung fehlt, wenn die Automatik
# verlassen wird. Das Ereignislog der Anlage (event.NN.Log im Log-Ordner, Bedienung in Operation.NN.Log)
# hat dagegen jede Schritt-Start/-Ende-Meldung mit Los, Becken und Unit-Rezept, jeden Alarm mit Becken,
# Prozessauswahl (Weiterfahren) und Auto -> Manual.
# Zeile: Datum,Zeit:Nr,Text,Code,Los1,Los2,Flow,Benutzer,Becken,,Unit-Rezept.Becken,Flow-Schritt,Unit-Schritt
# Flow-Schritt im Ereignislog = Prozesslog-Nummer minus 1 (Prozesslog zaehlt ab 2), ausser bei
# "Process Selection Start" (dort Prozesslog-Nummer, Unit-Schritt).
class AEv:
    __slots__ = ("t", "nr", "text", "code", "lots", "flow", "unit", "urez", "fno", "ustep", "alcode", "quelle")

    def __init__(self, **k):
        for a in self.__slots__:
            setattr(self, a, k.get(a))

    def label(self):
        x = self.text
        if self.urez:
            x += " " + self.urez
        if self.alcode:
            info = alarm_info(self.alcode.upper())
            x += " %s%s" % (self.alcode.upper(), (" " + info[0]) if info and info[0] else "")
        return x


SCHRITT_EV = ("Step Start", "Step Completed", "Process Data Notification")
ANLAGE_EV = ("Auto -> Manual", "Manual -> Auto", "Cycle Pause", "Cycle Pause Reset", "Transfer Pause",
             "Transfer Pause Reset", "Alarm", "Alarm Reset", "Process Selection Start")
ABLAUF_LEISE = ("Movement Completed", "Stanby Position Movement Instruction", "Wafer Transfer Instruction",
                "Process Data Request Signal Received", "Start Possible", "Load Request", "Unload Request",
                "Alarm Reset Completed", "READY", "EXECUTING", "Log File Save")


def lese_ereignislog(paths):
    """event.NN.Log / Operation.NN.Log (auch als CSV) -> {'ev': [AEv], 'von', 'bis', 'dateien'}."""
    seen, out = set(), []
    for path in paths:
        quelle = "Bedienung" if _csv_art(path) == "bedienung" else "Ereignis"
        with open(path, encoding="latin-1") as f:
            for raw in f:
                line = raw.rstrip("\r\n")
                p = [x.strip() for x in line.split(",")]
                if len(p) < 4 or not re.match(r"\d{4}/\d\d/\d\d$|[A-Z][a-z]{2}\.\d\d\.\d\d$", p[0]):
                    continue
                t = _dt(p[0], p[1])
                if t is None or (quelle, line) in seen:
                    continue
                seen.add((quelle, line))
                p += [""] * (13 - len(p))
                nr = int(p[1].split(":")[3]) if p[1].count(":") >= 3 and p[1].split(":")[3].isdigit() else 0
                e = AEv(t=t, nr=nr, text=p[2], code=p[3], lots=tuple(x for x in (p[4], p[5]) if x), flow=p[6],
                        unit=p[8], quelle=quelle)
                if p[2] in ("Alarm", "Alarm Reset", "Alarm Reset Completed"):
                    e.alcode = p[11] or p[10]
                else:
                    e.urez = p[10].rsplit(".", 1)[0] if p[10] else ""
                    e.fno = int(p[11]) if p[11].isdigit() else None
                    e.ustep = int(p[12]) if p[12].isdigit() else None
                out.append(e)
    out.sort(key=lambda e: (e.t, e.nr))
    return {"ev": out, "von": out[0].t if out else None, "bis": out[-1].t if out else None,
            "dateien": [os.path.basename(x) for x in paths]}


def _flow_gleich(flow, recipe):
    return not flow or flow.lower() in (recipe.lower(), recipe.lower() + ".flow")


def _becken(u):
    u = (u or "").upper()
    return "LPD" if u.startswith("LPD") else u


def ereignislog_anwenden(runs, alarms, anl):
    """Ereignislog an die Laeufe haengen: Ablauf, echte Schrittzeiten, echte Unit-Rezepte, Becken-Belegung,
    Alarmzuordnung ueber das Becken, Hinweise (Automatik verlassen, Weiterfahren, Rezept gewechselt)."""
    evs = anl["ev"]
    by_lot = defaultdict(list)
    for e in evs:
        for lot in e.lots:
            by_lot[lot].append(e)
    anlage = [e for e in evs if not e.lots and e.text in ANLAGE_EV]
    belegung = []                            # (Becken, von, bis, Lauf)
    anl["laeufe"] = 0
    for r in runs:
        if not r.load or not r.lots:
            continue
        lo = r.load - dt.timedelta(minutes=3)
        hi = (r.unload or r.wet_end or r.load + dt.timedelta(hours=12)) + dt.timedelta(minutes=5)
        mine = sorted({e for lot in r.lots for e in by_lot.get(lot, ())
                       if lo <= e.t <= hi and _flow_gleich(e.flow, r.recipe)}, key=lambda e: (e.t, e.nr))
        if not mine:
            continue
        anl["laeufe"] += 1
        # --- Becken-Belegung (wo war der Lauf wann)
        visits = []
        for e in mine:
            if e.text in SCHRITT_EV and e.unit:
                b = _becken(e.unit)
                if visits and visits[-1][0] == b and visits[-1][2] is None:
                    continue
                if visits and visits[-1][2] is None:
                    visits[-1][2] = e.t
                visits.append([b, e.t, None])
            elif e.text == "Unload Request (TUP) Received" and visits and visits[-1][0] == _becken(e.unit):
                visits[-1][2] = e.t
        if visits and visits[-1][2] is None:
            visits[-1][2] = r.unload or mine[-1].t
        r.belegung = visits
        belegung += [(b, a, z, r) for b, a, z in visits]
        # --- echte Unit-Rezepte je Flow-Schritt (Prozesslog ueberschreibt sie beim Rezeptwechsel)
        namen = defaultdict(list)
        wechsel = []
        for e in mine:
            if e.text in ("Step Start", "Process Data Notification") and e.urez and e.fno is not None:
                no = e.fno + 1
                if e.urez not in namen[no]:
                    if namen[no]:
                        wechsel.append((e.t, no, namen[no][-1], e.urez))
                    namen[no].append(e.urez)
        by_no = defaultdict(list)
        for fs in r.steps:
            by_no[fs.no].append(fs)
        for no, lst in by_no.items():
            nm = namen.get(no)
            if not nm:
                continue
            for i, fs in enumerate(lst):
                echt = nm[-1] if (i == len(lst) - 1 and not fs.aborted and len(lst) > 1) else nm[0]
                if fs.recipe != echt:
                    fs.recipe_log, fs.recipe = fs.recipe, echt
        # --- echte Schrittzeiten
        sel = [e for e in mine if e.text == "Process Selection Start" and e.fno is not None]
        for no, lst in by_no.items():
            se = [e for e in mine if e.text in SCHRITT_EV + ("Unload Request (TUP) Received",)
                  and e.fno is not None and e.fno + 1 == no]
            if not se:
                continue
            starts = [e.t for e in se if e.text in ("Step Start", "Process Data Notification")] or [se[0].t]
            done = [e.t for e in se if e.text in ("Step Completed", "Unload Request (TUP) Received")]
            # Die Anlage meldet das Ende des letzten Unit-Schritts manchmal schon mit der Nummer des naechsten
            # Flow-Schritts (09:00:59 'Step Completed RINS-ONB-2DR,5,4' = Ende SC1 STEP4) -> vor dessen Start dazu
            nx = [e for e in mine if e.fno is not None and e.fno + 1 == no + 1 and e.text in SCHRITT_EV]
            s_nx = min((e.t for e in nx if e.text == "Step Start"), default=None)
            if s_nx:
                done += [e.t for e in nx if e.text == "Step Completed" and e.t <= s_nx and (e.ustep or 0) > 1]
            if len(lst) == 1 and not lst[0].aborted:
                fs = lst[0]
                fs.start, fs.end, fs.estimated = min(starts), max(done or [se[-1].t]), False
                continue
            # mehrere Versuche: Bloecke von erstem bis letztem Versuch (auch 'Flow Recipe Step 0' dazwischen)
            i0, i1 = r.steps.index(lst[0]), r.steps.index(lst[-1])
            block = r.steps[i0:i1 + 1]
            neu = sorted({min(starts)} | {e.t for e in sel if e.fno == no and e.t > min(starts)}
                         | {t for t, n, a, b in wechsel if n == no})
            if len(neu) != len(block):
                lst[0].start, lst[0].estimated = min(starts), False
                continue
            for k, (fs, t0) in enumerate(zip(block, neu)):
                nxt = neu[k + 1] if k + 1 < len(neu) else None
                al = [e.t for e in evs if e.text == "Alarm" and _becken(e.unit) == _becken(fs.unit or lst[0].unit)
                      and t0 <= e.t and (nxt is None or e.t < nxt)]
                if fs.aborted and al:
                    t1 = al[0]
                elif nxt is not None:
                    t1 = nxt
                else:
                    t1 = max([t for t in done if t >= t0] or [t0])
                fs.start, fs.end, fs.estimated = t0, t1, False
        # --- Hinweise
        h = []
        for e in sel:
            h.append((e.t, "Prozessauswahl neu gestartet ab Schritt %d.%s" % (e.fno, e.ustep or 1)))
        for t, no, a, b in wechsel:
            h.append((t, "Unit-Rezept gewechselt in Schritt %d: %s -> %s" % (no, a, b)))
        ende = r.unload or mine[-1].t
        for e in anlage:
            if r.load <= e.t <= ende and e.text in ("Auto -> Manual", "Manual -> Auto"):
                h.append((e.t, "Anlage: %s (Automatik verlassen)" % e.text if e.text == "Auto -> Manual"
                          else "Anlage: %s" % e.text))
        h = ["%s %s" % (t.strftime("%d.%m. %H:%M"), x) for t, x in sorted(h)]
        if r.unload and anl["bis"] and anl["bis"] > r.unload and not any(e.text == "Unload Completed" for e in mine):
            h.append("kein 'Unload Completed' im Ereignislog - Lose von Hand entnommen?")
        r.ev_hinweise = h
        r.ablauf = mine + [e for e in anlage if r.load <= e.t <= ende and (
            e.text not in ("Alarm", "Alarm Reset") or any(_becken(e.unit) == b and a <= e.t <= z for b, a, z in visits)
            or e.text in ("Auto -> Manual", "Manual -> Auto"))]
        r.ablauf.sort(key=lambda e: (e.t, e.nr))
    # --- Alarme ueber das Becken zuordnen (wer war zur Alarmzeit im Becken?)
    anl["umgehaengt"] = 0
    for a in alarms:
        if a.how == "Los im Alarm" or _becken(a.unit) not in ("ONB1", "ONB2", "CHB1", "CHB2", "LPD"):
            continue
        hit = {r for b, von, bis, r in belegung if b == _becken(a.unit) and von <= a.on <= bis + dt.timedelta(seconds=60)}
        if len(hit) != 1:
            continue
        r = hit.pop()
        if a.run is not r:
            if a.run is not None and a in a.run.alarms:
                a.run.alarms.remove(a)
            a.run = r
            r.alarms.append(a)
            r.alarms.sort(key=lambda x: x.on)
            anl["umgehaengt"] += 1
        a.how = "Ereignislog (Lauf in %s)" % _becken(a.unit)
        st = [fs for fs in r.steps if fs.start and fs.end and not fs.estimated
              and fs.start <= a.on <= fs.end + dt.timedelta(seconds=30)]
        if st:
            a.step = st[-1]


# ---------------------------------------------------------------- Chemie vollstaendig? (0.13.0)
# (Name, Muster im Unit-Rezept, Inhalte im Unit-Schritt "Process Contents")
CHEMIE = [("HCl", r"HCL", {"HCL"}), ("SC1", r"^SC1", {"NH4OH", "H2O2"}), ("HF", r"^HF", {"HF"}),
          ("SPM", r"SPM", {"H2SO4"}), ("O3", r"OZON|^O3", {"O3"})]


def chemie_von(fs):
    inhalt = {x.strip().upper() for us in fs.units for x in (us.get("content") or "").split(",")}
    return {n for n, rx, tok in CHEMIE if re.search(rx, fs.recipe or "", re.I) or inhalt & tok}


def chemie_normal(runs):
    """Rezept -> Chemie eines normalen Laufs (haeufigste Menge aus Laeufen ohne Abbruch, mind. 2)."""
    c = defaultdict(Counter)
    for r in runs:
        if r.steps and not any(fs.aborted for fs in r.steps) and (r.wet_end or r.unload):
            c[r.recipe][frozenset(set().union(*(chemie_von(fs) for fs in r.steps)))] += 1
    out = {}
    for rec, cnt in c.items():
        menge, n = cnt.most_common(1)[0]
        if n >= 2:
            out[rec] = set(menge)
    return out


def chemie_pruefen(r, normal):
    """[(Chemie, 'abgebrochen'|'fehlt', Text)] - leer = alle geplanten Chemie-Schritte fertig."""
    if not r.steps or not (r.wet_end or r.unload):
        return []
    geplant = set(normal.get(r.recipe) or ())
    if not geplant:        # kein normaler Vergleichslauf: aus dem Flow-Rezeptnamen (SC1RHCL ...) und dem Lauf selbst
        geplant = {n for n, rx, tok in CHEMIE if n != "HF" and re.search(rx.lstrip("^"), r.recipe or "", re.I)}
    gelaufen = defaultdict(list)
    for fs in r.steps:
        for n in chemie_von(fs):
            gelaufen[n].append(fs)
    out = []
    for n, rx, tok in CHEMIE:
        if n not in geplant and n not in gelaufen:
            continue
        lst = gelaufen.get(n, [])
        if any(not fs.aborted for fs in lst):
            continue
        if lst:
            nos = {fs.no for fs in lst}
            ab = [fs for fs in r.steps if fs.no in nos and fs.aborted]     # auch Wiederholungen ohne Inhalt (nur DIP)
            rx_ok = re.search(rx, lst[0].recipe or "", re.I)
            name = "%02d %s %s" % (lst[0].no, lst[0].unit, lst[0].recipe if rx_ok else "(im Prozesslog: %s)" % (
                lst[0].recipe or "-"))
            zeiten = ", ".join("%s-%s" % (fs.start.strftime("%H:%M"), fs.end.strftime("%H:%M"))
                               for fs in ab if fs.start and fs.end and not fs.estimated)
            out.append((n, "abgebrochen", "%s abgebrochen (%s, %d Versuch%s%s)" % (
                n, name, len(ab), "e" if len(ab) != 1 else "", ": " + zeiten if zeiten else "")))
        else:
            out.append((n, "fehlt", "%s fehlt (Schritt nicht gelaufen)" % n))
    return out


# ---------------------------------------------------------------- HF-Konzentration (0.13.5)
# Thomas 08.12.2026: HF-Konzentration mitschreiben. Sie steht im Prozesslog beim HF-Schritt im CHB als
# "Concentration 1" (Start, Max, Min, Mittel, Streuung in %, z. B. 0,55), dazu Badalter (Life Time, min) und
# Laeufe seit Badwechsel (Life Count). HDXU1/3 und HDXN schreiben sie, HDXU5 (Format C) schreibt im CHB nur
# Temperatur und Badalter - dort bleibt die Spalte leer. Der H-Server hat keine Konzentration.
def hf_werte(r):
    """HF-Schritt(e) eines Laufs im CHB -> dict oder None. Bei Wiederholung zaehlt der letzte Versuch."""
    best = None
    for fs in r.steps:
        unit = (fs.unit or "").upper()
        if not (unit.startswith("CH") or "HF" in (fs.recipe or "").upper()):
            continue
        for us in fs.units:
            conc = [_num(x) for x in (us.get("conc") or [])]
            hf = "HF" in (fs.recipe or "").upper() or "HF" in (us.get("content") or "").upper()
            life = _cell(us, "Life Time", 0)
            if not hf and not (conc and conc[0]):
                continue
            if not (conc and any(conc[:4])) and life is None:
                continue
            best = {"becken": fs.unit, "rezept": fs.recipe,
                    "start": conc[0] if len(conc) > 0 else None, "max": conc[1] if len(conc) > 1 else None,
                    "min": conc[2] if len(conc) > 2 else None, "mittel": conc[3] if len(conc) > 3 else None,
                    "life": life, "count": _cell(us, "Life Count", 0)}
            if best["start"] == 0 and not any((best["max"], best["min"], best["mittel"])):
                best["start"] = best["max"] = best["min"] = best["mittel"] = None     # 0 = nicht gemessen
    return best


# ---------------------------------------------------------------- Ausgabe
# Messwerte je Unit-Schritt wie in der Access-DB (FC821L22conv: Resistivity1-5, Concentration11-25, LifeTime ...)
_V = ("Start", "Max", "Min", "Mittel", "Streuung")
EXTRA = ([("Resistivity", i) for i in range(5)] + [("Concentration 1", i) for i in range(5)]
         + [("Concentration 2", i) for i in range(5)]
         + [("Life Time", 0), ("Life Count", 0), ("Correction Time", 0), ("Chamber Pressure", 0),
            ("Lifter Speed 1", 0), ("Lifter Speed 2", 0), ("N2 Blow", 0)]
         + [("DIWFlow", i) for i in range(4)] + [("DSonic", 3), ("N2Conc", 3), ("LifeUpAlarm", 0)])
EXTRA_HEAD = (["Res " + v for v in _V] + ["Konz1 " + v for v in _V] + ["Konz2 " + v for v in _V]
              + ["Life Time", "Life Count", "Correction Time", "Chamber Pressure", "Lifter Speed 1",
                 "Lifter Speed 2", "N2 Blow"]
              + ["DIWFlow " + v for v in _V[:4]] + ["DSonic Mittel", "N2Conc Mittel", "LifeUpAlarm"])


def _cell(us, key, i):
    v = (us.get("x") or {}).get(key)
    if not v or i >= len(v) or v[i] == "":
        return None
    n = _num(v[i])
    return n if n is not None else v[i]


# ---------------------------------------------------------------- Problemlots
# Thomas 11.10.: Problemlot = abgebrochen, zuordenbarer Alarm, Schrittzahl passt nicht zum Rezept
# (Schritt doppelt/ausgelassen) oder andere Trocknung als normal. Normal = haeufigste Schrittfolge des Rezepts
# im selben Prozesslog (Becken-Haelfte 1/2 gleichgesetzt).
# 0.11.0 (Thomas 22.11.): Der Trockenschritt heisst je Anlage anders (Daten Aug.-Okt. 2026: HDXN1/2 "Standard-DRY",
# HDXU1/3 und Teile HDXN1 "Standerd-DRY", HDXU5 "LPD DRY"). Die Namen stehen in dns821_trocknung.csv
# (neben dns821.py, mit Excel/Editor aenderbar, Spalte Anlage = HDXU1 ... oder "alle").
TROCKNUNG_DATEI = "dns821_trocknung.csv"
TROCKNUNG_STANDARD = ("Standard-DRY", "Standerd-DRY", "LPD DRY")
_TROCKEN = None


def _tname(x):
    return re.sub(r"[\s_-]+", " ", (x or "").strip().lower())


def trocknungen(eq=None):
    """Normale Trockenschritt-Namen fuer die Anlage (Datei dns821_trocknung.csv, sonst Standardliste)."""
    global _TROCKEN
    if _TROCKEN is None:
        _TROCKEN = defaultdict(set)
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), TROCKNUNG_DATEI)
        try:
            import csv
            with open(path, encoding="utf-8-sig") as f:
                for row in csv.reader(f, delimiter=";"):
                    if len(row) >= 2 and row[0].strip() and row[1].strip() and row[0].strip().lower() != "anlage":
                        _TROCKEN[row[0].strip().upper()].add(_tname(row[1]))
        except OSError:
            pass
        if not _TROCKEN:
            _TROCKEN["ALLE"] = {_tname(x) for x in TROCKNUNG_STANDARD}
    return _TROCKEN["ALLE"] | _TROCKEN.get((eq or "").upper(), set())


def ist_trocknung(name, eq=None):
    return _tname(name) in trocknungen(eq)


def trockenschritte(runs):
    """Counter (Becken, Rezept) des letzten Schritts aller fertigen Laeufe - zeigt, wie die Trocknung heisst."""
    return Counter((r.steps[-1].unit, r.steps[-1].recipe) for r in runs if r.steps and (r.wet_end or r.unload))


def _norm_unit(u):
    return re.sub(r"[12]$", "", u or "")


def _folge(r):
    """Schrittfolge ohne Wiederholungen (Versuch 1), Haelfte neutral."""
    return tuple((fs.no, _norm_unit(fs.unit), re.sub(r"(ONB|CHB)[12]", r"\1", fs.recipe)) for fs in r.steps if fs.attempt == 1)


def normalfolgen(runs):
    c = defaultdict(Counter)
    for r in runs:
        if r.steps:
            c[r.recipe][_folge(r)] += 1
    out = {}
    for rec, cnt in c.items():
        seq, n = cnt.most_common(1)[0]
        if n >= 2 and n * 2 >= sum(cnt.values()) * 0.5:     # mind. 2 Laeufe und deutlich die haeufigste Folge
            out[rec] = seq
    return out


def problemgruende(r, norm, eq=None):
    """Liste (Art, Text) - leer = kein Problemlot."""
    g = []
    fertig = bool(r.wet_end or r.unload)
    if r.chemie:                 # 0.13.0: geplante Chemie nicht (fertig) gelaufen - wichtigster Grund
        g.append(("Protokoll" if all(st == LUECKE for n, st, t in r.chemie) else "Chemie",
                  "; ".join(t for n, st, t in r.chemie)))
    if r.ende_1969:              # 0.13.0
        g.append(("Lauf unvollstaendig", "Wet Process End nicht geschrieben (Anlage: 31.12.1969) - Lauf nicht "
                  "regulaer beendet, z. B. Automatik verlassen" + ("; " + "; ".join(r.ev_hinweise) if r.ev_hinweise else "")))
    if not r.steps:
        # 0.11.0: lief beim Export noch (oder noch nicht nass) -> kein Problemlot
        return [("Schritte", "keine Schritte im Prozesslog")] if fertig else []
    if r.interrupts or any(fs.aborted for fs in r.steps):
        g.append(("Abbruch", "unterbrochen in " + ", ".join(dict.fromkeys(fs.label() for fs, us in r.interrupts))))
    if r.alarms:
        # nur Be-/Entladung oder FabView-Code 5 (SMIF, Hinweise) -> schwaecher, eigene Kennung
        leicht = all(alarm_info(a.code)[1] == 5 or kategorie(a.text) == "Be-/Entladung" for a in r.alarms)
        g.append(("Alarm (Be-/Entladung)" if leicht else "Alarm",
                  "; ".join(dict.fromkeys("%s %s" % (a.code, a.text) for a in r.alarms))))
    if not fertig:      # lief beim Export noch -> Schritte/Trocknung nicht bewerten
        return g
    doppelt = [fs for fs in r.steps if fs.attempt > 1]
    if doppelt:
        g.append(("Schritt doppelt", ", ".join(dict.fromkeys(fs.label() for fs in doppelt))))
    soll = norm.get(r.recipe)
    ist = _folge(r)
    if soll and ist != soll:
        s_set, i_set = set(soll), set(ist)
        fehlt = [x for x in soll if x not in i_set]
        extra = [x for x in ist if x not in s_set]
        lab = lambda x: "%02d %s %s" % x
        if fehlt:
            g.append(("Schritt fehlt", ", ".join(lab(x) for x in fehlt)))
        if extra:
            g.append(("Schritt anders/extra", ", ".join(lab(x) for x in extra)))
        if not fehlt and not extra:
            g.append(("Reihenfolge", "Schrittfolge anders als normal"))
    if soll and len(r.steps) != len(soll) and not any(a in ("Schritt doppelt", "Schritt fehlt", "Schritt anders/extra")
                                                      for a, t in g):
        g.append(("Schrittzahl", "%d Schritte statt %d" % (len(r.steps), len(soll))))
    last = r.steps[-1]
    normal_dry = soll[-1][2] if soll else None
    if not ist_trocknung(last.recipe, eq) and last.recipe != normal_dry:
        lpd = [e for e in r.ablauf if e.text == "Step Completed" and _becken(e.unit) == "LPD"]
        if last.unit == "LPD" and lpd:          # 0.13.0: Ereignislog zeigt die Trocknung, Prozesslog nicht
            g.append(("Trocknung", "nicht im Prozesslog, laut Ereignislog LPD-Schritte %s-%s" % (
                lpd[0].t.strftime("%d.%m. %H:%M"), lpd[-1].t.strftime("%H:%M"))))
            return g
        if re.match(r"rinse.?dry", last.recipe or "", re.I):
            txt = "%s statt %s: Prozess nach Chemie/Spuelung abgebrochen, nur gespuelt/getrocknet" % (
                last.recipe, normal_dry or "Standard-DRY")
        elif last.unit == "LPD":
            txt = "%s statt %s" % (last.recipe or "-", normal_dry or "Standard-DRY")
        else:
            txt = "KEINE Trocknung im Log (letzter Schritt %s) - sehr selten, bitte pruefen" % last.label()
        g.append(("Trocknung", txt))
    return g


LUECKE = "nicht im Protokoll"


def protokollluecken(runs):
    """19.12.2026 (HDXU1 Lauf 7817, 16.12.2026): Ein Chemie-Schritt fehlt im Prozesslog, der Lauf war aber so lange nass
    wie ueblich und ohne Abbruch -> nur das Protokoll hat eine Luecke (Badtemperatur zeigte, dass SC1 lief)."""
    def nass(r):
        return (r.wet_end - r.wet_start).total_seconds() / 60 if r.wet_end and r.wet_start else None
    nz = defaultdict(list)
    for r in runs:
        if nass(r) and not r.chemie and not any(fs.aborted for fs in r.steps):
            nz[r.recipe].append(nass(r))
    for r in runs:
        if not r.chemie or any(fs.aborted for fs in r.steps) or r.ende_1969 or len(nz[r.recipe]) < 3 or not nass(r):
            continue
        ueb = statistics.median(nz[r.recipe])
        if all(st == "fehlt" for n, st, t in r.chemie) and nass(r) >= ueb - 3:
            r.chemie = [(n, LUECKE, "%s steht nicht im Prozesslog, Nasszeit aber wie ueblich (%.1f min, ueblich %.1f): "
                         "vermutlich nur Protokollluecke, bitte pruefen" % (n, nass(r), ueb)) for n, st, t in r.chemie]


def gefahren(r, norm=None):
    """19.12.2026 (Thomas, HDXU5): Klartext, ob das Rezept am Ende ganz gefahren wurde. Das Blatt Laeufe nannte nur den
    Abbruch, das Blatt Schritte zeigte alle Schritte - das sah widerspruechlich aus."""
    if not (r.wet_end or r.unload):
        return "laeuft noch / kein Ende im Prozesslog"
    if not r.steps:
        return "unklar - keine Schritte im Prozesslog"
    if r.chemie and all(st == LUECKE for n, st, t in r.chemie):
        return "pruefen - " + "; ".join(t for n, st, t in r.chemie)
    grund = [t for n, st, t in r.chemie]
    letzte = {}
    for fs in r.steps:
        if fs.no:
            letzte[fs.no] = fs
    grund += [fs.label() + " abgebrochen und nicht fertig wiederholt" for fs in letzte.values() if fs.aborted]
    if r.ende_1969:
        grund.append("Lauf nicht regulaer beendet")
    if grund:
        return "NEIN - " + "; ".join(dict.fromkeys(grund))
    soll = (norm or {}).get(r.recipe)
    fehlt = [x for x in soll or () if x not in set(_folge(r))]
    if fehlt:
        return "pruefen - anders als ueblich, fehlt: " + ", ".join("%02d %s %s" % x for x in fehlt)
    if r.interrupts:
        return "ja, nach Unterbrechung (wiederholt: %s)" % ", ".join(dict.fromkeys(fs.label() for fs, us in r.interrupts))
    return "ja"


def schritt_ergebnis(us):
    if us.get("interrupt"):
        return "abgebrochen"
    return "gelaufen" if us.get("time") else "nicht gelaufen"


def einstufung(g):
    """Kurze Einstufung fuer Filter/Sortierung (Thomas 22.11.: abgebrochen mit Alarm | Schrittzahl | Trocknung)."""
    art = {a for a, t in g}
    out = []
    if "Chemie" in art:              # 0.13.0
        out.append("Chemie unvollstaendig")
    if "Protokoll" in art:
        out.append("Protokollluecke?")
    if "Lauf unvollstaendig" in art:
        out.append("Lauf nicht beendet")
    if "Abbruch" in art:
        out.append("Abbruch mit Alarm" if "Alarm" in art else "Abbruch ohne Alarm")
    elif "Alarm" in art:
        out.append("Alarm ohne Abbruch")
    if art & {"Schritt doppelt", "Schritt fehlt", "Schritt anders/extra", "Reihenfolge", "Schrittzahl", "Schritte"}:
        out.append("Schritte")
    if "Trocknung" in art:
        out.append("Trocknung")
    if not out and "Alarm (Be-/Entladung)" in art:
        out.append("nur Be-/Entladealarm")
    return " + ".join(out)


# ---------------------------------------------------------------- Wartezeiten (0.11.0)
# Thomas 22.11.: wie in LRLog (Transportzeiten) auch Transport- und Wartezeiten erfassen, v. a. Warten auf andere
# Laeufe. Die DNS schreibt keine Roboterfahrten, deshalb:
#   - je Lauf: Nasszeit (Wet Process Start..End) minus Summe der gefahrenen Schrittzeiten = Transport + Warten
#     (alle Formate, auch HDXU5; bei Abbruch steckt der Stillstand mit drin -> eigene Spalte)
#   - mit echten Schrittzeiten (HDXN, Flow Step Start/End Time): Luecke vor jedem Schritt, getrennt Warten vor
#     dem Trockner (LPD). HDXU1/3 haben nur geschaetzte Zeiten -> nur die Summe.
# Ueblich = Median gleiches Rezept (ohne Abbruch, mind. WARTE_MIN_N Laeufe); Warnung ab WARTE_WARN_MIN darueber.
WARTE_MIN_N = 5
WARTE_WARN_MIN = 15.0      # Minuten ueber ueblich; HDXN1 Aug.-Okt.: 5 min -> 27 %, 15 min -> 6 % der Laeufe


def wartezeit(r):
    """dict(nass, schritte, warten, lpd, luecke, echt) in Minuten bzw. None."""
    if not (r.steps and r.wet_start and r.wet_end):
        return None
    nass = (r.wet_end - r.wet_start).total_seconds() / 60
    schritte = sum((fs.ran() for fs in r.steps), dt.timedelta()).total_seconds() / 60
    w = dict(nass=nass, schritte=schritte, warten=max(0.0, nass - schritte), lpd=None, luecke=None,
             echt=all(fs.start and fs.end and not fs.estimated for fs in r.steps))
    if w["echt"]:
        gaps = []
        for a, b in zip(r.steps, r.steps[1:]):
            s = (b.start - a.end).total_seconds()
            gaps.append((s, a, b))
            if b.unit == "LPD" and a.unit != "LPD" and w["lpd"] is None:
                w["lpd"] = max(0.0, s / 60)
        if gaps:
            s, a, b = max(gaps, key=lambda x: x[0])
            w["luecke"] = (s / 60, "%s -> %s" % (a.label(), b.label()))
    return w


def wartezeiten(runs):
    """Setzt r.warte (dict oder None) und r.warte_ueblich (warten, lpd) je Lauf."""
    by = defaultdict(lambda: ([], []))
    for r in runs:
        r.warte = wartezeit(r)
        if r.warte and not any(fs.aborted for fs in r.steps) and not any(fs.attempt > 1 for fs in r.steps):
            by[r.recipe][0].append(r.warte["warten"])
            if r.warte["lpd"] is not None:
                by[r.recipe][1].append(r.warte["lpd"])
    med = {k: (statistics.median(a) if len(a) >= WARTE_MIN_N else None,
               statistics.median(b) if len(b) >= WARTE_MIN_N else None) for k, (a, b) in by.items()}
    for r in runs:
        r.warte_ueblich = med.get(r.recipe, (None, None))


def warte_hinweis(r):
    """Text, wenn deutlich laenger gewartet wurde als ueblich (sonst None)."""
    w = getattr(r, "warte", None)
    if not w:
        return None
    u, ul = getattr(r, "warte_ueblich", (None, None))
    out = []
    if u is not None and w["warten"] > u + WARTE_WARN_MIN:
        out.append("gesamt %.0f statt ca. %.0f min" % (w["warten"], u))
    if ul is not None and w["lpd"] is not None and w["lpd"] > ul + WARTE_WARN_MIN:
        out.append("vor Trockner %.0f statt ca. %.0f min" % (w["lpd"], ul))
    if out and any(fs.aborted for fs in r.steps):
        out.append("mit Stillstand nach Abbruch")
    return ", ".join(out) or None


EXCEL_MAX = 1000000


HF_KOPF = ["HF Becken", "HF Unit-Rezept", "HF-Konz. Start %", "HF-Konz. Mittel %", "HF-Konz. Min %",
           "HF-Konz. Max %", "HF Badalter min", "HF Laeufe seit Badwechsel", "HF-Konz.-Alarme im Lauf"]


def konz_alarme(alarms):
    """0.13.6: Konzentrationsalarme der CHB (CHB2 concentration L/LL/H/HH error). HDXU4/HDXU5 schreiben keine
    HF-Konzentration ins Prozesslog, diese Alarme sind dort der einzige Hinweis auf die Konzentration."""
    return [a for a in alarms if a.on and "concentration" in (a.text or "").lower() and (a.unit or a.text[:4]).upper().startswith("CH")]


def _konz_im_lauf(r, h, kal):
    """Konzentrationsalarme im HF-Becken des Laufs zwischen Wet Start und Wet End (bzw. Unload)."""
    if not h or not r.wet_start:
        return []
    ende = r.wet_end or r.unload or (r.wet_start + dt.timedelta(hours=2))
    b = (h["becken"] or "").upper()
    return [a for a in kal if r.wet_start <= a.on <= ende and (a.unit or a.text[:4]).upper().startswith(b[:4])]


def _hf_zusammenfassung(sel):
    """Abgleich: je CHB Anzahl Laeufe und Spannweite der HF-Konzentration (Mittelwert je Lauf)."""
    je = defaultdict(list)
    ohne = 0
    for r in sel:
        h = hf_werte(r)
        if not h:
            continue
        if h["mittel"] is None:
            ohne += 1
        else:
            je[h["becken"]].append(h["mittel"])
    teile = ["%s: %d Laeufe, %.2f-%.2f %% (Median %.2f)" % (b, len(v), min(v), max(v), statistics.median(v))
             for b, v in sorted(je.items())]
    if ohne:
        teile.append("%d HF-Laeufe ohne Konzentration (Anlage schreibt keine, z. B. HDXU4/HDXU5)" % ohne)
    return "; ".join(teile) or "keine HF-Laeufe"


def _konz_zusammenfassung(sel, kal, period):
    im = [a for a in kal if period[0] <= a.on < period[1]]
    if not im:
        return 0
    je = Counter(re.sub(r"\s+", " ", a.text).replace(" error", "") for a in im)
    lauf = {id(a) for r in sel for a in _konz_im_lauf(r, hf_werte(r), im)}
    return "%d (%s); davon %d waehrend eines HF-Laufs im selben Becken" % (
        len(im), ", ".join("%s %d" % kv for kv in sorted(je.items())), len(lauf))


def _hf_spalten(h, ka=()):
    if not h:
        return [None] * len(HF_KOPF)
    return [h["becken"], h["rezept"], h["start"], h["mittel"], h["min"], h["max"], h["life"], h["count"],
            "; ".join("%s %s" % (a.on.strftime("%d.%m. %H:%M"), re.sub(r"\s+", " ", a.text)) for a in ka) or None]


def _spalte_vor(ws, nach):
    """Letzte Spalte direkt hinter die Spalte `nach` setzen (Werte, Farben, Breiten)."""
    from copy import copy
    from openpyxl.utils import get_column_letter as L
    ziel = [c.value for c in ws[1]].index(nach) + 2
    n = ws.max_column
    br = [ws.column_dimensions[L(i)].width for i in range(1, n + 1)]
    br.insert(ziel - 1, br.pop())
    for i, b in enumerate(br, 1):
        ws.column_dimensions[L(i)].width = b
    for row in ws.iter_rows():
        werte = [(c.value, copy(c._style)) for c in row]
        werte.insert(ziel - 1, werte.pop())
        for c, (v, s) in zip(row, werte):
            c.value, c._style = v, s


def write_xlsx(out, eq, runs, alarms, off, diffs, ev, period, events=(), hsdir=None, export=None, anl=None, nachl=None):
    """nachl (0.15.0): Liste der Nachlieferungs-Anforderungen; wird hier um unklare Laeufe ergaenzt und zusammengefasst."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    bold = Font(bold=True)
    orange = PatternFill("solid", fgColor="FFD8A8")

    def sheet(ws, head, rows, widths=None, mark=None):
        if len(rows) > EXCEL_MAX:   # Excel kann max. 1.048.576 Zeilen -> Blatt als CSV daneben
            import csv
            path = _freier_name("%s_%s.csv" % (os.path.splitext(out)[0], ws.title))
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(head)
                for row in rows:
                    w.writerow(["" if v is None else v.strftime("%d.%m.%Y %H:%M:%S") if isinstance(v, dt.datetime)
                                else str(v).replace(".", ",") if isinstance(v, float) else v for v in row])
            print("  Blatt %s hat %d Zeilen (zu viel fuer Excel) -> %s" % (ws.title, len(rows), path))
            ws.append(["Zu viele Zeilen fuer Excel (%d). Daten stehen in:" % len(rows)])
            ws.append([path])
            return
        ws.append(head)
        for c in ws[1]:
            c.font = bold
        for row in rows:
            ws.append(row)
            if mark and mark(row):
                for c in ws[ws.max_row]:
                    c.fill = orange
        ws.freeze_panes = "A2"
        for i, h in enumerate(head, 1):
            ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(h, max(10, min(40, len(h) + 2)))
        ws.auto_filter.ref = ws.dimensions

    sel = [r for r in runs if r.load and period[0] <= r.load < period[1]]
    sel.sort(key=lambda r: r.load)
    # 0.11.0: Problemlots und Wartezeiten vorab, damit sie auch im Blatt Laeufe stehen (Filter)
    norm = normalfolgen(runs)
    chem_norm = chemie_normal(runs)          # 0.13.0
    for r in runs:
        r.chemie = chemie_pruefen(r, chem_norm)
    protokollluecken(runs)
    if nachl is not None:                     # 0.15.0
        nachl.extend(nachlieferung_laeufe(eq, sel, norm, export))
        nachl[:] = nachlieferung_zusammenfassen(nachl)
    for r in runs:
        r.problem = problemgruende(r, norm, eq)
    wartezeiten(runs)
    kal = konz_alarme(alarms)          # 0.13.6
    ws = wb.active
    ws.title = "Laeufe"
    rows = []
    for r in sel:
        fl = r.flags()
        intr = "; ".join("%02d %s %s %s" % (fs.no, fs.unit, fs.recipe, us["step"]) for fs, us in r.interrupts)
        al = "; ".join("%s %s%s" % (a.on.strftime("%H:%M"), a.code, " " + a.text) for a in r.alarms)
        dauer = (r.unload - r.load).total_seconds() / 60 if r.unload else None
        nass = (r.wet_end - r.wet_start).total_seconds() / 60 if r.wet_end and r.wet_start else None
        soll = _soll_min(r)          # 0.11.0: ohne Sollzeit (HDXU5) die gefahrene Zeit statt 0
        hs = r.hs or {}
        w = r.warte or {}
        rt = retries(r)
        rows.append([r.nr, ", ".join(str(n) for n in getattr(r, "events", [])) or None, r.load, r.unload, r.wet_start, r.wet_end, " / ".join(r.lots), r.recipe,
                     sum(r.waf) or None, round(dauer, 1) if dauer else None, round(nass, 1) if nass else None,
                     round(soll, 1), fl["interrupt"], fl["temp_alarm"], fl["chem_alarm"], fl["res_alarm"],
                     intr, len(r.alarms), al, round(hs["pause_min"], 1) if hs.get("pause_min") else None,
                     "; ".join("%s: %s" % (x["step"].label(), x["text"]) for x in rt) or None,
                     "; ".join(x["result"] for x in rt) or None, held_text(r) or None,
                     (hs["hs_lot"].strftime("%d.%m.%y %H:%M:%S") + " (ohne Barcode)") if hs.get("ohne_barcode")
                     else hs.get("hs_lot"), hs.get("hs_unload"),
                     einstufung(r.problem) or None,
                     round(w["warten"], 1) if w else None,
                     round(w["lpd"], 1) if w and w["lpd"] is not None else None,
                     warte_hinweis(r),
                     "; ".join(t for n, st, t in r.chemie) or None,
                     "fehlt (1969)" if r.ende_1969 else None,
                     "; ".join(r.ev_hinweise) or None,
                     *_hf_spalten(hf_werte(r), _konz_im_lauf(r, hf_werte(r), kal)), gefahren(r, norm)])
    sheet(ws, ["Process-Nr", "Stoerung Nr", "Lot Loading", "Lot Unloading", "Wet Start", "Wet End", "Lose", "Rezept",
               "Wafer", "Lauf min", "Nass min", "Soll Schritte min", "Unterbrechung", "Temp-Alarm",
               "Chem-Alarm", "Res-Alarm", "Unterbrochener Schritt", "Alarme (Anlage)", "Alarmtexte",
               "H-Server Pause min", "Weiterfahrversuche", "Ergebnis", "Angehalten durch Abbruch",
               "H-Server Los empfangen",
               "H-Server entladen", "Problemlot", "Transport+Warten min", "Warten vor Trockner min",
               "Warten laenger als ueblich", "Chemie unvollstaendig", "Wet End Anlage", "Ablauf (Ereignislog)",
               *HF_KOPF, "Rezept ganz gefahren?"], rows,
          {"Rezept ganz gefahren?": 60, "Problemlot": 26, "Warten laenger als ueblich": 40, "Lot Loading": 18, "Lot Unloading": 18, "Wet Start": 18, "Wet End": 18, "Lose": 18,
           "Unterbrochener Schritt": 40, "Alarmtexte": 60, "H-Server Los empfangen": 18, "H-Server entladen": 18,
           "Weiterfahrversuche": 70, "Ergebnis": 34, "Angehalten durch Abbruch": 70,
           "Chemie unvollstaendig": 50, "Ablauf (Ereignislog)": 70},
          mark=lambda row: row[12] or row[13] or row[14] or row[15] or row[17] or row[22] or row[25] or row[29] or row[30])

    ws = wb.create_sheet("Alarme")
    rows = []
    for a in alarms:
        if not (period[0] <= a.on < period[1]):
            continue
        d = (a.off - a.on).total_seconds() / 60 if a.off else None
        ev_ = getattr(a, "event", None)
        rows.append([ev_.nr if ev_ else None, ("Folge" if a in ev_.follow else "Ursache") if ev_ else None,
                     a.on, a.off, round(d, 1) if d is not None else None, a.code, a.text, a.level,
                     alarm_info(a.code)[1], kategorie(a.text), a.unit,
                     " / ".join(a.lots), a.recipe, a.hs_time,
                     a.run.nr if a.run else None, " / ".join(a.run.lots) if a.run else None,
                     a.run.recipe if a.run else None,
                     ("%02d %s %s%s" % (a.step.no, a.step.unit, a.step.recipe, " (gesch.)" if a.step.estimated else
                                         " (Versuch %d)" % a.step.attempt if a.step.attempt > 1 else ""))
                     if a.step else None, a.how])
    sheet(ws, ["Stoerung Nr", "Rolle", "Alarm ein", "Alarm aus", "Dauer min", "Code", "Text", "Level", "FabView-Code",
               "Kategorie (Abbruchformular)", "Einheit", "Los (Anlage)",
               "Rezept (Anlage)", "H-Server Zeit", "Lauf Process-Nr", "Lauf Lose", "Lauf Rezept",
               "Schritt", "Zuordnung"], rows,
          {"Alarm ein": 18, "Alarm aus": 18, "Text": 42, "H-Server Zeit": 18, "Schritt": 34, "Zuordnung": 22})

    ws = wb.create_sheet("Schritte")
    rows = []
    for r in sel:
        for fs in r.steps:
            for us in fs.units:
                rows.append([r.nr, " / ".join(r.lots), r.recipe, fs.no, fs.attempt, fs.unit,
                             fs.recipe + (" (Prozesslog: %s)" % fs.recipe_log if fs.recipe_log else ""), fs.start, fs.end,
                             "ja" if fs.estimated else "", us["step"], us.get("content"),
                             str(us["time"]) if us.get("time") else None,
                             *(_num(x) for x in ((us.get("temp") or []) + [None] * 4)[:4]),
                             int(bool(us.get("interrupt"))), int(bool(us.get("temp_alarm"))),
                             int(bool(us.get("chem_alarm"))), int(bool(us.get("res_alarm"))),
                             _num(((us.get("temp") or []) + [None] * 5)[4]),
                             *[_cell(us, k, i) for k, i in EXTRA], schritt_ergebnis(us)])
    sheet(ws, ["Process-Nr", "Lose", "Rezept", "Flow-Schritt", "Versuch", "Becken", "Unit-Rezept", "Start", "Ende",
               "Zeit geschaetzt", "Unit-Schritt", "Inhalt", "Dauer", "T Start", "T Max", "T Min", "T Mittel",
               "Unterbr.", "Temp-Al.", "Chem-Al.", "Res-Al.", "T Streuung",
               *[h for (k, i), h in zip(EXTRA, EXTRA_HEAD)], "Schritt gelaufen?"], rows,
          {"Start": 18, "Ende": 18, "Unit-Rezept": 20, "Inhalt": 24},
          mark=lambda row: row[4] > 1 or row[17] or row[18] or row[19] or row[20])

    ws = wb.create_sheet("Stoerungen")
    rows = []
    for e in events:
        if not (period[0] <= e.start < period[1]) or not (e.runs or e.pause):
            continue
        main_run = e.runs[0] if e.runs else None
        rt = retries(main_run) if main_run else []
        stand = (e.pause[1] - e.pause[0]).total_seconds() / 60 if e.pause else None
        intr = "; ".join(dict.fromkeys("%s %s" % (fs.label(), us["step"]) for fs, us in main_run.interrupts)) if main_run else None
        nth = None
        if main_run and e.follow:
            mine = sorted((x for x in events if main_run in x.runs and x.follow), key=lambda x: x.start)
            nth = mine.index(e) + 1
        oth = "; ".join("%s (%s): %s, ca. %d min" % (" / ".join(r.lots), r.recipe, art, wait)
                        for r in e.others for ee, art, wait in r.held if ee is e)
        rows.append([e.nr, e.start, e.off, e.pause[0] if e.pause else None, e.pause[1] if e.pause else None,
                     round(stand, 1) if stand else None,
                     "; ".join("%s %s" % (a.code, a.text) for a in e.causes) or None,
                     "; ".join("%s %s" % (a.code, a.text) for a in e.follow) or None,
                     ", ".join(sorted({a.unit for a in e.alarms if a.unit})) or None,
                     main_run.nr if main_run else None, " / ".join(main_run.lots) if main_run else None,
                     main_run.recipe if main_run else None, intr or None, nth,
                     "; ".join("%s: %s" % (x["step"].label(), x["text"]) for x in rt) or None,
                     rt[0]["resume"] if rt and rt[0]["resume"] else None,
                     "; ".join(x["result"] for x in rt) or None,
                     main_run.wet_end if main_run else None, getattr(e, "resume", None),
                     ", ".join(e.holds) or None, oth or None])
    sheet(ws, ["Nr", "Beginn", "Alarm aus", "H-Server Pause ab", "Weiterfahrt (H-Server)", "Stillstand min",
               "Ursache (Alarm)", "Folge (Alarm)", "Becken", "Process-Nr", "Lose", "Rezept",
               "Unterbrochen in", "Abbruch Nr", "Weiterfahrversuche", "Wiederholung ab (gesch.)", "Ergebnis",
               "Wet Process End", "Weiterfahrt Anlage (gesch.)", "H-Server: Lose auf Hold",
               "Mitbetroffene Laeufe"], rows,
          {"Beginn": 18, "Alarm aus": 18, "H-Server Pause ab": 18, "Weiterfahrt (H-Server)": 18,
           "Ursache (Alarm)": 40, "Folge (Alarm)": 36, "Lose": 18, "Unterbrochen in": 34,
           "Weiterfahrversuche": 80, "Wiederholung ab (gesch.)": 18, "Ergebnis": 36, "Wet Process End": 18,
           "H-Server: Lose auf Hold": 36, "Mitbetroffene Laeufe": 80, "Weiterfahrt Anlage (gesch.)": 18})

    ws = wb.create_sheet("Problemlots")
    rows = []
    arten = ["Abbruch", "Alarm", "Schritt doppelt", "Schritt fehlt", "Schritt anders/extra", "Trocknung",
             "Lauf unvollstaendig"]
    for r in sel:
        g = r.problem
        if not g:
            continue
        rt = retries(r)
        art = {a for a, t in g}
        soll = norm.get(r.recipe)
        rows.append([r.nr, r.load, r.wet_end or ("fehlt (1969)" if r.ende_1969 else None), " / ".join(r.lots),
                     r.recipe, einstufung(g), "; ".join(t for n, st, t in r.chemie) or None,
                     *[("x" if a in art else "nur Be-/Entladung" if a == "Alarm" and "Alarm (Be-/Entladung)" in art
                        else None) for a in arten],
                     len(soll) if soll else None, len(r.steps),
                     r.steps[-1].recipe if r.steps else None,
                     "; ".join("%s: %s" % (a, t) for a, t in g),
                     "; ".join(x["result"] for x in rt) or None, held_text(r) or None,
                     "; ".join(r.ev_hinweise) or None, gefahren(r, norm)])
    sheet(ws, ["Process-Nr", "Lot Loading", "Wet End", "Lose", "Rezept", "Einstufung", "Chemie unvollstaendig",
               *arten,
               "Schritte normal", "Schritte gefahren", "Letzter Schritt (Trocknung)", "Details", "Ergebnis",
               "Angehalten durch Abbruch", "Ablauf (Ereignislog)", "Rezept ganz gefahren?"], rows,
          {"Rezept ganz gefahren?": 60, "Lot Loading": 18, "Wet End": 18, "Lose": 18, "Einstufung": 30, "Letzter Schritt (Trocknung)": 22,
           "Details": 90, "Ergebnis": 40, "Angehalten durch Abbruch": 50, "Chemie unvollstaendig": 50,
           "Ablauf (Ereignislog)": 70},
          mark=lambda row: row[6])

    # 0.13.0: Ablauf der Problemlots aus dem Ereignislog der Anlage (Schritt fuer Schritt)
    if anl:
        ws = wb.create_sheet("Ablauf Problemlots")
        rows = []
        al_text = {}
        for a in alarms:
            al_text.setdefault(a.code.upper(), a.text)
        for r in sel:
            if not r.problem or not r.ablauf:
                continue
            for e in r.ablauf:
                if e.text in ABLAUF_LEISE:
                    continue
                code = (e.alcode or "").upper()
                rows.append([" / ".join(r.lots), r.recipe, e.t, e.text, _becken(e.unit) or None, e.urez or None,
                             (e.fno + (0 if e.text == "Process Selection Start" else 1)) if e.fno is not None else None,
                             e.ustep, code or None, al_text.get(code) or (alarm_info(code)[0] if code else None),
                             e.quelle])
        sheet(ws, ["Lose", "Rezept", "Zeit (Anlage)", "Ereignis", "Becken", "Unit-Rezept", "Flow-Schritt",
                   "Unit-Schritt", "Alarm", "Alarmtext", "Quelle"], rows,
              {"Lose": 18, "Zeit (Anlage)": 18, "Ereignis": 34, "Unit-Rezept": 18, "Alarmtext": 40},
              mark=lambda row: row[8] or row[3] in ("Auto -> Manual", "Process Selection Start", "Cycle Pause"))

    # 0.11.0: Wartezeiten je Lauf (Transport + Warten = Nasszeit minus gefahrene Schritte)
    ws = wb.create_sheet("Wartezeiten")
    rows = []
    for r in sel:
        w = r.warte
        if not w:
            continue
        u, ul = r.warte_ueblich
        rows.append([r.nr, r.load, " / ".join(r.lots), r.recipe, round(w["nass"], 1), round(w["schritte"], 1),
                     round(w["warten"], 1), round(u, 1) if u is not None else None,
                     round(w["warten"] - u, 1) if u is not None else None,
                     round(w["lpd"], 1) if w["lpd"] is not None else None, round(ul, 1) if ul is not None else None,
                     round(w["luecke"][0], 1) if w["luecke"] else None, w["luecke"][1] if w["luecke"] else None,
                     "Abbruch (Stillstand enthalten)" if any(fs.aborted for fs in r.steps) else None,
                     "Schrittzeiten der Anlage" if w["echt"] else "nur gesamt (Schrittzeiten geschaetzt/fehlen)",
                     warte_hinweis(r)])
    sheet(ws, ["Process-Nr", "Lot Loading", "Lose", "Rezept", "Nass min", "Schritte gefahren min",
               "Transport+Warten min", "ueblich (Rezept)", "ueber ueblich", "Warten vor Trockner min",
               "vor Trockner ueblich", "Groesste Luecke min", "zwischen", "Hinweis", "Quelle",
               "Warten laenger als ueblich"], rows,
          {"Lot Loading": 18, "Lose": 18, "zwischen": 60, "Quelle": 40, "Hinweis": 30,
           "Warten laenger als ueblich": 45},
          mark=lambda row: row[15])

    ws = wb.create_sheet("Abgleich")
    a_sel = [a for a in alarms if period[0] <= a.on < period[1]]
    hs_al = [e for e in ev if e[1] == "alarm" and e[2]["set"] and period[0] <= e[0] < period[1]]
    info = [
        ("Anlage", eq),
        ("Zeitraum", "%s bis %s" % (period[0].date(), (period[1] - dt.timedelta(days=1)).date())),
        ("Laeufe im Prozesslog", len(sel)),
        ("davon mit Unterbrechung/Alarmflag", sum(1 for r in sel if any(r.flags().values()))),
        ("davon mit zugeordnetem Anlagenalarm", sum(1 for r in sel if r.alarms)),
        ("Problemlots (Blatt Problemlots)", sum(1 for r in sel if getattr(r, "problem", None))),
        ("  Chemie unvollstaendig (Lose!)", "; ".join("%s: %s" % (" / ".join(r.lots), ", ".join(
            "%s %s" % (n, st) for n, st, t in r.chemie)) for r in sel if r.chemie) or 0),
        ("  Lauf ohne Wet Process End (1969)", sum(1 for r in sel if r.ende_1969)),
        *[("  " + k, v) for k, v in Counter(einstufung(r.problem) for r in sel if r.problem).most_common()],
        ("Trockenschritt (letzter Schritt, Laeufe)", "; ".join(
            "%s %s: %d%s" % (u, n, c, "" if ist_trocknung(n, eq) else " (nicht in %s)" % TROCKNUNG_DATEI)
            for (u, n), c in trockenschritte(sel).most_common(8))),
        ("Warten laenger als ueblich (Blatt Wartezeiten)", sum(1 for r in sel if warte_hinweis(r))),
        ("HF-Konzentration im Prozesslog (Laeufe)", _hf_zusammenfassung(sel)),
        ("Konzentrationsalarme CHB (Anlage)", _konz_zusammenfassung(sel, kal, period)),
        ("Alarme Anlage (al-*.csv)", len(a_sel)),
        ("  zugeordnet ueber Los im Alarm", sum(1 for a in a_sel if a.how == "Los im Alarm")),
        ("  zugeordnet ueber Zeitfenster", sum(1 for a in a_sel if a.run and a.how != "Los im Alarm")),
        ("  ohne Lauf (Leerlauf, Wartung, Port)", sum(1 for a in a_sel if not a.run)),
        ("Alarme H-Server (TOOL ALARM gesetzt)", len(hs_al)),
        ("  davon in Anlagen-Alarmhistorie gefunden", len(diffs)),
        ("Uhrzeit-Versatz H-Server minus Anlage (Median s)", round(off)),
        ("Versatz Spannweite s", "%d .. %d" % (min(diffs), max(diffs)) if diffs else ""),
        ("Laeufe mit H-Server-Losmeldung", sum(1 for r in sel if r.hs and r.hs.get("hs_lot"))),
        ("  davon ohne Barcode (Zeit aus .lot)", sum(1 for r in sel if r.hs and r.hs.get("ohne_barcode"))),
        ("DNS821-Version", VERSION),
    ] + ([("Nachlieferung (0.15.0)", "%d Anforderungen, siehe Blatt Nachlieferung" % len(nachl) if nachl
           else "keine noetig")] if nachl is not None else [])
    if anl:
        info += [("Ereignislog Anlage (event/Operation.NN.Log)", "%s bis %s, %d Meldungen" % (
                     anl["von"].strftime("%d.%m.%y %H:%M"), anl["bis"].strftime("%d.%m.%y %H:%M"), len(anl["ev"]))
                  if anl["ev"] else "leer"),
                 ("  Laeufe mit Ereignissen", anl.get("laeufe", 0)),
                 ("  Unit-Rezept im Prozesslog ueberschrieben (Laeufe)",
                  sum(1 for r in sel if any(fs.recipe_log for fs in r.steps))),
                 ("  Alarme ueber Becken-Belegung neu zugeordnet", anl.get("umgehaengt", 0))]
    for k, v in info:
        ws.append([k, v])
    ws.column_dimensions["A"].width = 52
    ws.column_dimensions["B"].width = 30
    for c in ws["A"]:
        c.font = bold
    _spalte_vor(wb["Laeufe"], "Rezept")
    _spalte_vor(wb["Problemlots"], "Einstufung")
    _spalte_vor(wb["Schritte"], "Inhalt")
    for row in wb["Laeufe"].iter_rows(min_row=2):
        for c in row:
            if isinstance(c.value, dt.datetime):
                c.number_format = "DD.MM.YY hh:mm:ss"
    for name in ("Alarme", "Schritte", "Stoerungen", "Problemlots", "Wartezeiten", "Ablauf Problemlots"):
        if name not in wb.sheetnames:
            continue
        for row in wb[name].iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, dt.datetime):
                    c.number_format = "DD.MM.YY hh:mm:ss"
    order = ["Abgleich", "Problemlots", "Ablauf Problemlots", "Stoerungen", "Laeufe", "Wartezeiten", "Alarme", "Schritte"]
    order = [n for n in order if n in wb.sheetnames]
    wb._sheets = [wb[n] for n in order] + [w for w in wb._sheets if w.title not in order]
    if export:
        stat = export_blaetter(wb, runs, lese_export(export), period[0], period[1])
        ws = wb["Abgleich"]
        for k, v in (("", ""), ("Vollexport der Anlage (0.9.3)", ", ".join(sorted(set(
                re.sub(r"^.*?((?:temp-)?trace-[a-z0-9]+|compound|oper|event)-.*$", r"\1", os.path.basename(p))
                for p in export)))),
                     ("  Becken-Belegungen (Blatt Badbelegung)", stat["belegung"]),
                     ("  Badwechsel CHB (Blatt Badwechsel)", stat["wechsel"]),
                     ("  Temperatur ausserhalb Grenzen (Zeitraeume)", stat["temp_aus"]),
                     ("  Ereignisse/Bedienung (Blatt Ereignisse)", stat["ereignisse"]),
                     ("  Programmstarts nicht vom Leitrechner (HOST)", stat["manuell"])):
            ws.append([k, v])
            ws.cell(ws.max_row, 1).font = Font(bold=True)
        lauf = wb["Laeufe"]
        spalte = lauf.max_column
        for i, k in enumerate(("Start durch (Anlage)", "Bedienung im Lauf (Anlage)", "Becken (Trace)"), 1):
            lauf.cell(1, spalte + i, k).font = Font(bold=True)
        nr2run = {r.nr: r for r in runs}
        for row in lauf.iter_rows(min_row=2):
            r = nr2run.get(row[0].value)
            if r is None:
                continue
            lauf.cell(row[0].row, spalte + 1, getattr(r, "export_start", None))
            lauf.cell(row[0].row, spalte + 2, "; ".join(getattr(r, "export_bedienung", [])) or None)
            lauf.cell(row[0].row, spalte + 3, ", ".join("%s %s-%s" % (b, e.strftime("%H:%M"), a.strftime("%H:%M"))
                                                        for b, e, a in getattr(r, "export_bad", [])) or None)
    if hsdir:
        lpt = lpt_ereignisse(hsdir, period[0], period[1])          # 0.12.0
        st = port_stoerungen(hsdir, period[0], period[1])          # 0.13.0
        if lpt:
            ws = wb["Abgleich"]
            ws.append(["Be-/Entladen (Blaetter Be-Entladen, Trend)", "%d Vorgaenge, %d laenger als ueblich" % (
                len(lpt), sum(1 for e in lpt if e["warn"]))])
            for row in lpt_uebersicht(lpt):
                ws.append(list(row))
            lpt_blaetter(wb, lpt, alarms, period[0], period[1], st)
        if st:
            for row in port_stoer_uebersicht(st):
                wb["Abgleich"].append(list(row))
            port_stoer_blatt(wb, st)
        bad_blaetter(wb, read_bad(hsdir, period[0], period[1]))
    if nachl:
        nachlieferung_blatt(wb, nachl)
    wb.active = 0
    wb.save(out)


def lese_anlage(procs, als):
    runs, seen = [], set()
    for p in procs:
        for r in read_proc(p):
            k = (r.load, tuple(r.lots), r.recipe)
            if k not in seen:
                seen.add(k)
                runs.append(r)
    alarms, seen = [], set()
    for p in als:
        for a in read_alarms(p):
            k = (a.on, a.code)
            if k not in seen:
                seen.add(k)
                alarms.append(a)
    alarms.sort(key=lambda a: a.on)
    return runs, alarms


def verknuepfen(eq, runs, alarms, hsdir, von, bis, anl=None):
    """H-Server-Tage = Zeitraum plus je ein Tag davor/danach (Laeufe ueber Mitternacht)."""
    days = None
    if von and bis:
        first, last = (von - dt.timedelta(days=1)).date(), bis.date()
        days = {first + dt.timedelta(days=i) for i in range((last - first).days + 1)}
    ev = read_hserver(hsdir, eq, days) if hsdir else []
    off, diffs = clock_offset(alarms, ev)
    assign(runs, alarms)
    if anl:
        ereignislog_anwenden(runs, alarms, anl)      # 0.13.0: echte Schrittzeiten, Rezeptnamen, Becken bei Alarm
    link_hserver(runs, ev, off)
    events = build_events(runs, alarms, ev, off)
    return ev, off, diffs, events


def auswerten(eq, procs, als, hsdir, out, von=None, bis=None):
    runs, alarms = lese_anlage(procs, als)
    ev, off, diffs, events = verknuepfen(eq, runs, alarms, hsdir, von, bis)
    days = sorted({e[0].date() for e in ev}) if ev else sorted({r.load.date() for r in runs if r.load})
    von = von or dt.datetime.combine(days[0], dt.time())
    bis = bis or dt.datetime.combine(days[-1], dt.time()) + dt.timedelta(days=1)
    write_xlsx(out, eq, runs, alarms, off, diffs, ev, (von, bis), events, hsdir)
    return runs, alarms, ev, off, diffs, events


def datum(text):
    """'15.06.2026', '15.6.26', '260615', '2026-06-15' -> datetime (Tagesanfang); leer -> None."""
    t = (text or "").strip()
    if not t:
        return None
    for f in ("%d.%m.%Y", "%d.%m.%y", "%y%m%d", "%Y-%m-%d", "%Y%m%d"):
        try:
            return dt.datetime.strptime(t, f)
        except ValueError:
            pass
    raise ValueError("Datum nicht erkannt: %r (z. B. 15.06.2026 oder 260615)" % t)


def main(eq, proc, al, hsdir, out, von=None, bis=None):
    return auswerten(eq, [proc], [al] if al else [], hsdir, out, von, bis)


def _freier_name(path):
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = "%s_%d%s" % (base, n, ext)
        n += 1
    return path


def _frage_zeitraum(frage):
    while True:
        try:
            von = datum(frage("Zeitraum von (z. B. 15.06.2026, leer = ab Anfang):  "))
            bis = datum(frage("Zeitraum bis (einschliesslich, leer = bis Ende):     "))
            return von, bis
        except ValueError as e:
            print("  %s" % e)


ANLAGEN = ("HDXU1", "HDXU2", "HDXU3", "HDXU4", "HDXU5", "HDXN1", "HDXN2")


def anlagen_namen(text):
    """'hdxu1', 'hdxu1, hdxn2', 'alle' -> Liste; sonst None (dann ist es ein Ordner)."""
    t = (text or "").strip().strip('"')
    if t.lower() == "alle":
        return list(ANLAGEN)
    names = [x.strip().upper() for x in re.split(r"[,; ]+", t) if x.strip()]
    return names if names and all(n in ANLAGEN for n in names) else None


def _programm_ausgabe():
    if AUSGABE:
        return AUSGABE
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "Auswertung")


def _ausgabe_ordner(folder):
    """<folder>\\Auswertung, wenn dort geschrieben werden darf; sonst (z. B. H:) neben dns821.py."""
    if AUSGABE:
        return AUSGABE
    out = os.path.join(folder, "Auswertung")
    if not _ist_hserver(folder):
        try:
            os.makedirs(out, exist_ok=True)
            probe = os.path.join(out, ".dns821_test")
            open(probe, "w").close()
            os.remove(probe)
            return out
        except OSError:
            pass
    out = _programm_ausgabe()
    print("Ergebnis kommt nach %s (im Datenordner darf nicht geschrieben werden)" % out)
    return out


def _ist_hserver(folder):
    """Ist `folder` der H-Server-Logordner einer Anlage (z. B. H:\\frlxhdxu1z\\usr3\\log\\hdxu1)?"""
    eq = os.path.basename(os.path.abspath(folder).rstrip("\\/")).upper()
    if eq not in ANLAGEN:
        return False
    norm = lambda p: os.path.normcase(os.path.abspath(p)).rstrip("\\/")
    return norm(folder) == norm(hserver_ordner(eq))


def _als_anlage(text):
    """Anlagenname(n) oder der H-Server-Pfad einer Anlage -> Liste der Anlagen; sonst None (Diskettenordner)."""
    t = (text or "").strip().strip('"')
    if os.path.isdir(t):
        return [os.path.basename(os.path.abspath(t).rstrip("\\/")).upper()] if _ist_hserver(t) else None
    return anlagen_namen(t)


def h_server_auswerten(names, von=None, bis=None, frage=None):
    """Nur H-Server: Logs direkt von H:, Ergebnis in Auswertung neben dns821.py."""
    outdir = _programm_ausgabe()
    print("Quelle: H-Server (%s)" % hserver_ordner(names[0]).replace(names[0].lower(), "<anlage>"))
    for eq in names:
        _h_bereich(eq, hserver_ordner(eq))
    if frage and von is None and bis is None:
        von, bis = _frage_zeitraum(frage)
    outs = []
    for eq in names:
        print("\n== %s" % eq)
        hs = hserver_ordner(eq)
        try:
            outs.append(h_auswerten(eq, hs, outdir, von, bis))
        except SystemExit as e:
            print("  uebersprungen: %s" % e.code)
    return outs


ROH_RE = re.compile(r"^(process|alarm|event|operation)\.\d+\.log$", re.I)     # 0.13.0: Rohdateien HDXU5 (Log-Ordner)
ROH_ART = {"process": "proc", "alarm": "al", "event": "ereignis", "operation": "bedienung"}


def _kopf_art(name, kopf):
    """0.13.5: Art einer Diskettendatei aus Name und Dateianfang (auch fuer Dateien in ZIPs)."""
    name = os.path.basename(name).lower()
    name = re.sub(r"^.*_(?=(process|alarm|event|operation)\.\d+\.log$)", "", name)    # ZIP-Praefix
    if re.search(r"alarm_\d+\.log$", name):        # 19.12.2026: Rohdatei HDXU1 (ALARM_1.Log)
        return "al"
    m = ROH_RE.match(name)
    if m:
        return ROH_ART[m.group(1).lower()]
    if name.startswith(EXPORT_PREFIX):
        return "export"
    k = kopf.replace("\r", "")
    if "-----< Log\\Process." in k or "LotID 1," in k or re.search(r"^>\s*\n\s*LotID,", k, re.M):
        return "proc"
    if re.search(r",(Step Start|Step Completed|Movement Completed|Process Data Notification),40[0-9a-f]{2},", k):
        return "ereignis"
    if re.search(r",(CREATE Start|Log File Save|Alarm Reset),50[0-9a-f]{2},", k):
        return "bedienung"
    if re.search(r"^\d{4}/\d\d/\d\d,\d\d:\d\d:\d\d\s*,[^,]*,[A-Z0-9]{4},(ON|OFF)", k, re.M):
        return "al"
    # 0.13.5 (Thomas 08.12.): Alarmliste HDXU5 heisst z. B. xu5-261204-al.csv und sieht so aus:
    # Dec.04.26,09:16:37:1,CSB5 chemical flow rate error,1b05,,,,,CSB5,4,,,  -> frueher nicht erkannt
    if re.search(r"^(\d{4}/\d\d/\d\d|[A-Z][a-z]{2}\.\d\d\.\d\d),\d\d:\d\d:\d\d(:\d+)?\s*,[^,]*,[0-9A-Fa-f]{4},", k, re.M):
        return "al"
    if name.startswith("proc") or name.endswith(("-proc.csv", "_proc.csv")):
        return "proc"
    if name.startswith("al") or name.endswith(("-al.csv", "_al.csv")):
        return "al"
    return None


def _csv_art(path):
    """0.9.4: CSV nach Name oder Inhalt erkennen -> 'proc', 'al', 'export', 'ereignis', 'bedienung' oder None.
    Der Name ist frei (z. B. 16-18-06-proc.csv, xu5-261204.csv), entscheidend ist der Anfang der Datei.
    0.13.0: auch die Rohdateien der Anlage (Process.01.Log, Alarm.01.Log, event.01.Log, Operation.01.Log)."""
    try:
        with open(path, "r", encoding="latin-1", errors="replace") as f:
            kopf = f.read(4000)
    except OSError:
        kopf = ""
    return _kopf_art(path, kopf)


# 0.13.5: Diese Dateien werden in Diskettenordnern und ZIPs nach Inhalt geprueft (frueher in ZIPs nur proc*/al*).
DISK_ENDUNGEN = (".csv", ".txt", ".dat")


def _disk_kandidat(name):
    low = os.path.basename(name).lower()
    if ROH_RE.match(low) or re.match(r"alarm_\d+\.log$", low):
        return True
    if re.match(r"^\d{6}\.(log|lot|al)(\.gz)?$", low):      # H-Server-Dateien
        return False
    return low.endswith(DISK_ENDUNGEN)


def diskette_inhalt(folder):
    """0.13.5: Was liegt in einem Diskettenordner (auch in ZIPs)? -> Counter der Arten, fuer die Anzeige."""
    import zipfile
    arten = Counter()
    try:
        namen = sorted(os.listdir(folder))
    except OSError:
        return arten
    for fn in namen:
        full = os.path.join(folder, fn)
        if fn.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(full) as z:
                    for info in z.infolist():
                        if info.is_dir() or not _disk_kandidat(info.filename):
                            continue
                        try:
                            with z.open(info) as f:
                                kopf = f.read(4000).decode("latin-1", "replace")
                        except Exception:
                            continue
                        art = _kopf_art(info.filename, kopf)
                        if art:
                            arten[art] += 1
            except (zipfile.BadZipFile, OSError):
                pass
        elif os.path.isfile(full) and _disk_kandidat(fn):
            art = _csv_art(full)
            if art:
                arten[art] += 1
    return arten


def _pfade(text):
    """0.9.5: Eingabe -> Liste vorhandener Pfade. Mehrere ins Fenster gezogene Dateien stehen hintereinander,
    Pfade mit Leerzeichen in Anfuehrungszeichen."""
    t = (text or "").strip()
    if not t:
        return []
    if os.path.exists(t.strip('"')):
        return [t.strip('"')]
    teile = [a or b for a, b in re.findall(r'"([^"]+)"|(\S+)', t)]
    res, rest = [], []
    for x in teile:           # unquotierte Pfade mit Leerzeichen wieder zusammensetzen
        rest.append(x)
        kand = " ".join(rest)
        if os.path.exists(kand):
            res.append(kand)
            rest = []
    return res if res and not rest else []


def _anlage_aus_pfad(path):
    """Anlagenname aus einem Ordnernamen im Pfad (z. B. ...\\hdxu2\\16-18-06-proc.csv -> HDXU2), sonst None."""
    for teil in reversed(re.split(r"[\\/]+", os.path.abspath(path))):
        if teil.upper() in ANLAGEN:
            return teil.upper()
    return None


def _geteilte_zips(folder, tmp):
    """19.12.2026: X.zip.001, .002 ... (fuer Disketten geteilt) zusammensetzen -> [(Name, Pfad)]; fertiges X.zip geht vor."""
    out, teile = [], defaultdict(dict)
    for fn in os.listdir(folder):
        m = re.match(r"(.+\.zip)\.(\d{3})$", fn, re.I)
        if m:
            teile[m[1]][int(m[2])] = os.path.join(folder, fn)
    for name, t in sorted(teile.items()):
        if os.path.exists(os.path.join(folder, name)):
            continue
        if sorted(t) != list(range(1, len(t) + 1)):
            print("  WARNUNG: von %s fehlt ein Teil (vorhanden: %s)" % (name, ", ".join("%03d" % i for i in sorted(t))))
            continue
        ziel = os.path.join(tmp, name)
        with open(ziel, "wb") as f:
            for i in sorted(t):
                with open(t[i], "rb") as q:
                    f.write(q.read())
        print("  %s aus %d Teilen zusammengesetzt" % (name, len(t)))
        out.append((name, ziel))
    return out


def ordner_auswerten(folder, von=None, bis=None, frage=None, dateien=None, eq=None):
    """Alles in einem Anlagenordner finden (auch in ZIPs) und auswerten.
    dateien: nur diese Diskettendateien (ins Fenster gezogen), folder = ihr Ordner."""
    import tempfile
    import zipfile
    folder = os.path.abspath(folder.strip().strip('"'))
    if not os.path.isdir(folder):
        raise SystemExit("Ordner nicht gefunden: %s" % folder)
    eq = eq or _anlage_aus_pfad(folder) or os.path.basename(folder.rstrip("\\/")).upper()
    if eq not in ANLAGEN and frage:
        while eq not in ANLAGEN:
            eq = frage("Welche Anlage ist das? (%s): " % ", ".join(a.lower() for a in ANLAGEN)).strip().upper()
    tmp = tempfile.mkdtemp(prefix="dns821_")
    procs, als, export, ereig = [], [], [], []
    namen = None
    if dateien:
        namen = {os.path.normcase(os.path.abspath(d)) for d in dateien}
        for d in dateien:
            if not d.lower().endswith(".zip") and _csv_art(d) is None:
                print("  HINWEIS: %s ist weder Prozesslog noch Alarmliste der Anlage, wird nicht benutzt." % os.path.basename(d))
    quellen = [(fn, os.path.join(folder, fn)) for fn in sorted(os.listdir(folder))]
    quellen += _geteilte_zips(folder, tmp) if namen is None else []
    for fn, full in quellen:
        if namen is not None and os.path.normcase(os.path.join(folder, fn)) not in namen:
            continue
        low = fn.lower()
        art = _csv_art(full) if os.path.isfile(full) and _disk_kandidat(low) else None
        if art == "proc":
            procs.append(full)
        elif art == "al":
            als.append(full)
        elif art == "export":
            export.append(full)
        elif art in ("ereignis", "bedienung"):     # 0.13.0
            ereig.append(full)
        elif low.endswith(".zip"):
            try:
                with zipfile.ZipFile(full) as z:
                    for info in z.infolist():
                        # 0.13.5: jede CSV/TXT im ZIP nach Inhalt erkennen (HDXU5: xu5-261204.csv wurde
                        # vorher uebergangen, weil der Name nicht mit proc beginnt)
                        if info.is_dir() or not _disk_kandidat(info.filename):
                            continue
                        try:
                            data = z.read(info)
                        except Exception as e:  # defektes ZIP (z. B. HDXU3): Rest trotzdem lesen
                            print("  WARNUNG: %s in %s nicht lesbar (%s)" % (info.filename, fn, e))
                            continue
                        art = _kopf_art(info.filename, data[:4000].decode("latin-1", "replace"))
                        if not art:
                            continue
                        target = os.path.join(tmp, "%s_%s" % (os.path.splitext(fn)[0], os.path.basename(info.filename)))
                        with open(target, "wb") as f:
                            f.write(data)
                        {"proc": procs, "al": als, "export": export}.get(art, ereig).append(target)
            except zipfile.BadZipFile:
                print("  WARNUNG: %s ist kein lesbares ZIP" % fn)
    logs = list(_hs_liste(folder, "log").values())
    hs_unter = None
    if not logs:   # 0.9.4: H-Server-Dateien auch in einem Unterordner (z. B. hdxu2\h-server)
        for sub in sorted(os.listdir(folder)):
            sp = os.path.join(folder, sub)
            if os.path.isdir(sp) and sub.lower() != "auswertung":
                l2 = list(_hs_liste(sp, "log").values())
                if l2:
                    logs, hs_unter = l2, sp
                    break
    if dateien:      # 0.9.5: nur eine der beiden Dateien gezogen -> die andere aus demselben Ordner dazunehmen
        for art, liste in (("proc", procs), ("al", als)):
            if not liste:
                kand = [os.path.join(folder, fn) for fn in sorted(os.listdir(folder))
                        if _disk_kandidat(fn) and _csv_art(os.path.join(folder, fn)) == art]
                if len(kand) == 1:
                    liste.append(kand[0])
                    print("  (aus demselben Ordner dazugenommen: %s)" % os.path.basename(kand[0]))
    print("Anlage:            %s" % eq)
    print("Prozesslog (proc): %s" % ("%d Dateien (%s ... %s)" % (len(procs), os.path.basename(procs[0]), os.path.basename(
        procs[-1])) if len(procs) > 5 else ", ".join(os.path.basename(p) for p in procs) or "-- keins --"))
    print("Alarme Anlage (al):%s" % (" " + ", ".join(os.path.basename(p) for p in als) if als else " -- keine --"))
    if ereig:
        print("Ereignislog Anlage:  %s" % ", ".join(os.path.basename(p) for p in ereig))
    if logs:
        hs = hs_unter or folder
        print("H-Server-Logs:     %d Tage im Ordner%s" % (len(logs), " " + os.path.basename(hs_unter) if hs_unter else ""))
    else:
        hs = hserver_ordner(eq)
        if os.path.isdir(hs):
            print("H-Server-Logs:     vom Server %s" % hs)
        else:
            print("H-Server-Logs:     keine im Ordner, %s nicht erreichbar -> ohne H-Server" % hs)
            hs = None
    if not procs:
        if not hs:
            raise SystemExit("Weder proc-*.csv noch H-Server-Logs gefunden.")
        print("Kein Prozesslog (Diskette) im Ordner -> Auswertung nur aus dem H-Server.")
        _h_bereich(eq, hs)
        if frage and von is None and bis is None:
            von, bis = _frage_zeitraum(frage)
        return [h_auswerten(eq, hs, _ausgabe_ordner(folder), von, bis)]
    print("\nLese das Prozesslog ... (grosse Dateien brauchen ein paar Minuten)")
    runs, alarms = lese_anlage(procs, als)
    anl = lese_ereignislog(ereig) if ereig else None
    loads = [r.load for r in runs if r.load]
    if not loads:
        raise SystemExit("In den Prozesslog-Dateien wurde kein Lauf gefunden (unbekanntes Format).")
    print("Prozesslog enthaelt %d Laeufe vom %s bis %s" % (
        len(runs), min(loads).strftime("%d.%m.%Y"), max(loads).strftime("%d.%m.%Y")))
    if frage and von is None and bis is None:
        von, bis = _frage_zeitraum(frage)
    if von and von.date() < min(loads).date():
        print("HINWEIS: Das Prozesslog beginnt erst am %s. Fuer frueheren Zeitraum nur Alarme/H-Server-Daten,"
              " keine Schritte/Weiterfahrversuche." % min(loads).strftime("%d.%m.%Y"))
    von = von or dt.datetime.combine(min(loads).date(), dt.time())
    bis = (bis or dt.datetime.combine(max(loads).date(), dt.time())) + dt.timedelta(days=1)  # bis einschliesslich
    if bis <= von:
        raise SystemExit("Zeitraum leer: bis liegt vor von.")
    tage = (bis - von).days
    print("\nWerte %s bis %s aus (%d Tage)%s ..." % (von.strftime("%d.%m.%Y"), (bis - dt.timedelta(days=1)).strftime(
        "%d.%m.%Y"), tage, ", H-Server-Logs vom Netz koennen dauern" if hs and not logs and tage > 31 else ""))
    ev, off, diffs, events = verknuepfen(eq, runs, alarms, hs, von, bis, anl)
    if hs:
        hd = sorted({e[0].date() for e in ev})
        print("H-Server: %d Tage gelesen%s" % (len(hd), " (%s bis %s)" % (
            hd[0].strftime("%d.%m.%Y"), hd[-1].strftime("%d.%m.%Y")) if hd else ""))
    outdir = _ausgabe_ordner(folder)
    os.makedirs(outdir, exist_ok=True)
    out = _freier_name(os.path.join(outdir, "%s_%s-%s.xlsx" % (
        eq, von.strftime("%y%m%d"), (bis - dt.timedelta(days=1)).strftime("%y%m%d"))))
    if export:
        print("Vollexport der Anlage:  %d Dateien (Trace, Temperatur, Ereignisse)" % len(export))
    nachl = nachlieferung_disk(eq, runs, als, hs, von, bis, off, export) if nachlieferung_noetig(eq) else None
    write_xlsx(out, eq, runs, alarms, off, diffs, ev, (von, bis), events, hs, export, anl, nachl)
    outs = [out]
    sel = [r for r in runs if r.load and von <= r.load < bis]
    nst = sum(1 for e in events if e.follow and (e.runs or e.pause) and von <= e.start < bis)
    print("\n%d Laeufe im Zeitraum, %d Stoerungen mit Unterbrechung" % (len(sel), nst))
    if ev:
        print("Uhrzeit-Versatz H-Server minus Anlage: %d s (%d Alarme abgeglichen)" % (off, len(diffs)))
    print("\nErgebnis:")
    for o in outs:
        print("  " + o)
    if nachl is not None:
        nachlieferung_melden(out, nachl)
    return outs


# ================================================================ Nur H-Server (Ebene 1, ohne Diskette)
# Thomas 07.10.2026: Auswertung moeglichst nur vom H-Server, Diskette nur als Ausweichloesung.
# .log: Batch-Zeilen (Rezept, Start, Nass Start/Ende, "process interrupt error reported"), TOOL ALARM,
#       Pause/Weiterfahrt (process state), SMS-Status, Holds, Entladen.
# .lot: neue Runs, Rezept, Logout-Daten (S-BATHID = Haelfte O1/C1 bzw. O2/C2), Beckenstatus alle 2 min.

class HRun:
    def __init__(self, key, lots, t):
        self.key, self.lots, self.select = key, lots, t
        self.recipe = self.start = self.wet_start = self.wet_end = None
        self.interrupt = False
        self.received, self.unload = {}, {}
        self.bath = self.stime = None
        self.events, self.held, self.alarms = [], [], []
        self.ohne_host = None       # 0.13.4: str (Spec-Rezept, evtl. "") = Batch ohne Rezeptauswahl vom Host
        self.engineering = False    # 0.15.0: Engineering-Lauf (E_<Los>), am H-Server ohne Statuspruefung gestartet
        self.unprocessed = None     # 0.15.0: Zeit "Batch unprocessed"

    @property
    def nr(self):
        return None

    @property
    def end(self):
        return max(self.unload.values()) if self.unload else self.wet_end

    def half(self):
        return self.bath[-1] if self.bath and self.bath[-1] in "12" else None


class HAlarm:
    def __init__(self, t, code, text):
        self.on, self.code, self.text = t, code, text
        self.off = None
        self.event = None
        m = re.match(r"(POS\d)", text)
        self.unit = POS.get(m[1]) if m else None
        m = re.match(r"[A-Z]{3}(\d)", text)
        self.half = None
        if self.unit:
            self.half = "1" if self.unit in ("ONB1", "CHB1") else "2" if self.unit in ("ONB2", "CHB2") else None
        elif re.match(r"CSB[1-6] ", text):          # CSB = Chemie-Versorgung des Beckens POSn
            self.unit = POS.get("POS" + text[3])
            self.half = {"3": "1", "4": "1", "5": "2", "6": "2"}.get(text[3])


# 0.13.2 (Thomas 01.12., Lessons Learned "Lot 2x gefahren" 2013: Los am selben Logpunkt nach 50 min noch einmal
# gefahren): ein Los, das an DERSELBEN Stelle im Ablauf (Logpunkt + Opn aus "...logpt NNNN, opn NNNN" bzw.
# "logpt:NNNN opn:NNNN") ein zweites Mal nass prozessiert wird, ist zweimal gefahren. Andere Logpunkte = normaler
# naechster Arbeitsgang. Monitor-/Testlose laufen tage-weise immer wieder am selben Logpunkt -> nur innerhalb von
# ZWEIMAL_STUNDEN werten, und nur bei gleichem Rezept (Monitorlose wechseln das Rezept, HDXU2 18.10.2026).
ZWEIMAL_STUNDEN = 24


def zweimal_gefahren(runs, logpts):
    """Setzt r.zweimal = ["Los X schon am ... (Logpunkt L/Opn O, Rezept R)", ...] am zweiten Lauf."""
    lp = defaultdict(list)
    for t, los, l, o in logpts:
        lp[los].append((t, l, o))
    fertig = defaultdict(list)
    for r in sorted(runs, key=lambda r: r.select):
        r.zweimal = []
        if not r.wet_start:
            continue
        for los in r.lots:
            k = [x for x in lp.get(los, ()) if r.select - dt.timedelta(hours=2) <= x[0] <= r.wet_start + dt.timedelta(minutes=1)]
            key = (k[-1][1], k[-1][2]) if k else None
            for r0, key0 in fertig[los]:
                if r.select - r0.select > dt.timedelta(hours=ZWEIMAL_STUNDEN):
                    continue
                if r0.recipe != r.recipe:   # Monitorlose (z. B. MTCHB2PT10 -> MTONB1PT, Opn 8800) wechseln Rezept
                    continue
                if key == key0:             # gleicher Logpunkt/Opn, oder beide ohne Logpunkt
                    r.zweimal.append("%s schon am %s gefahren (%s, Rezept %s)" % (
                        los, r0.wet_start.strftime("%d.%m. %H:%M"),
                        "Logpunkt %s/Opn %s" % key if key else "ohne Logpunkt", r0.recipe))
                    break
            fertig[los].append((r, key))


def _hs_dateien(folder, ext, days):
    for tag, fn in sorted(_hs_liste(folder, ext).items()):
        day = dt.datetime.strptime(tag, "%y%m%d")
        if days is None or day.date() in days:
            yield day, os.path.join(folder, fn)


def read_h_full(folder, eq, days=None, melde=None):
    runs, open_ = [], {}           # open_: key -> letzter HRun
    alarms, open_al = [], {}
    states, sms, holds, baths, logouts, newruns = [], [], [], [], [], []
    received = {}
    logpts = []                    # 0.13.2: (Zeit, Los, Logpunkt, Opn)
    spec_rezept = {}               # 0.13.4: Los -> Rezept laut Spec (eingerueckte Zeile "Recipe: X, Priority")
    lotfehler = []                 # 0.13.2: (Zeit, Lose, Text) Logout fehlgeschlagen / ppselect abgelehnt
    alev = []                      # 0.10.1: (Zeit, Code, gesetzt, Text) aus .log und .al, danach zeitlich gepaart
    n = 0
    for day, path in _hs_dateien(folder, "log", days):
        n += 1
        if melde and n % 10 == 0:
            melde("  H-Server: %d Tage gelesen (%s)" % (n, day.strftime("%d.%m.%Y")))
        last = day
        with _hs_open(path) as f:
            for line in f:
                mt = re.match(r"(\d\d):(\d\d):(\d\d): (.*)", line)
                if not mt:
                    ms = re.match(r"\s+(\d{6,8}): Recipe: ([^,\s]+)", line)     # 0.13.4: Rezept laut Spec
                    if ms:
                        spec_rezept[ms[1]] = ms[2]
                    continue
                t = day + dt.timedelta(hours=int(mt[1]), minutes=int(mt[2]), seconds=int(mt[3]))
                if t < last - dt.timedelta(hours=1):     # Tageswechsel innerhalb der Datei
                    t += dt.timedelta(days=1)
                last = t
                txt = mt[4]
                m = re.match(r"TOOL ALARM: alid=(\d+), alcd=(\d+), altx='(.*)'", txt)
                if m:
                    alev.append((t, _al_code(int(m[1])), m[2].startswith("8"), m[3].strip()))
                    continue
                m = re.match(r"(E_)?(\d{6,8}(?:-\d{6,8})*): (.*)", txt)
                if m:
                    eng, key, msg = bool(m[1]), m[2], m[3]      # 0.15.0: E_<Los> = Engineering-Lauf
                    ml = re.search(r"logpt:?\s*(\d+),? opn:?\s*(\d+)", msg)     # 0.13.2: Logpunkt je Los
                    if ml and "-" not in key:
                        logpts.append((t, key, ml[1], ml[2]))
                    r = open_.get(key)
                    m2 = re.match(r"Selecting recipe (\S+)", msg)
                    if m2 or msg.startswith("Batch process started"):
                        if r is None or r.wet_start or (m2 and r.recipe):
                            r = HRun(key, key.split("-"), t)
                            r.received = {l: received.get(l) for l in r.lots}
                            open_[key] = r
                            runs.append(r)
                        if m2:
                            r.recipe = m2[1]
                        else:
                            r.start = t
                        r.engineering = r.engineering or eng
                        continue
                    if r is None and (msg.startswith("Batch status=UNPROCESSED")
                                      or msg.startswith("Batch processing started")):
                        # 0.13.4 (Thomas 01.12.): Batch ohne Rezeptauswahl vom Host (kein "Selecting recipe",
                        # vermutlich an der Anlage gestartet: Quali, Testlauf?) -> trotzdem als Lauf zeigen
                        r = HRun(key, key.split("-"), t)
                        r.received = {l: received.get(l) for l in r.lots}
                        r.ohne_host = ", ".join(dict.fromkeys(spec_rezept[l] for l in r.lots if l in spec_rezept))
                        open_[key] = r
                        runs.append(r)
                        if msg.startswith("Batch processing started"):
                            r.wet_start = t
                        continue
                    if r is None and "Command runLogout failed" in msg:     # 0.13.2: Batch ohne Rezeptauswahl
                        lotfehler.append((t, key.split("-"), "Logout fehlgeschlagen (runLogout failed)"))
                        continue
                    if r is None:
                        if msg.startswith("Lot successfully put on hold"):
                            holds.append((t, key))
                        continue
                    if msg.startswith("Batch processing started"):
                        r.wet_start = r.wet_start or t
                    elif msg.startswith("Batch processing completed"):
                        r.wet_end = t
                    elif "Command runLogout failed" in msg:       # 0.13.2: Los nicht ausgeloggt
                        lotfehler.append((t, r.lots, "Logout fehlgeschlagen (runLogout failed)"))
                    elif "process interrupt error reported" in msg:
                        r.interrupt = True
                    elif msg.startswith("Batch unprocessed"):     # 0.15.0 (HDXU1 E_6326463 10.12.2026)
                        r.unprocessed = r.unprocessed or t
                    elif msg.startswith("Lot successfully put on hold"):
                        holds.append((t, key))
                    continue
                m = re.search(r"-S\d: Received lot number (\d+)", txt) or re.match(r"GARVXU\d: GARVXU\d (\d+)", txt)
                if m:
                    received[m[1]] = t
                    continue
                m = re.search(r"Lot (\d+) unloaded into pod", txt)
                if m:
                    for r in reversed(runs):
                        if m[1] in r.lots and m[1] not in r.unload:
                            r.unload[m[1]] = t
                            break
                    continue
                m = re.search(r"process state changed to (\d\d) - (\S+)", txt)
                if m:
                    states.append((t, m[2]))
                    continue
                m = re.match(r"(\S+): SMS state changed to (\S+), type (\w+)", txt)
                if m:   # Anlage selbst (HDXU1) oder Kammer (HDXU1-C2)
                    sms.append((t, m[2], m[3], m[1]))
                    continue
                if "CEID=5101 - Process complete" in txt:
                    states.append((t, "PROCESS-COMPLETE"))
    for day, path in _hs_dateien(folder, "lot", days):
        cur = None
        with _hs_open(path) as f:
            for line in f:
                mt = re.match(r"(\d\d):(\d\d):(\d\d) (.*)", line)
                if not mt:
                    continue
                t = day + dt.timedelta(hours=int(mt[1]), minutes=int(mt[2]), seconds=int(mt[3]))
                txt = mt[4]
                m = re.match(r"\s*([A-Z]{2,4}\d?)\s+(-?\d+\.\d)\s.*?\s(Ready|Executing|Setup|Idle|\w+)\s*$", txt)
                if m and m[1] != "Bath":
                    if cur is None or cur[0] != t:
                        cur = (t, {})
                        baths.append(cur)
                    cur[1][m[1]] = (m[3], float(m[2]))
                    continue
                m = re.search(r"Lots fuer neuen Run:\s+(.*)", txt)
                if m:
                    newruns.append([t, re.findall(r"lot\.\d=(\d+)", m[1]), None, None])
                    continue
                m = re.search(r"Process Program Selected eq=\S+ program=(\S+)", txt)
                if m and newruns and newruns[-1][2] is None:
                    newruns[-1][2] = m[1]
                    continue
                m = re.match(r"\s*lot\.1=(\d+)", txt)
                if m:
                    for nr in reversed(newruns[-4:]):
                        if nr[1] and nr[1][0] == m[1] and nr[3] is None:
                            nr[3] = t
                            break
                    continue
                m = re.match(r"error: ppselect command failure\s+comment:\s*(.*)", txt)
                if m and newruns:       # 0.13.2: Rezeptauswahl vom Host abgelehnt (z. B. CVS-Version)
                    lotfehler.append((t, newruns[-1][1] or ["Pilot"], "PP-Select abgelehnt: " + m[1].strip()[:120]))
                    continue
                m = re.match(r"Logout data for lot (\d+)(?: and lot (\d+))?", txt)
                if m:
                    logouts.append([t, [x for x in m.groups() if x], None, None, None])
                    continue
                m = re.search(r"S-RECIPE=(\S+).*?S-TIME1=(\S*).*S-BATHID=(\S+)", txt)
                if m and logouts and logouts[-1][2] is None:
                    logouts[-1][2:] = [m[1], m[2], m[3]]
    alev += _al_nachtrag(folder, days, [(t, c, g) for t, c, g, _ in alev])     # 0.10.1: .al dazu
    alev.sort(key=lambda e: e[0])
    for t, code, gesetzt, text in alev:
        if gesetzt:
            a = HAlarm(t, code, text)
            alarms.append(a)
            open_al[code] = a
        elif code in open_al:
            open_al.pop(code).off = t
    if not runs and newruns:        # HDXU3: keine Batch-Zeilen im .log -> Runs aus .lot
        for t, lots, rec, start in newruns:
            r = HRun("-".join(lots), lots, t)
            r.recipe, r.start, r.wet_start = rec, t, start
            r.received = {l: received.get(l) for l in lots}
            if not any(r.received.values()):     # 0.9.2: kein Barcode -> Zeit "Lots fuer neuen Run"
                r.received = {l: t for l in lots}
                r.ohne_barcode = True
            runs.append(r)
    for t, lots, rec, stime, bath in logouts:
        cand = [r for r in runs if set(lots) <= set(r.lots) and r.select <= t]
        if cand:
            r = max(cand, key=lambda r: r.select)
            r.bath = bath.split("-")[-1] if bath else None
            r.stime = stime
            if r.wet_end is None and r.wet_start:        # HDXU3: Logout = Prozess fertig
                r.wet_end = t
    alarms.sort(key=lambda a: a.on)
    zweimal_gefahren(runs, logpts)          # 0.13.2
    for r in runs:
        if r.ohne_host == "":               # 0.13.4: Spec kam erst nach dem Batch-Anlegen
            r.ohne_host = ", ".join(dict.fromkeys(spec_rezept[l] for l in r.lots if l in spec_rezept))
    lotfehler_alle = []
    for r in runs:
        r.lotfehler = []
    for t, lots, text in lotfehler:
        cand = [r for r in runs if set(lots) & set(r.lots) and t - dt.timedelta(hours=12) <= r.select
                <= t + dt.timedelta(minutes=5)]
        r = max(cand, key=lambda r: r.select) if cand else None
        if r:
            r.lotfehler.append("%s %s" % (t.strftime("%d.%m. %H:%M"), text))
        lotfehler_alle.append((t, lots, text, " / ".join(r.lots) if r else None))
    return dict(runs=runs, alarms=alarms, states=states, sms=sms, holds=holds, baths=baths, days=n, dir=folder,
                logpts=logpts, lotfehler=lotfehler_alle)


def _pausen(states):
    out, cur = [], None
    for t, s in states:
        if s.startswith("PAUSE"):
            cur = cur or t
        elif cur is not None:
            out.append((cur, t, s))
            cur = None
    if cur is not None:
        out.append((cur, None, None))
    return out


def _sms_stillstand(sms):
    """SMS-Zustand der Anlage (nicht Kammer) vom Typ UP (z. B. ZM11) bis zum naechsten anderen Zustand.
    Ersatz fuer die Pause, wenn die Anlage keinen Prozesszustand PAUSE meldet (z. B. HDXU5)."""
    out, cur = [], None
    for t, s, ty, w in sms:
        if "-" in w:
            continue
        if ty == "UP":
            if cur is None:
                cur = (t, s)
        elif cur is not None:
            out.append((cur[0], t, "SMS %s bis %s" % (cur[1], s)))
            cur = None
    if cur is not None:
        out.append((cur[0], None, "SMS %s" % cur[1]))
    return out


def _bad_bei(baths, t):
    lo, hi = 0, len(baths)
    while lo < hi:
        mid = (lo + hi) // 2
        if baths[mid][0] <= t:
            lo = mid + 1
        else:
            hi = mid
    return baths[lo - 1] if lo else None


class HEvent:
    def __init__(self, nr, alarms):
        self.nr, self.alarms = nr, alarms
        self.start = alarms[0].on if alarms else None
        offs = [a.off for a in alarms if a.off]
        self.off = max(offs) if offs else None
        self.follow = [a for a in alarms if any(k in a.text for k in FOLGE)]
        rest = [a for a in alarms if a not in self.follow]
        # FabView-Code 5 = Hinweis/Ueberbrueckung (z. B. cover interlock defeated, SMIF): nur Ursache, wenn sonst nichts
        self.hints = [a for a in rest if alarm_info(a.code)[1] == 5] if any(alarm_info(a.code)[1] != 5 for a in rest) else []
        self.causes = [a for a in rest if a not in self.hints]
        self.pause = None
        self.main = []
        self.others = []
        self.holds = []
        self.wie = None
        self.within = None
        self.resume = None


def h_ereignisse(h, gap=120, min_wait=10):
    runs, alarms = h["runs"], h["alarms"]
    groups = []
    for a in alarms:
        if groups and (a.on - groups[-1][-1].on).total_seconds() <= gap:
            groups[-1].append(a)
        else:
            groups.append([a])
    pausen = _pausen(h["states"])
    # SMS-Stillstaende nur, wo keine Prozess-Pause dieselbe Zeit abdeckt
    for p in _sms_stillstand(h["sms"]):
        if not any(q[0] <= p[0] <= (q[1] or p[0]) or p[0] <= q[0] <= (p[1] or q[0]) for q in pausen):
            pausen.append(p)
    pausen.sort(key=lambda p: p[0])
    events = [HEvent(i + 1, g) for i, g in enumerate(groups)]
    used = {}
    for e in events:
        for a in e.alarms:
            a.event = e
        for i, p in enumerate(pausen):
            if p[0] - dt.timedelta(minutes=1) <= e.start <= (p[1] or p[0] + dt.timedelta(days=9)) \
                    or e.start <= p[0] <= e.start + dt.timedelta(minutes=3):
                if i in used:       # gleicher Stillstand wie eine fruehere Stoerung
                    e.within = used[i]
                else:
                    e.pause = p
                    used[i] = e
                break
    # Stillstand ohne Alarm am H-Server (z. B. HDXU4, alte Software)
    for i, p in enumerate(pausen):
        if i not in used and p[1] and (p[1] - p[0]).total_seconds() >= 600:
            e = HEvent(0, [])
            e.start, e.pause = p[0], p
            events.append(e)
    events.sort(key=lambda e: e.start)
    for i, e in enumerate(events):
        e.nr = i + 1
    holds = h["holds"]
    for e in events:
        e.holds = sorted({lot for t, key in holds for lot in key.split("-")
                          if -10 <= (t - e.start).total_seconds() <= 300})
        aktiv = [r for r in runs if r.wet_start and r.wet_start <= e.start and (r.wet_end or e.start) >= e.start]
        geladen = [r for r in runs if (r.start or r.select) <= e.start and (r.end or r.wet_end or e.start) > e.start]
        if e.follow:
            half = {a.half for a in e.alarms if a.half}
            c = [r for r in aktiv if r.interrupt]
            if len(c) > 1 and half:
                c = [r for r in c if r.half() in half] or c
            if c:
                e.main, e.wie = c[:1], "Abbruch-Warnung am Laufende"
            else:
                c = [r for r in aktiv if half and r.half() in half]
                if len(c) == 1:
                    e.main, e.wie = c, "Becken-Haelfte (S-BATHID)"
                elif len(aktiv) == 1:
                    e.main, e.wie = aktiv, "einziger Lauf im Prozess"
                elif aktiv:
                    e.wie = "%d Laeufe im Prozess, nicht eindeutig" % len(aktiv)
        elif aktiv and e.alarms:
            e.wie = "kein Abbruch"
        for r in e.main:
            r.events.append(e)
        for a in e.alarms:
            for r in e.main:
                r.alarms.append(a)
        # Weiterfahrt: Ende der Pause; ohne Prozesszustand im Log (HDXU3) Alarm aus
        e.resume = e.pause[1] if e.pause else (max(a.off for a in e.follow if a.off) if any(a.off for a in e.follow) else None)
        if e.within or not (e.follow or (e.pause and e.pause[1] and (e.pause[1] - e.pause[0]).total_seconds() >= 600)):
            continue
        resume = e.resume
        for r in geladen:
            if r in e.main:
                continue
            if r.wet_start and r.wet_start <= e.start:
                art = "im Prozess angehalten"
                wait = (min(resume, r.wet_end or resume) - e.start).total_seconds() / 60 if resume else None
            else:
                art = "Start zurueckgehalten"
                wait = (r.wet_start - e.start).total_seconds() / 60 if r.wet_start else None
            if wait is None or wait < min_wait:
                continue
            r.held.append((e, art, wait))
            e.others.append(r)
    # uebliche Nasszeit je Rezept (Laeufe ohne Stoerung)
    norm = defaultdict(list)
    for r in runs:
        if r.wet_start and r.wet_end and not r.events and not r.held and not r.interrupt:
            norm[r.recipe].append((r.wet_end - r.wet_start).total_seconds() / 60)
    h["norm"] = {k: statistics.median(v) for k, v in norm.items()}
    h["events"] = events
    return events


def _hm(t):
    return t.strftime("%d.%m. %H:%M") if t else "?"


def h_versuche(r, norm):
    """Weiterfahrversuche aus H-Server-Sicht: jede Unterbrechung mit Stillstand und Weiterfahrt."""
    ab = sorted((e for e in r.events if e.follow), key=lambda e: e.start)
    txt = []
    for i, e in enumerate(ab, 1):
        cause = ", ".join(dict.fromkeys(a.text for a in e.causes)) or "ohne Ursache-Alarm"
        if e.resume:
            txt.append("%d. Abbruch %s (%s), weitergefahren %s%s nach %d min" % (
                i, _hm(e.start), cause, "" if e.pause else "ca. (Alarm aus) ", _hm(e.resume),
                (e.resume - e.start).total_seconds() / 60))
        else:
            txt.append("%d. Abbruch %s (%s), Weiterfahrt nicht im Log" % (i, _hm(e.start), cause))
    erg = None
    if ab or r.interrupt:
        if r.wet_end:
            stand = sum(((min(e.resume, r.wet_end) - e.start).total_seconds() / 60
                         for e in ab if e.resume), 0)
            netto = (r.wet_end - r.wet_start).total_seconds() / 60 - stand if r.wet_start else None
            u = norm.get(r.recipe)
            erg = "fertig %s" % _hm(r.wet_end)
            if netto is not None and u:
                erg += ", Nasszeit ohne Stillstand %d min (ueblich %d min)" % (netto, u)
                if netto < 0.8 * u:
                    erg += " - kuerzer: Rezept evtl. nicht zu Ende (nur gespuelt/getrocknet?)"
                elif netto > 1.2 * u:
                    erg += " - laenger: Schritte vermutlich wiederholt"
        else:
            erg = "kein Prozessende im Log"
    return txt, erg


def write_h_xlsx(out, eq, h, von, bis, nachl=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    bold = Font(bold=True)
    orange = PatternFill("solid", fgColor="FFD8A8")

    def sheet(ws, head, rows, widths=None, mark=None):
        if len(rows) > EXCEL_MAX:
            import csv
            path = _freier_name("%s_%s.csv" % (os.path.splitext(out)[0], ws.title))
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(head)
                for row in rows:
                    w.writerow(["" if v is None else v.strftime("%d.%m.%Y %H:%M:%S") if isinstance(v, dt.datetime)
                                else str(v).replace(".", ",") if isinstance(v, float) else v for v in row])
            ws.append(["Zu viele Zeilen fuer Excel (%d). Daten stehen in:" % len(rows)])
            ws.append([path])
            return
        ws.append(head)
        for c in ws[1]:
            c.font = bold
        for row in rows:
            ws.append(row)
            if mark and mark(row):
                for c in ws[ws.max_row]:
                    c.fill = orange
        ws.freeze_panes = "A2"
        for i, hd in enumerate(head, 1):
            ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(hd, max(10, min(40, len(hd) + 2)))
        ws.auto_filter.ref = ws.dimensions
        for row in ws.iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, dt.datetime):
                    c.number_format = "DD.MM.YY hh:mm:ss"

    inp = lambda t: t is not None and von <= t < bis
    runs = sorted((r for r in h["runs"] if inp(r.start or r.select)), key=lambda r: r.start or r.select)
    events = [e for e in h["events"] if inp(e.start)]
    norm = h["norm"]
    mins = lambda a, b: round((b - a).total_seconds() / 60, 1) if a and b else None

    ws = wb.active
    ws.title = "Stoerungen"
    rows = []
    for e in events:
        m = e.main[0] if e.main else None
        vs, erg = h_versuche(m, norm) if m else ([], None)
        nth = sorted((x for x in m.events if x.follow), key=lambda x: x.start).index(e) + 1 if m and e.follow else None
        bad = _bad_bei(h["baths"], e.start)
        units = {a.unit for a in e.alarms if a.unit}
        bst = "; ".join("%s %s %.1f" % (k, v[0], v[1]) for k, v in sorted(bad[1].items())
                        if not units or k in units) if bad else None
        oth = "; ".join("%s (%s): %s, ca. %d min" % (" / ".join(r.lots), r.recipe, art, w)
                        for r in e.others for ee, art, w in r.held if ee is e)
        rows.append([e.nr, e.start, e.off, e.pause[0] if e.pause else None, e.resume,
                     mins(e.pause[0] if e.pause else e.start, e.resume), e.pause[2] if e.pause else None,
                     "; ".join("%s %s" % (a.code, a.text) for a in e.causes) or (None if e.alarms else "(kein Alarm am H-Server)"),
                     "; ".join("%s %s" % (a.code, a.text) for a in e.follow) or None,
                     ", ".join(dict.fromkeys(kategorie(a.text) for a in e.causes)) or None,
                     "; ".join("%s %s" % (a.code, a.text) for a in e.hints) or None,
                     ", ".join(sorted(units)) or None,
                     " / ".join(m.lots) if m else None, m.recipe if m else None,
                     m.bath if m else None, e.wie or ("im Stillstand von Stoerung %d" % e.within.nr if e.within else None), nth, "; ".join(vs) or None, erg,
                     ", ".join(e.holds) or None, oth or None, bst])
    sheet(ws, ["Nr", "Beginn", "Alarm aus", "Pause ab", "Weiterfahrt", "Stillstand min", "danach Zustand",
               "Ursache (Alarm)", "Folge (Alarm)", "Kategorie (Abbruchformular)", "Hinweis (Alarm)", "Becken",
               "Lose (abgebrochen)", "Rezept", "Haelfte",
               "Zuordnung", "Abbruch Nr", "Weiterfahrversuche", "Ergebnis", "Lose auf Hold",
               "Mitbetroffene Laeufe", "Beckenstatus (.lot)"], rows,
          {"Beginn": 18, "Alarm aus": 18, "Pause ab": 18, "Weiterfahrt": 18, "Ursache (Alarm)": 40,
           "Folge (Alarm)": 34, "Lose (abgebrochen)": 18, "Zuordnung": 26, "Weiterfahrversuche": 80,
           "Ergebnis": 60, "Lose auf Hold": 30, "Mitbetroffene Laeufe": 80, "Beckenstatus (.lot)": 40},
          mark=lambda row: row[8])

    ws = wb.create_sheet("Laeufe")
    rows = []
    for r in runs:
        vs, erg = h_versuche(r, norm)
        nass = mins(r.wet_start, r.wet_end)
        held = "; ".join("Stoerung %d (%s): %s, ca. %d min" % (
            e.nr, ("Lauf " + " / ".join(e.main[0].lots)) if e.main else
            ", ".join(dict.fromkeys(a.text for a in e.alarms)) or "Stillstand ohne Alarm", art, w) for e, art, w in r.held)
        stand = sum(w for e, art, w in r.held if art == "im Prozess angehalten") + sum(
            (min(e.resume, r.wet_end) - e.start).total_seconds() / 60 for e in r.events
            if e.follow and e.resume and r.wet_end)
        netto = nass - stand if nass else None
        rec = [t for t in r.received.values() if t]
        rec = min(rec) if rec else None
        if rec and getattr(r, "ohne_barcode", False):
            rec = rec.strftime("%d.%m.%y %H:%M:%S") + " (ohne Barcode)"
        rows.append([" / ".join(r.lots), r.recipe, rec, r.start, r.wet_start, r.wet_end,
                     r.end, mins(r.start, r.end), nass, round(norm[r.recipe], 1) if r.recipe in norm else None,
                     r.bath, "ja" if r.interrupt else None,
                     ", ".join(str(e.nr) for e in r.events) or None, len(r.alarms) or None,
                     "; ".join("%s %s %s" % (a.on.strftime("%H:%M"), a.code, a.text) for a in r.alarms) or None,
                     "; ".join(vs) or None, erg, held or None,
                     "ja" if netto and r.recipe in norm and netto > 1.2 * norm[r.recipe] + 10 else None,
                     ", ".join(x for x, ok in (
                         ("Abbruch", r.interrupt or any(e.follow for e in r.events)),
                         ("Alarm", bool(r.alarms)),
                         ("Nasszeit kuerzer", bool(netto and r.recipe in norm and netto < 0.8 * norm[r.recipe] - 5)),
                         ("Nasszeit laenger", bool(netto and r.recipe in norm and netto > 1.2 * norm[r.recipe] + 10)),
                         ("Los zweimal gefahren", bool(getattr(r, "zweimal", None))),
                         ("Logout/PP-Select Fehler", bool(getattr(r, "lotfehler", None))))
                         if ok) or None,
                     "; ".join(getattr(r, "zweimal", None) or ()) or None,
                     "; ".join(getattr(r, "lotfehler", None) or ()) or None,
                     ("ohne Host (an der Anlage gestartet?)" + (", Spec-Rezept " + r.ohne_host if r.ohne_host else ""))
                     if getattr(r, "ohne_host", None) is not None else
                     ("Engineering-Lauf" + (", H-Server: nur 'Batch unprocessed'" if r.unprocessed and not r.wet_end
                                            else "")) if r.engineering else "Host"])
    nprob = sum(1 for row in rows if row[19])
    nzwei = sum(1 for row in rows if row[20])
    nlogf = sum(1 for row in rows if row[21])
    nohne = sum(1 for row in rows if row[22].startswith("ohne Host"))
    neng = sum(1 for row in rows if row[22].startswith("Engineering"))
    sheet(ws, ["Lose", "Rezept", "Los empfangen", "Batch Start", "Nass Start", "Nass Ende", "Entladen",
               "Lauf min", "Nass min", "Nass ueblich min", "Haelfte", "Abbruch-Warnung", "Stoerung Nr",
               "Alarme", "Alarmtexte", "Weiterfahrversuche", "Ergebnis", "Angehalten durch Abbruch",
               "Nass deutlich laenger", "Problemlot", "Zweimal gefahren", "Logout/PP-Select Fehler",
               "Rezeptauswahl"], rows,
          {"Zweimal gefahren": 60, "Logout/PP-Select Fehler": 60, "Lose": 18, "Los empfangen": 18, "Batch Start": 18, "Nass Start": 18, "Nass Ende": 18, "Entladen": 18,
           "Alarmtexte": 60, "Weiterfahrversuche": 80, "Ergebnis": 60, "Angehalten durch Abbruch": 70},
          mark=lambda row: row[11] or row[12] or row[17] or row[18] or row[19] or row[22] != "Host")

    lf = [x for x in h.get("lotfehler", ()) if inp(x[0])]      # 0.13.2
    if lf:
        ws = wb.create_sheet("Logout-Fehler")
        sheet(ws, ["Zeit", "Lose", "Meldung", "Lauf"], [[t, " / ".join(l), x, r] for t, l, x, r in lf],
              {"Zeit": 18, "Lose": 18, "Meldung": 90, "Lauf": 18})

    ws = wb.create_sheet("Alarme")
    rows = []
    for a in h["alarms"]:
        if not inp(a.on):
            continue
        e = a.event
        m = e.main[0] if e and e.main else None
        rolle = None
        if e:
            rolle = "Folge" if a in e.follow else "Hinweis" if a in e.hints else "Ursache"
        rows.append([e.nr if e else None, rolle, a.on, a.off,
                     mins(a.on, a.off), a.code, a.text, alarm_info(a.code)[1], kategorie(a.text), a.unit,
                     " / ".join(m.lots) if m else None, m.recipe if m else None])
    sheet(ws, ["Stoerung Nr", "Rolle", "Alarm ein", "Alarm aus", "Dauer min", "Code", "Text", "FabView-Code",
               "Kategorie (Abbruchformular)", "Becken", "Lauf Lose", "Lauf Rezept"], rows,
          {"Alarm ein": 18, "Alarm aus": 18, "Text": 42, "Lauf Lose": 18, "Kategorie (Abbruchformular)": 24})

    ws = wb.create_sheet("Zustaende")
    rows = [[t, "Prozess", s, None] for t, s in h["states"] if inp(t)] + \
           [[t, "SMS" + (" " + w.split("-", 1)[1] if "-" in w else ""), s, ty] for t, s, ty, w in h["sms"] if inp(t)]
    rows.sort(key=lambda x: x[0])
    sheet(ws, ["Zeit", "Art", "Zustand", "Typ"], rows, {"Zeit": 18})

    ws = wb.create_sheet("Uebersicht", 0)
    ab = [e for e in events if e.follow]
    for row in [("Anlage", eq), ("Quelle", "nur H-Server (.log/.lot), keine Diskettendaten"),
                ("Zeitraum", "%s bis %s" % (von.date(), (bis - dt.timedelta(days=1)).date())),
                ("H-Server-Tage gelesen", h["days"]),
                ("Laeufe", len(runs)),
                ("  davon mit Abbruch-Warnung", sum(1 for r in runs if r.interrupt)),
                ("  davon durch Abbruch angehalten", sum(1 for r in runs if r.held)),
                ("  Problemlots (Spalte Problemlot im Blatt Laeufe)", nprob),
                ("  davon Los zweimal gefahren (gleicher Logpunkt, %d h)" % ZWEIMAL_STUNDEN,
                 nzwei),
                ("  davon ohne Rezeptauswahl vom Host (Spalte Rezeptauswahl)", nohne),
                ("  davon Engineering-Laeufe (E_<Los>, Spalte Rezeptauswahl)", neng),
                ("Logout fehlgeschlagen / PP-Select abgelehnt (Blatt Logout-Fehler)",
                 "%d (davon %d keinem Lauf zuzuordnen, z. B. Batch ohne Rezeptauswahl vom Host)" % (
                     sum(1 for x in h.get("lotfehler", ()) if inp(x[0])),
                     sum(1 for x in h.get("lotfehler", ()) if inp(x[0]) and not x[3]))),
                ("Alarme (H-Server)", sum(1 for a in h["alarms"] if inp(a.on))),
                ("Stoerungen", len(events)),
                ("  davon Prozessabbruch (processing interrupt)", len(ab)),
                ("  davon Lauf zugeordnet", sum(1 for e in ab if e.main)),
                ("  Stillstand ohne Alarm am H-Server", sum(1 for e in events if not e.alarms)),
                ("", ""),
                ("Nicht im H-Server", "In welchem Flow-Schritt abgebrochen wurde und welcher Schritt wiederholt"
                                      " wurde, steht nur im Prozesslog der Anlage (Diskette)."),
                ] + ([("Nachlieferung (0.15.0)", "%d Anforderungen, siehe Blatt Nachlieferung" % len(nachl)
                       if nachl else "keine noetig")] if nachl is not None else []):
        ws.append(list(row))
    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 100
    for c in ws["A"]:
        c.font = bold
    lpt = lpt_ereignisse(h["dir"], von, bis, [(r.wet_start, r.wet_end) for r in h["runs"]])  # 0.12.0
    st = port_stoerungen(h["dir"], von, bis)          # 0.13.0
    if lpt or st:
        ws.append(["", ""])
    if lpt:
        ws.append(["Be-/Entladen (Blaetter Be-Entladen, Trend)", "%d Vorgaenge, %d laenger als ueblich" % (
            len(lpt), sum(1 for e in lpt if e["warn"]))])
        for row in lpt_uebersicht(lpt):
            ws.append(list(row))
        lpt_blaetter(wb, lpt, h["alarms"], von, bis, st)
    if st:
        for row in port_stoer_uebersicht(st):
            ws.append(list(row))
        port_stoer_blatt(wb, st)
    bad_blaetter(wb, read_bad(h["dir"], von, bis))
    if nachl:
        nachlieferung_blatt(wb, nachl)
        wb.active = 0
    wb.save(out)


def _h_tage(hsdir):
    return sorted(dt.datetime.strptime(tag, "%y%m%d") for tag in _hs_liste(hsdir, "log"))


def _h_bereich(eq, hsdir):
    if not os.path.isdir(hsdir):
        print("  %-6s H-Server nicht erreichbar (%s)" % (eq, hsdir))
        return
    t = _h_tage(hsdir)
    print("  %-6s H-Server-Logs %s" % (eq, "vom %s bis %s (%d Tage)" % (
        t[0].strftime("%d.%m.%Y"), t[-1].strftime("%d.%m.%Y"), len(t)) if t else "keine"))


def h_auswerten(eq, hsdir, outdir, von=None, bis=None, melde=print):
    """Auswertung nur aus dem H-Server. von/bis: Tagesanfang, bis einschliesslich."""
    if not hsdir or not os.path.isdir(hsdir):
        raise SystemExit("H-Server-Ordner nicht erreichbar: %s" % hsdir)
    alle = _h_tage(hsdir)
    if not alle:
        raise SystemExit("Keine YYMMDD.log (oder .log.gz) in %s" % hsdir)
    von = von or alle[0]
    bis = (bis or alle[-1]) + dt.timedelta(days=1)
    if bis <= von:
        raise SystemExit("Zeitraum leer: bis liegt vor von.")
    first = (von - dt.timedelta(days=1)).date()
    days = {first + dt.timedelta(days=i) for i in range((bis.date() - first).days + 1)}
    melde("Lese H-Server %s bis %s ..." % (von.strftime("%d.%m.%Y"), (bis - dt.timedelta(days=1)).strftime("%d.%m.%Y")))
    h = read_h_full(hsdir, eq, days, melde)
    h_ereignisse(h)
    nachl = nachlieferung_zusammenfassen(nachlieferung_h(eq, h, von, bis))     # 0.15.0
    os.makedirs(outdir, exist_ok=True)
    out = _freier_name(os.path.join(outdir, "%s_%s-%s_H-Server.xlsx" % (
        eq, von.strftime("%y%m%d"), (bis - dt.timedelta(days=1)).strftime("%y%m%d"))))
    write_h_xlsx(out, eq, h, von, bis, nachl if nachlieferung_noetig(eq) else None)
    ev = [e for e in h["events"] if von <= e.start < bis]
    melde("%d Laeufe, %d Stoerungen, davon %d Prozessabbrueche" % (
        sum(1 for r in h["runs"] if von <= (r.start or r.select) < bis), len(ev), sum(1 for e in ev if e.follow)))
    melde("Ergebnis: %s" % out)
    if nachlieferung_noetig(eq):
        nachlieferung_melden(out, nachl)
    return out


# ================================================================ Nachlieferung (0.15.0)
# Thomas 20.12.2026 (Abbruchdispo): Er liefert H-Server plus Diskettendaten (proc/.al), DNS821 laeuft wie bisher.
# Wo das Ergebnis nicht eindeutig ist, sagt DNS821 klar: "Bitte Daten nachliefern: Anlage X, von ... bis ...,
# welche Dateien". Beispiel: Engineering-Lauf E_6326463 (HDXU1, 10.12.2026): im H-Server nur "Batch unprocessed",
# die Anlage hat ihn aber voll gefahren - das sieht man nur im Prozesslog. AP01/AP02 haben nur H-Server-Daten,
# dort wird nie etwas angefordert (DNS821 wertet nur HDXU/HDXN aus).
NACHLIEFERUNG = []      # alle Anforderungen der letzten Auswertung(en), fuer die Browser-Oberflaeche

NL_PROC = "Prozesslog (Process.NNNN.Log bzw. proc-*.csv) und Alarmliste (ALARM_1.Log bzw. al-*.csv)"
NL_AL = "Alarmliste der Anlage (ALARM_1.Log bzw. al-*.csv)"
NL_HS = "H-Server-Dateien YYMMDD.log, .lot und .al"
NL_TRACE = "Trace/Badtemperatur der Anlage (TRACE_*.CHB1/CHB2.Log bzw. trace-chb1/-chb2.csv)"
NL_RAND = dt.timedelta(minutes=30)      # Zeitfenster grosszuegig: Uhren H-Server/Anlage liegen 1-3 min auseinander
NL_LUECKE_MAX = 20                       # groessere Spruenge der Process-Nummer = Zaehler zurueckgesetzt


def nachlieferung_noetig(eq):
    return (eq or "").upper().startswith("HDX")


def _nl(eq, von, bis, dateien, grund, lauf=None):
    return {"anlage": eq, "von": von, "bis": max(bis, von), "dateien": dateien, "grund": grund, "lauf": lauf}


def nachlieferung_zusammenfassen(items):
    """Gleiche Anlage + gleiche Dateien, Zeitfenster ueberlappend oder weniger als 1 h auseinander -> ein Eintrag."""
    out = []
    for it in sorted(items, key=lambda x: (x["anlage"], x["dateien"], x["von"])):
        last = out[-1] if out else None
        if last and last["anlage"] == it["anlage"] and last["dateien"] == it["dateien"] \
                and it["von"] <= last["bis"] + dt.timedelta(hours=1):
            last["bis"] = max(last["bis"], it["bis"])
            last["gruende"] += [it["grund"]] if it["grund"] not in last["gruende"] else []
            last["laeufe"] += [it["lauf"]] if it["lauf"] and it["lauf"] not in last["laeufe"] else []
        else:
            out.append(dict(it, gruende=[it["grund"]], laeufe=[it["lauf"]] if it["lauf"] else []))
    out.sort(key=lambda x: (x["anlage"], x["von"]))
    return out


def _nl_zeit(t):
    return t.strftime("%d.%m.%Y %H:%M")


def nachlieferung_text(it):
    return "Bitte Daten nachliefern: %s, von %s bis %s - %s. Grund: %s" % (
        it["anlage"], _nl_zeit(it["von"]), _nl_zeit(it["bis"]), it["dateien"], "; ".join(it["gruende"]))


def nachlieferung_h(eq, h, von, bis):
    """Nur H-Server (ohne Diskette): Was ist aus dem H-Server allein nicht eindeutig?"""
    if not nachlieferung_noetig(eq):
        return []
    inp = lambda t: t is not None and von <= t < bis
    runs = sorted((r for r in h["runs"] if inp(r.start or r.select)), key=lambda r: r.start or r.select)
    alle = sorted(h["runs"], key=lambda r: r.select)
    # Datenende = letzte Zeit, die der H-Server zu irgendeinem Lauf geschrieben hat; was danach noch nass war, lief
    # beim Kopieren noch (die Haelften laufen parallel, darum nicht nur der allerletzte Lauf)
    ende_daten = max((t for r in alle for t in (r.select, r.start, r.wet_start, r.wet_end, *r.unload.values()) if t),
                     default=None)
    items = []
    for i, r in enumerate(runs):
        t0 = r.start or r.select
        ende = min(r.wet_end or r.end or t0 + dt.timedelta(hours=3), t0 + dt.timedelta(hours=8))
        lauf = "%s (%s)" % (" / ".join(r.lots), r.recipe or "?")
        if r.engineering:
            # HDXU1 E_6326463 (10.12.2026): erst "Batch unprocessed", 40 min spaeter doch nass gefahren
            if r.wet_end:
                t1 = ende
                text = ("Engineering-Lauf E_%s (Rezept vom Bediener, alle Statuspruefungen aus): was die Anlage "
                        "wirklich gefahren hat, steht nur im Prozesslog" % "-".join(r.lots))
            else:
                nach = [x.select for x in alle if x.select > t0 and x is not r]
                t1 = min(max(nach[0] if nach else t0, t0 + dt.timedelta(hours=1)), t0 + dt.timedelta(hours=6))
                text = ("Engineering-Lauf E_%s: H-Server zeigt %s, ob und wie weit die Anlage ihn gefahren hat, steht "
                        "nur im Prozesslog" % ("-".join(r.lots), "nur 'Batch unprocessed'" if r.unprocessed
                                               else "kein Nass-Ende"))
            items.append(_nl(eq, t0 - NL_RAND, t1 + NL_RAND, NL_PROC, text, lauf))
            continue
        if getattr(r, "ohne_host", None) is not None:
            items.append(_nl(eq, t0 - NL_RAND, ende + NL_RAND, NL_PROC,
                             "Lauf ohne Rezeptauswahl vom Host: welches Rezept die Anlage gefahren hat, steht nur im "
                             "Prozesslog", lauf))
        if r.interrupt or any(e.follow for e in r.events):
            items.append(_nl(eq, t0 - NL_RAND, ende + NL_RAND, NL_PROC,
                             "Prozessabbruch: in welchem Schritt abgebrochen und was wiederholt wurde (Abbruchdispo), "
                             "steht nur im Prozesslog", lauf))
        elif r.wet_start and not r.wet_end and r.wet_start < ende_daten - dt.timedelta(hours=3):
            items.append(_nl(eq, t0 - NL_RAND, r.wet_start + dt.timedelta(hours=3), NL_PROC,
                             "Nass begonnen, aber kein Nass-Ende im H-Server", lauf))
    items += _nl_hs_tage(eq, h["dir"], von, bis)
    return items


def _nl_hs_tage(eq, hsdir, von, bis):
    """H-Server-Tage im Zeitraum, fuer die keine YYMMDD.log da ist."""
    da = {t.date() for t in _h_tage(hsdir)} if hsdir and os.path.isdir(hsdir) else set()
    fehlt = []
    d = von.date()
    while d < bis.date():
        if d not in da:
            fehlt.append(d)
        d += dt.timedelta(days=1)
    items = []
    for d in fehlt:
        t = dt.datetime.combine(d, dt.time())
        items.append(_nl(eq, t, t + dt.timedelta(days=1) - dt.timedelta(minutes=1), NL_HS,
                         "keine H-Server-Daten fuer diesen Tag" if da else "keine H-Server-Daten dabei"))
    return items


def nachlieferung_disk(eq, runs, als, hs, von, bis, off, export=None):
    """Mit Diskettendaten: Laeufe im H-Server ohne Prozesslog, Luecken in den Process-Nummern, fehlende Dateien."""
    if not nachlieferung_noetig(eq):
        return []
    items = []
    loads = sorted((r for r in runs if r.load), key=lambda r: r.load)
    if not als:
        items.append(_nl(eq, von, bis - dt.timedelta(minutes=1), NL_AL, "keine Alarmliste der Anlage dabei"))
    items += _nl_hs_tage(eq, hs, von, bis)
    # 1) Process-Nummern mit Luecke (HDXU1 19.12.: Process.7825 fehlte in der Sammlung)
    num = sorted((r for r in loads if r.nr is not None), key=lambda r: r.nr)
    for a, b in zip(num, num[1:]):
        if 1 < b.nr - a.nr <= NL_LUECKE_MAX:
            t0, t1 = a.load, b.load       # die Haelften laufen parallel: fehlender Lauf kann vor a.unload beginnen
            if t1 < von or t0 >= bis:
                continue
            fehlen = ", ".join("Process.%d.Log" % n for n in range(a.nr + 1, b.nr))
            items.append(_nl(eq, min(t0, t1), max(t0, t1), "Prozesslog " + fehlen,
                             "Process-Nummer fehlt in den gelieferten Daten (zwischen Lauf %d und %d)" % (a.nr, b.nr)))
    # 2) Laeufe im H-Server, zu denen kein Prozesslog da ist (auch Engineering-Laeufe)
    if hs and os.path.isdir(hs):
        first = (von - dt.timedelta(days=1)).date()
        days = {first + dt.timedelta(days=i) for i in range((bis.date() - first).days + 1)}
        try:
            h = read_h_full(hs, eq, days)
        except Exception as e:      # H-Server-Abgleich ist Zugabe, die Auswertung soll daran nicht scheitern
            print("  WARNUNG: H-Server-Laeufe fuer die Nachlieferungspruefung nicht lesbar (%s)" % e)
            h = {"runs": []}
        by_lot = defaultdict(list)
        for r in loads:
            for lot in r.lots:      # Prozesslog schreibt Engineering-Lose als E_6326463, der H-Server-Schluessel ohne E_
                by_lot[re.sub(r"^E_", "", lot)].append(r.load + dt.timedelta(seconds=off))
        letzt_hs = max((t for ts in by_lot.values() for t in ts), default=None)
        for hr in h["runs"]:
            t0 = hr.start or hr.select
            if not (von <= t0 < bis) or not (hr.start or hr.wet_start or hr.engineering):
                continue
            if any(abs((t - t0).total_seconds()) <= 5400 for lot in hr.lots for t in by_lot.get(lot, ())):
                continue
            ende = hr.end or hr.wet_end or t0 + dt.timedelta(hours=3)
            grund = ("Engineering-Lauf E_%s, im H-Server %s, Prozesslog dazu fehlt" % (
                "-".join(hr.lots), "nur 'Batch unprocessed'" if hr.unprocessed and not hr.wet_end else "gefahren")
                     if hr.engineering else "Lauf nach dem letzten Lauf im Prozesslog (Daten vorher gezogen?)"
                     if letzt_hs is not None and t0 > letzt_hs else
                     "Lauf steht im H-Server, aber nicht in den gelieferten Prozesslogs")
            items.append(_nl(eq, t0 - NL_RAND, ende + NL_RAND, NL_PROC, grund,
                             "%s (%s)" % (" / ".join(hr.lots), hr.recipe or "?")))
    elif loads:
        # ohne H-Server: wenigstens den Zeitraum gegen die Prozesslogs pruefen
        if von < loads[0].load - dt.timedelta(hours=2):
            items.append(_nl(eq, von, loads[0].load, NL_PROC, "Prozesslog beginnt erst am %s" % _nl_zeit(loads[0].load)))
        letzt = loads[-1].unload or loads[-1].wet_end or loads[-1].load
        if bis > letzt + dt.timedelta(hours=2) and bis <= dt.datetime.now():
            items.append(_nl(eq, letzt, bis - dt.timedelta(minutes=1), NL_PROC, "Prozesslog endet schon am %s" % _nl_zeit(letzt)))
    return items


def nachlieferung_laeufe(eq, sel, norm, export=None):
    """Laeufe, bei denen "Rezept ganz gefahren?" nicht eindeutig ist (nach chemie_pruefen/protokollluecken)."""
    if not nachlieferung_noetig(eq):
        return []
    items = []
    letzte = max((r.load for r in sel if r.load), default=None)
    for r in sel:
        # Laeufe, die beim Kopieren noch liefen: der letzte und alle, die danach nicht weiter als 4 h davor begannen
        noch_offen = letzte is not None and r.load >= letzte - dt.timedelta(hours=4)
        g = gefahren(r, norm)
        name = "Process.%d.Log" % r.nr if r.nr is not None else "Prozesslog"
        lauf = "%s (%s)" % (" / ".join(r.lots), r.recipe or "?")
        t0 = r.load
        t1 = r.unload or r.wet_end or r.load + dt.timedelta(hours=3)
        if g.startswith("unklar"):
            items.append(_nl(eq, t0, t1, "Prozesslog " + name + " (vollstaendig)",
                             "Lauf ohne Schritte im Prozesslog - Datei vermutlich abgeschnitten", lauf))
        elif g.startswith("laeuft noch") and not noch_offen:
            items.append(_nl(eq, t0, t1, "Prozesslog " + name + " (vollstaendig)",
                             "Lauf ohne Ende im Prozesslog, obwohl danach weitere Laeufe kamen", lauf))
        elif g.startswith("laeuft noch"):
            items.append(_nl(eq, t0, t1, "Prozesslog der letzten Laeufe (nach Laufende neu ziehen)",
                             "%s: Lauf war beim Kopieren noch nicht fertig" % name, lauf))
        elif g.startswith("pruefen") and r.chemie and all(st == LUECKE for n, st, t in r.chemie) and not export:
            items.append(_nl(eq, r.wet_start or t0, r.wet_end or t1, NL_TRACE,
                             "Chemie-Schritt fehlt im Prozesslog, Nasszeit aber normal: ob die Chemie lief, zeigt die "
                             "Badtemperatur", lauf))
    return items


def nachlieferung_blatt(wb, items):
    """Blatt "Nachlieferung" vorne einfuegen (auch wenn leer: dann steht dort 'keine noetig')."""
    from openpyxl.styles import Font, PatternFill
    ws = wb.create_sheet("Nachlieferung", 0)
    if not items:
        ws.append(["Keine Nachlieferung noetig - die gelieferten Daten reichen fuer eine eindeutige Auswertung."])
        ws.column_dimensions["A"].width = 100
        return
    ws.append(["Bitte diese Daten nachliefern (Zeiten ungefaehr: H-Server- und Anlagenuhr weichen wenige Minuten ab)"])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append([])
    head = ["Anlage", "von", "bis", "Welche Dateien", "Grund", "Laeufe (Lose, Rezept)"]
    ws.append(head)
    for c in ws[3]:
        c.font = Font(bold=True)
    gelb = PatternFill("solid", fgColor="FFF2CC")
    for it in items:
        ws.append([it["anlage"], it["von"], it["bis"], it["dateien"], "; ".join(it["gruende"]),
                   "; ".join(it["laeufe"]) or None])
        for c in ws[ws.max_row]:
            c.fill = gelb
        ws.cell(ws.max_row, 2).number_format = ws.cell(ws.max_row, 3).number_format = "DD.MM.YYYY hh:mm"
    for col, w in zip("ABCDEF", (9, 17, 17, 60, 90, 40)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A4"


def nachlieferung_melden(out, items):
    """Konsole/Browser-Protokoll + Textdatei neben der Excel-Datei. Gibt den Pfad der Textdatei zurueck (oder None)."""
    NACHLIEFERUNG.extend(items)
    if not items:
        print("Nachlieferung: keine noetig.")
        return None
    print("\nHINWEIS: %d Nachlieferung%s noetig:" % (len(items), "en" if len(items) > 1 else ""))
    for it in items:
        print("  HINWEIS: " + nachlieferung_text(it))
    path = _freier_name(os.path.splitext(out)[0] + "_Nachlieferung.txt")
    try:
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write("DNS821 %s - Nachlieferung zu %s\n" % (VERSION, os.path.basename(out)))
            f.write("Zeiten ungefaehr: H-Server- und Anlagenuhr weichen wenige Minuten ab.\n\n")
            for it in items:
                f.write(nachlieferung_text(it) + "\n")
                if it["laeufe"]:
                    f.write("    Laeufe: %s\n" % "; ".join(it["laeufe"]))
                f.write("\n")
        print("  (steht auch in %s und im Blatt Nachlieferung)" % path)
    except OSError:
        path = None
    return path


# ================================================================ Be-/Entladen an den Ports (0.12.0)
# Thomas 23.11.: Be-/Entladeprobleme sind eine der haeufigsten Ursachen. Dauert das Laden/Entladen immer laenger,
# kuendigt sich ein Defekt an. Der H-Server schreibt jeden Port-Vorgang mit Sekunde (Daten 15.-24.11.2026):
#   Laden     "<Los>: Loading lot from port N" -> "<Los>: Lot successfully loaded from port N"
#             (HDXU4/5: darin steckt das Warten auf die Interlock-Lampe der Anlage -> dort zaehlt "SMIF laden")
#   SMIF laden / SMIF entladen (nur HDXU4/5): "Smif event LOAD_STARTED/UNLOAD_STARTED" -> "..._COMPLETED"
#   Entladen  "-SN: Unload of lot <Los> initiated" -> "-SN: SMIF unloading completed"
#   Pod verriegeln "-SN: Pod placed - Locking pod" -> "-SN: Pod locked";  Pod entriegeln "Unlocking pod" -> "Pod unlocked"
#   HDXU3 (andere H-Server-Software): "Tool event: CEID=2001/2101, port=N" Laden, "CEID=3001/3101" Entladen
# Ueblich = Median je Vorgang und Port im Zeitraum (mind. LPT_MIN_N); Warnung ab LPT_WARN_S Sekunden darueber.
LPT_PAARE = [   # (Vorgang, Start-Regex, Ende-Regex, max. Sekunden); Gruppe "p" = Port, "l" = Los
    ("Laden", r"(?P<l>\d+): Loading lot from port (?P<p>\d)", r"(?P<l>\d+): Lot successfully loaded from port (?P<p>\d)", 900),
    ("SMIF laden", r"-S(?P<p>\d): Smif event LOAD_STARTED", r"-S(?P<p>\d): Smif event LOAD_COMPLETED", 600),
    ("Entladen", r"-S(?P<p>\d): Unload of lot (?P<l>\d+) initiated", r"-S(?P<p>\d): SMIF unloading completed", 900),
    ("SMIF entladen", r"-S(?P<p>\d): Smif event UNLOAD_STARTED", r"-S(?P<p>\d): Smif event UNLOAD_COMPLETED", 600),
    ("Pod verriegeln", r"-S(?P<p>\d): Pod placed - Locking pod", r"-S(?P<p>\d): Pod locked", 120),
    ("Pod entriegeln", r"-S(?P<p>\d): Unlocking pod", r"-S(?P<p>\d): Pod unlocked", 120),
    ("Laden Anforderung bis fertig", r"CEID=2001, port=(?P<p>\d) - Loading request",
     r"CEID=2101, port=(?P<p>\d) - Loading complete", 900),
    ("Entladen Anforderung bis fertig", r"CEID=3001, port=(?P<p>\d) - Unloading request",
     r"CEID=3101, port=(?P<p>\d) - Unload complete", 900),
]
# 0.13.0 (Daten 08.-20.08.2021 HDXN2/HDXU2, aeltere H-Server-Software, wie heute HDXU3): kein "Loading lot from
# port", dafuer "-SN: Beginning LPTaction load/unload" -> "-SN: Received event SMIF Loading/Unloading Complete"
# (= Mechanik, HDXN2 Laden 62-65 s, Entladen 59-62 s) und Pod verriegeln ueber CEID 9001 -> 9011.
# Gibt es im Zeitraum die neuen Zeilen, zaehlen nur diese (keine Doppelzaehlung).
LPT_PAARE_ALT = [
    ("Laden", r"-S(?P<p>\d): Beginning LPTaction load", r"-S(?P<p>\d): Received event SMIF Loading Complete", 900),
    ("Entladen", r"-S(?P<p>\d): Beginning LPTaction unload", r"-S(?P<p>\d): Received event SMIF Unloading Complete",
     900),
    ("Pod verriegeln", r"CEID=9001, port=(?P<p>\d) - Pod placed", r"CEID=9011, port=(?P<p>\d) - Pod locked", 120),
]
_LPT_RE = ([(a, re.compile(x), re.compile(y), mx, False) for a, x, y, mx in LPT_PAARE]
           + [(a, re.compile(x), re.compile(y), mx, True) for a, x, y, mx in LPT_PAARE_ALT])
LPT_WARN_S = {"Pod verriegeln": 5, "Pod entriegeln": 5}     # sonst 10 s
LPT_WARN_STANDARD = 10
LPT_MIN_N = 5
LPT_BELEGT_S = 240      # Lauf wird innerhalb von 4 min fertig -> innerer Roboter belegt
# Vorgaenge mit Wartezeit der Anlage/des Ablaufs darin: nur zeigen, nicht warnen (HDXU3, HDXU4/5)
LPT_OHNE_WARN = {"Laden Anforderung bis fertig", "Entladen Anforderung bis fertig",
                 "Laden inkl. Warten auf Anlage", "Entladen inkl. Warten auf Anlage"}


def lpt_ereignisse(hsdir, von=None, bis=None, nass_runs=None):
    """[dict(art, port, los, t0, t1, s)] aus den .log-Dateien (ein Tag davor mitlesen, Vorgaenge ueber Mitternacht).
    nass_runs (0.13.0): [(Nass Beginn, Ende)] aus den Laeufen, falls das .log keine "Batch processing"-Zeilen hat."""
    out = []
    if not hsdir or not os.path.isdir(hsdir):
        return out
    offen = {}
    nass, nass_offen = [], {}       # 0.12.1: (Beginn, Ende) "Batch processing started/completed"
    for tag, fn in sorted(_hs_liste(hsdir, "log").items()):
        day = dt.datetime.strptime(tag, "%y%m%d")
        if (von and day < von - dt.timedelta(days=1)) or (bis and day >= bis):
            continue
        with _hs_open(os.path.join(hsdir, fn)) as f:
            for line in f:
                mt = re.match(r"(\d\d):(\d\d):(\d\d): (.*)", line)
                if not mt:
                    continue
                txt = mt[4]
                mb = re.match(r"([\d-]+): Batch processing (started|completed)", txt)
                if mb:
                    t = day + dt.timedelta(hours=int(mt[1]), minutes=int(mt[2]), seconds=int(mt[3]))
                    if mb[2] == "started":
                        nass_offen[mb[1]] = t
                    elif mb[1] in nass_offen:
                        nass.append((nass_offen.pop(mb[1]), t))
                    continue
                if "port" not in line.lower() and "-S" not in line:
                    continue
                t = day + dt.timedelta(hours=int(mt[1]), minutes=int(mt[2]), seconds=int(mt[3]))
                for art, a, b, mx, alt in _LPT_RE:
                    m = a.search(txt)
                    if m:
                        offen[(art, m["p"], alt)] = (t, m.groupdict().get("l"))
                        continue
                    m = b.search(txt)
                    if m and (art, m["p"], alt) in offen:
                        t0, los = offen.pop((art, m["p"], alt))
                        s = (t - t0).total_seconds()
                        if 0 <= s <= mx and (not von or t0 >= von) and (not bis or t0 < bis):
                            out.append(dict(art=art, port=m["p"], los=los or m.groupdict().get("l"), t0=t0, t1=t, s=s,
                                            alt=alt))
    neu = {e["art"] for e in out if not e["alt"]}       # 0.13.0: neue Zeilen vorhanden -> alte nicht zaehlen
    out = [e for e in out if not (e["alt"] and e["art"] in neu)]
    if any(e["alt"] and not e["los"] for e in out):
        _lpt_lose_aus_lot(hsdir, out, von, bis)
    if not nass and not nass_offen and nass_runs:       # 0.13.0: altes .log ohne Batch-Zeilen
        nass = [(a, b) for a, b in nass_runs if a]
    # HDXU4/5: "Laden"/"Entladen" enthalten das Warten auf die Anlage (Interlock-Lampe, Taster) -> umbenennen,
    # die Mechanik ist "SMIF laden"/"SMIF entladen"
    if any(e["art"] in ("SMIF laden", "SMIF entladen") for e in out):
        for e in out:
            if e["art"] in ("Laden", "Entladen"):
                e["art"] += " inkl. Warten auf Anlage"
    # 0.12.1 (Thomas 24.11.): HDXU1/2 laden langsamer, wenn die Anlage innen beschaeftigt ist (2 Laeufe nass oder
    # ein Lauf wird gerade fertig/entladen, der Roboter ist belegt). HDXN1/2 nicht. Laden wird nur dann bewertet,
    # wenn die Anlage frei war; "ueblich" auch nur aus diesen Vorgaengen.
    nass += [(t0, None) for t0 in nass_offen.values()]
    entl = [e for e in out if e["art"].startswith("Entladen") or e["art"] == "SMIF entladen"]
    for e in out:
        e["belegt"] = None
        if e["art"] != "Laden":
            continue
        t0 = e["t0"]
        grund = []
        n = sum(1 for a, b in nass if a <= t0 and (b is None or b > t0))
        if n >= 2:
            grund.append("%d Laeufe nass" % n)
        if any(b and -60 <= (b - t0).total_seconds() <= LPT_BELEGT_S for a, b in nass):
            grund.append("Lauf wird fertig")
        if any(u["t0"] < e["t1"] and u["t1"] > t0 for u in entl):
            grund.append("Entladen gleichzeitig")
        e["belegt"] = ", ".join(grund) or None
    ueblich = defaultdict(list)
    for e in out:
        if not e["belegt"]:
            ueblich[(e["art"], e["port"])].append(e["s"])
    med = {k: statistics.median(v) for k, v in ueblich.items() if len(v) >= LPT_MIN_N}
    for e in out:
        e["ueblich"] = med.get((e["art"], e["port"]))
        grenze = LPT_WARN_S.get(e["art"], LPT_WARN_STANDARD)
        e["warn"] = (e["ueblich"] is not None and e["s"] > e["ueblich"] + grenze and e["art"] not in LPT_OHNE_WARN
                     and not e["belegt"])
    out.sort(key=lambda e: e["t0"])
    return out


def _lpt_lose_aus_lot(hsdir, evs, von, bis):
    """0.13.0: Los zu alten Lade-/Entladevorgaengen aus der .lot ("SMIF Loading complete port=XX-SN  lot=NNN",
    an S3/S4 = Los ist im Entlade-Pod)."""
    lot = defaultdict(list)
    for tag, fn in sorted(_hs_liste(hsdir, "lot").items()):
        day = dt.datetime.strptime(tag, "%y%m%d")
        if (von and day < von - dt.timedelta(days=1)) or (bis and day >= bis):
            continue
        with _hs_open(os.path.join(hsdir, fn)) as f:
            for line in f:
                m = re.match(r"(\d\d):(\d\d):(\d\d) SMIF Loading complete port=\S+-S(\d)\s+lot=(\d+)", line)
                if m:
                    lot[m[4]].append((day + dt.timedelta(hours=int(m[1]), minutes=int(m[2]), seconds=int(m[3])), m[5]))
    for e in evs:
        if e["alt"] and not e["los"] and e["art"] in ("Laden", "Entladen"):
            k = [(abs((t - e["t1"]).total_seconds()), l) for t, l in lot.get(e["port"], ())]
            k = [x for x in k if x[0] <= 15]
            if k:
                e["los"] = min(k)[1]


# 0.13.0 (Lessons Learned, Thomas 01.12.: Beladeprobleme HDXN1 2017, HDXN2 2018, HDXU2 2021): Probleme am Port
# meldet oft nur die Automatisierung (Host), nicht die Anlage -> kein TOOL ALARM, also bisher unsichtbar:
#   "ERROR: <Run-ID> Unload nicht moeglich! Bitte Pod platzieren und retry druecken!"  (kein leerer Pod an S3/S4)
#   "ERROR: <Run-ID> PodLock war noch nicht ok! Bitte retry druecken!"
#   "ERROR: <Run-ID> invalid tool port position/status ..."   (Host und Anlage sind sich ueber den Port uneins)
#   "<Run-ID> Operator chose to retry",  "Manually unlocking HDXN2-S1..." (Pod von Hand entriegelt)
# Run-ID = yymmddhhmmss + Los 1. Meldungen mit weniger als PORT_LUECKE_S Abstand = ein Port-Stoerfall.
PORT_LUECKE_S = 120
_PORT_ERR = re.compile(r"ERROR: (\d{12})(\S*) (.*)")
_PORT_RETRY = re.compile(r"(\d{12})(\S*) Operator chose to retry")
_PORT_MAN = re.compile(r"Manually unlocking \S+-S(\d)")
_PORT_S = re.compile(r"-S(\d): ")
# neuere H-Server-Software (2026): "HDXU2-S3: ERROR: Accepting only empty pods at port 3. Unlocking...",
# "HDXU2-S4: SmartTag error"
_PORT_ERR_NEU = re.compile(r"-S(\d): (?:ERROR: (.*)|(SmartTag error.*))")


def _port_text(t):
    t = t.strip().rstrip("!").strip()
    for k in ("Unload nicht moeglich", "PodLock war noch nicht ok", "invalid tool port position",
              "invalid tool port status", "transaction aborted", "Accepting only empty pods", "SmartTag error"):
        if t.startswith(k):
            return k
    return t[:60]


def port_stoerungen(hsdir, von=None, bis=None):
    """[dict(t0, t1, ports, lose, meldungen Counter, retries, manuell set)] je Port-Stoerfall."""
    zeilen = []         # (t, art, port, los, text)
    if not hsdir or not os.path.isdir(hsdir):
        return []
    for tag, fn in sorted(_hs_liste(hsdir, "log").items()):
        day = dt.datetime.strptime(tag, "%y%m%d")
        if (von and day < von) or (bis and day >= bis):
            continue
        warte = []      # ERROR ohne Port: Port aus der naechsten "-SN:"-Zeile innerhalb 2 s
        with _hs_open(os.path.join(hsdir, fn)) as f:
            for line in f:
                mt = re.match(r"(\d\d):(\d\d):(\d\d): (.*)", line)
                if not mt:
                    continue
                t = day + dt.timedelta(hours=int(mt[1]), minutes=int(mt[2]), seconds=int(mt[3]))
                txt = mt[4]
                ms = _PORT_S.search(txt)
                if ms and warte:
                    for z in warte:
                        if (t - z[0]).total_seconds() <= 2 and z[2] is None:
                            z[2] = ms[1]
                    warte = [z for z in warte if z[2] is None and (t - z[0]).total_seconds() <= 2]
                m = _PORT_ERR.match(txt)
                if m:
                    z = [t, "Fehler", None, m[2] if m[2].isdigit() else None, _port_text(m[3])]
                    zeilen.append(z)
                    warte.append(z)
                    continue
                m = _PORT_ERR_NEU.search(txt)
                if m:
                    zeilen.append([t, "Fehler", m[1], None, _port_text(m[2] or m[3])])
                    continue
                m = _PORT_RETRY.match(txt)
                if m:
                    zeilen.append([t, "retry", None, m[2] if m[2].isdigit() else None, ""])
                    continue
                m = _PORT_MAN.search(txt)
                if m:
                    zeilen.append([t, "manuell", m[1], None, ""])
    out, cur = [], None
    for t, art, port, los, text in sorted(zeilen, key=lambda z: z[0]):
        if cur is None or (t - cur["t1"]).total_seconds() > PORT_LUECKE_S:
            cur = dict(t0=t, t1=t, ports=set(), lose=[], meldungen=Counter(), retries=0, manuell=set())
            out.append(cur)
        cur["t1"] = t
        if port:
            cur["ports"].add(port)
        if los and los not in cur["lose"]:
            cur["lose"].append(los)
        if art == "Fehler":
            cur["meldungen"][text] += 1
        elif art == "retry":
            cur["retries"] += 1
        else:
            cur["manuell"].add(port)
    for e in out:
        e["art"] = ("Host-Fehler am Port" if e["meldungen"] else "Pod von Hand entriegelt")
    return out


def port_stoer_blatt(wb, st):
    from openpyxl.styles import Font, PatternFill
    if not st:
        return
    bold = Font(bold=True)
    orange = PatternFill("solid", fgColor="FFD8A8")
    ws = wb.create_sheet("Port-Stoerungen")
    ws.append(["Beginn", "Ende", "Dauer s", "Art", "Ports", "Los (Run)", "Meldungen", "retry gedrueckt",
               "von Hand entriegelt"])
    for c in ws[1]:
        c.font = bold
    for e in st:
        ws.append([e["t0"], e["t1"], int((e["t1"] - e["t0"]).total_seconds()), e["art"],
                   ", ".join("S%s" % p for p in sorted(e["ports"])) or None, ", ".join(e["lose"]) or None,
                   "; ".join("%s x%d" % kv if kv[1] > 1 else kv[0] for kv in e["meldungen"].most_common()) or None,
                   e["retries"] or None, ", ".join("S%s" % p for p in sorted(e["manuell"])) or None])
        if e["meldungen"] and (e["retries"] >= 5 or (e["t1"] - e["t0"]).total_seconds() >= 60):
            for c in ws[ws.max_row]:
                c.fill = orange
    for row in ws.iter_rows(min_row=2, max_col=2):
        for c in row:
            c.number_format = "DD.MM.YY hh:mm:ss"
    for col, w in zip("ABCDEFGHI", (18, 18, 8, 24, 10, 12, 60, 8, 10)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def port_stoer_uebersicht(st):
    h = [e for e in st if e["meldungen"]]
    m = Counter()
    for e in h:
        for k in e["meldungen"]:
            m[k] += 1
    rows = [("Port-Stoerungen (Blatt Port-Stoerungen)", "%d Host-Fehler am Port (%d mit 5+ retry oder >= 1 min), "
             "%d x Pod nur von Hand entriegelt" % (len(h), sum(1 for e in h if e["retries"] >= 5 or
                                                           (e["t1"] - e["t0"]).total_seconds() >= 60),
                                                  len(st) - len(h)))]
    for k, n in m.most_common():
        rows.append(("  " + k, "%d Stoerfaelle" % n))
    return rows


def lpt_blaetter(wb, evs, alarme, von, bis, stoer=()):
    """Blaetter 'Be-Entladen' (jeder Vorgang) und 'Be-Entladen Trend' (je Tag Median je Vorgang/Port + Alarme)."""
    from openpyxl.chart import LineChart, Reference
    from openpyxl.styles import Font, PatternFill
    if not evs:
        return 0
    bold = Font(bold=True)
    orange = PatternFill("solid", fgColor="FFD8A8")
    ws = wb.create_sheet("Be-Entladen")
    ws.append(["Beginn", "Ende", "Vorgang", "Port", "Los", "Sekunden", "ueblich", "ueber ueblich", "Hinweis",
               "Anlage beschaeftigt", "Port-Stoerung (Host) dabei"])
    for c in ws[1]:
        c.font = bold
    for e in evs:
        ws.append([e["t0"], e["t1"], e["art"], int(e["port"]), int(e["los"]) if e["los"] else None, e["s"],
                   e["ueblich"], round(e["s"] - e["ueblich"]) if e["ueblich"] is not None else None,
                   "laenger als ueblich" if e["warn"] else None, e["belegt"],
                   next(("; ".join(k for k in p["meldungen"]) for p in stoer if p["meldungen"] and
                         p["t0"] <= e["t1"] and p["t1"] >= e["t0"] and (not p["ports"] or e["port"] in p["ports"])),
                        None) if e["warn"] else None])
        if e["warn"]:
            for c in ws[ws.max_row]:
                c.fill = orange
    for row in ws.iter_rows(min_row=2, max_col=2):
        for c in row:
            c.number_format = "DD.MM.YY hh:mm:ss"
    for col, w in zip("ABCDEFGHIJK", (18, 18, 28, 6, 10, 10, 9, 13, 20, 40, 40)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    # Trend: je Tag Median, dazu Anzahl "laenger als ueblich" und Be-/Entladealarme
    reihe = ["Laden", "SMIF laden", "Laden inkl. Warten auf Anlage", "Laden Anforderung bis fertig", "Entladen",
             "SMIF entladen", "Entladen inkl. Warten auf Anlage", "Entladen Anforderung bis fertig",
             "Pod verriegeln", "Pod entriegeln"]
    keys = sorted({(e["art"], e["port"]) for e in evs},
                  key=lambda k: (reihe.index(k[0]) if k[0] in reihe else 99, k[1]))
    tage = sorted({e["t0"].date() for e in evs})
    tab = defaultdict(list)
    warn = Counter()
    for e in evs:
        if not e["belegt"]:             # 0.12.1: Laden nur bei freier Anlage
            tab[(e["t0"].date(), e["art"], e["port"])].append(e["s"])
        if e["warn"]:
            warn[e["t0"].date()] += 1
    al = Counter(a.on.date() for a in alarme if a.on and von <= a.on < bis and kategorie(a.text) == "Be-/Entladung")
    ps = Counter(e["t0"].date() for e in stoer if e["meldungen"])        # 0.13.0
    ws = wb.create_sheet("Be-Entladen Trend")
    ws.append(["Tag"] + ["%s%s P%s (Median s)" % (k[0], " (Anlage frei)" if k[0] == "Laden" else "", k[1])
                         for k in keys] + ["laenger als ueblich", "Be-/Entladealarme",
                                                     "Port-Stoerungen (Host)"])
    for c in ws[1]:
        c.font = bold
    for d in tage:
        ws.append([d] + [round(statistics.median(tab[(d,) + k]), 1) if tab.get((d,) + k) else None for k in keys]
                  + [warn.get(d, 0), al.get(d, 0), ps.get(d, 0)])
    for c in ws["A"][1:]:
        c.number_format = "DD.MM.YY"
    ws.column_dimensions["A"].width = 10
    for i in range(2, len(keys) + 5):
        ws.column_dimensions[_spalte(i)].width = 14
    ws.freeze_panes = "B2"
    n = len(tage) + 1
    zeile = n + 3
    for art in dict.fromkeys(k[0] for k in keys):
        cols = [i for i, k in enumerate(keys) if k[0] == art]
        ch = LineChart()
        ch.title = "%s: Median je Tag und Port" % art
        ch.y_axis.title = "Sekunden"
        ch.x_axis.number_format = "DD.MM"
        ch.x_axis.delete = False
        ch.y_axis.delete = False
        for i in cols:
            ch.add_data(Reference(ws, min_col=i + 2, min_row=1, max_row=n), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=n))
        ch.width, ch.height = 22, 8
        ws.add_chart(ch, "B%d" % zeile)
        zeile += 17
    return sum(1 for e in evs if e["warn"])


def lpt_uebersicht(evs):
    """Zeilen fuer Uebersicht/Abgleich: je Vorgang und Port Anzahl, ueblich, laenger als ueblich."""
    c = defaultdict(list)
    for e in evs:
        c[(e["art"], e["port"])].append(e)
    rows = []
    for (art, port), l in sorted(c.items()):
        u = l[0]["ueblich"]
        frei = [e for e in l if not e["belegt"]]
        rows.append(("  %s Port %s" % (art, port), "%d Vorgaenge%s, ueblich %s s, %d laenger als ueblich" % (
            len(l), " (%d bei freier Anlage)" % len(frei) if len(frei) < len(l) else "",
            "%.0f" % u if u is not None else "-", sum(1 for e in l if e["warn"]))))
    return rows


# ================================================================ Bad-Tagesblaetter (0.9.2)
# Wie HoodMacr bei HDXU1: je Tag ein Blatt mit dem Badstatus aus der .lot (alle 2 min) und Diagrammen.
# Zeile:  "00:00:58   LPD  T=021.2  R=99.9    ONB1  T=045.5  R=99.9    CHB1  T=021.4    Age=0396 ..."
BAD_RE = re.compile(r"([A-Z]{2,4}\d?)\s+T=\s*(-?[\d.]+)(?:\s+R=\s*(-?[\d.]+))?(?:\s+Age=\s*(-?\d+))?")


def read_bad(hsdir, von, bis):
    """{Tag: [(Zeit, {Becken: (T, R, Age)}), ...]} fuer von <= Tag < bis."""
    tage = {}
    if not hsdir or not os.path.isdir(hsdir):
        return tage
    for tag, fn in sorted(_hs_liste(hsdir, "lot").items()):
        day = dt.datetime.strptime(tag, "%y%m%d")
        if (von and day < von) or (bis and day >= bis):
            continue
        rows = []
        with _hs_open(os.path.join(hsdir, fn)) as f:
            for line in f:
                mt = re.match(r"(\d\d):(\d\d):(\d\d)\s+(.*T=.*)", line)
                if not mt:
                    continue
                werte = {}
                for b, t, r, age in BAD_RE.findall(mt[4]):
                    werte[b] = (float(t), float(r) if r else None, int(age) if age else None)
                if werte:
                    rows.append((dt.time(int(mt[1]), int(mt[2]), int(mt[3])), werte))
        if rows:
            tage[day] = rows
    return tage


def bad_blaetter(wb, tage):
    from openpyxl.chart import Reference, ScatterChart, Series
    from openpyxl.styles import Font
    bold = Font(bold=True)
    for day in sorted(tage):
        rows = tage[day]
        becken = list(dict.fromkeys(b for _, w in rows for b in w))
        cols = []                                    # (Kopf, Becken, Index 0=T 1=R 2=Age)
        for b in becken:
            for i, name in ((0, "T"), (1, "R"), (2, "Age")):
                if any(w.get(b, (None, None, None))[i] is not None for _, w in rows):
                    cols.append(("%s %s" % (b, name), b, i))
        ws = wb.create_sheet("Bad %s" % day.strftime("%y%m%d"))
        ws.append(["Zeit"] + [c[0] for c in cols])
        for c in ws[1]:
            c.font = bold
        for t, w in rows:
            ws.append([t] + [w.get(b, (None, None, None))[i] for _, b, i in cols])
        for c in ws["A"][1:]:
            c.number_format = "hh:mm"
        ws.column_dimensions["A"].width = 9
        ws.freeze_panes = "B2"
        n = len(rows) + 1
        x = Reference(ws, min_col=1, min_row=2, max_row=n)
        anker = len(cols) + 3

        def chart(titel, achse, auswahl, hoehe, zeile):
            ch = ScatterChart()
            ch.title = "%s %s" % (titel, day.strftime("%d.%m.%Y"))
            ch.style = 13
            ch.x_axis.title = "Zeit"
            ch.x_axis.number_format = "hh:mm"
            ch.x_axis.majorUnit = 1 / 12            # alle 2 Stunden
            ch.x_axis.scaling.min = 0
            ch.x_axis.scaling.max = 1
            ch.y_axis.title = achse
            ch.x_axis.delete = False
            ch.y_axis.delete = False
            ch.legend.position = "r"
            for j, (kopf, b, i) in enumerate(cols):
                if (kopf, b, i) in auswahl:
                    y = Reference(ws, min_col=j + 2, min_row=1, max_row=n)
                    s = Series(y, x, title_from_data=True)
                    s.marker.symbol = "none"
                    s.smooth = False
                    ch.series.append(s)
            ch.width, ch.height = 25, hoehe
            ws.add_chart(ch, "%s%d" % (_spalte(anker), zeile))

        temps = [c for c in cols if c[2] == 0]
        ages = [c for c in cols if c[2] == 2]
        if temps:
            chart("Temperaturen", "°C", temps, 10, 2)
        if ages:
            chart("Lebensdauer", "min", ages, 7, 23)


def _spalte(n):
    from openpyxl.utils import get_column_letter
    return get_column_letter(n)


# ================================================================ Vollexport der Anlage (0.9.3)
# HDXU1-Export vom 21.10.2026 (alle DNS-Anlagen ausser HDXU4/HDXU5 liefern laut Thomas dasselbe):
#   trace-<becken>-*.csv       alle 30 s je Becken: Temp, (CHB) HF-Konz., Badalter, Laeufe seit Badwechsel, Lose im Becken
#   temp-trace-<becken>-*.csv  alle 30 s: Temp Ist, Soll, Obergrenze, Untergrenze
#   compound-*.csv             Ereignisse + Bedienung + Alarme zusammen (Zustaende, Pausen, Programmstart HOST/hood)
#   oper-*.csv / event-*.csv   Teilmengen von compound (werden nur gelesen, wenn compound fehlt)
# Zeiten = Anlagenuhr (wie proc-*.csv). host-comm-*.csv (HDXU1: nur 2020) und Recipe/Current werden nicht gelesen.
EXPORT_PREFIX = ("trace-", "temp-trace-", "compound-", "compund", "oper-", "event-")   # compund.csv: Schreibweise HDXU1
BECKEN_TRACE = {"c1": "CHB1", "c2": "CHB2", "o1": "ONB1", "o2": "ONB2", "lpd": "LPD"}
# Ereignisse ohne Aussage (Port-Meldungen je Lauf) - nicht im Blatt Ereignisse
EREIGNIS_LEISE = re.compile(r"^(Inport|Outport|Start ready|Wet process (start|end)|Loading start|Lot unloading)", re.I)


def _export_zeit(d, t):
    try:
        return dt.datetime.strptime(d.strip() + " " + t.strip(), "%Y/%m/%d %H:%M:%S")
    except ValueError:
        return None


def _export_rows(path):
    import csv
    with open(path, encoding="latin-1", newline="") as f:
        for row in csv.reader(f):
            if len(row) >= 3 and re.match(r"\d{4}/\d\d/\d\d$", row[0].strip()):
                t = _export_zeit(row[0], row[1])
                if t:
                    yield t, [x.strip() for x in row[2:]]


def _zahl(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def lese_export(paths):
    """{'trace': {Becken: [(t, werte)]}, 'temp': {Becken: [(t, ist, soll, ober, unter)]}, 'ereignisse': [(t, code, text, rest)]}"""
    ex = {"trace": {}, "temp": {}, "ereignisse": [], "dateien": []}
    comp = [p for p in paths if os.path.basename(p).lower().split("_")[-1].startswith(("compound-", "compund"))]
    for p in paths:
        name = os.path.basename(p).lower()
        name = name[name.find(next((x for x in ("temp-trace-",) + EXPORT_PREFIX if x in name), "")):]   # ZIP-Praefix weg
        m = re.match(r"(temp-)?trace-([a-z0-9]+)(?:-|\.csv$)", name)
        if m:
            becken = BECKEN_TRACE.get(m[2], m[2].upper())
            if m[1]:
                rows = [(t, _zahl(w[0]), _zahl(w[1]), _zahl(w[2]), _zahl(w[3])) for t, w in _export_rows(p) if len(w) >= 4]
                ex["temp"].setdefault(becken, []).extend(rows)
            else:
                ex["trace"].setdefault(becken, []).extend(_export_rows(p))
            ex["dateien"].append(os.path.basename(p))
            continue
        if name.startswith(("compound-", "compund")) or (not comp and name.startswith(("oper-", "event-"))):
            for t, w in _export_rows(p):
                ex["ereignisse"].append((t, w[1] if len(w) > 1 else "", w[0], [x for x in w[2:] if x]))
            ex["dateien"].append(os.path.basename(p))
    for d in (ex["trace"], ex["temp"]):
        for k in d:
            d[k] = sorted(set(d[k]) if d is ex["temp"] else d[k], key=lambda r: r[0])
    ex["ereignisse"] = sorted({(t, c, x, tuple(r)) for t, c, x, r in ex["ereignisse"]})
    return ex


def _lose(w):
    """Lose im Becken aus Trace-Spalten 20/21 (negativ geschrieben)."""
    out = []
    for i in (19, 20):
        if len(w) > i and w[i].lstrip("-").isdigit() and len(w[i].lstrip("-")) >= 6:
            out.append(w[i].lstrip("-"))
    return out


def badbelegung(ex):
    """Zeitraeume je Becken mit denselben Losen: [(Becken, Lose, Ein, Aus, Tmin, Tmax, Kmin, Kmax)]."""
    out = []
    for becken, rows in ex["trace"].items():
        cur = None
        for t, w in rows:
            lose = tuple(_lose(w))
            temp = _zahl(w[0])
            konz = _zahl(w[1]) if becken.startswith("CHB") else None
            if cur and lose == cur[1] and (t - cur[3]).total_seconds() <= 120:
                cur[3] = t
                cur[4].append(temp)
                if konz is not None:
                    cur[5].append(konz)
                continue
            if cur and cur[1]:
                out.append(cur)
            cur = [becken, lose, t, t, [temp], [konz] if konz is not None else []]
        if cur and cur[1]:
            out.append(cur)
    res = []
    for b, lose, ein, aus, ts, ks in out:
        ts = [x for x in ts if x is not None]
        res.append((b, list(lose), ein, aus, min(ts) if ts else None, max(ts) if ts else None,
                    min(ks) if ks else None, max(ks) if ks else None))
    return sorted(res, key=lambda r: r[2])


def badwechsel(ex):
    """CHB: Badalter (Spalte 11) springt auf 0 -> Badwechsel. [(Zeit, Becken, Alter vorher min, Laeufe vorher)]."""
    out = []
    for becken, rows in ex["trace"].items():
        if not becken.startswith("CHB"):
            continue
        prev = None
        for t, w in rows:
            alter, n = _zahl(w[10]) if len(w) > 10 else None, _zahl(w[11]) if len(w) > 11 else None
            if prev and alter is not None and prev[0] and alter < prev[0] and alter <= 5:
                out.append((t, becken, prev[0], prev[1]))
            prev = (alter, n)
    return sorted(out)


def temp_ausserhalb(ex, min_punkte=2):
    """Zeitraeume, in denen Ist ausserhalb Unter-/Obergrenze liegt (ab min_punkte Messungen = 1 min)."""
    out = []
    for becken, rows in ex["temp"].items():
        drin = [unter <= ist <= ober for t, ist, soll, ober, unter in rows if None not in (ist, ober, unter)]
        if not drin or sum(drin) < 0.8 * len(drin):
            continue        # Becken meist ausserhalb (z. B. ONB nur im SC1-Schritt geheizt): Grenzen gelten nicht dauernd
        cur = None
        for t, ist, soll, ober, unter in rows:
            aus = ist is not None and ober is not None and unter is not None and (ist > ober or ist < unter)
            if aus:
                if cur and (t - cur[3]).total_seconds() <= 90:
                    cur[3] = t
                    cur[4].append(ist)
                else:
                    if cur:
                        out.append(cur)
                    cur = [becken, (soll, unter, ober), t, t, [ist]]
            elif cur and (t - cur[3]).total_seconds() > 90:
                out.append(cur)
                cur = None
        if cur:
            out.append(cur)
    return sorted([c for c in out if len(c[4]) >= min_punkte], key=lambda c: c[2])


def _lauf_zu(runs, lose, t):
    for r in runs:
        if r.load and set(lose) & set(r.lots) and r.load - dt.timedelta(minutes=5) <= t <= (
                r.unload or r.wet_end or r.load) + dt.timedelta(minutes=5):
            return r
    return None


def export_blaetter(wb, runs, ex, von, bis):
    from openpyxl.chart import Reference, ScatterChart, Series
    from openpyxl.styles import Font, PatternFill
    bold = Font(bold=True)
    orange = PatternFill("solid", fgColor="FFD8A8")
    inside = lambda t: (von is None or t >= von) and (bis is None or t < bis)

    def blatt(name, kopf, rows, breiten=None):
        ws = wb.create_sheet(name)
        ws.append(kopf)
        for c in ws[1]:
            c.font = bold
        for r in rows:
            ws.append(r)
        for row in ws.iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, dt.datetime):
                    c.number_format = "DD.MM.YY hh:mm:ss"
        for i, k in enumerate(kopf, 1):
            ws.column_dimensions[_spalte(i)].width = (breiten or {}).get(k, max(10, len(k) + 2))
        ws.freeze_panes = "A2"
        return ws

    # Badbelegung: welche Lose wann in welchem Becken (aus Trace), mit Temperatur und HF-Konz.
    bel = [b for b in badbelegung(ex) if inside(b[2])]
    rows = []
    for b, lose, ein, aus, tmin, tmax, kmin, kmax in bel:
        r = _lauf_zu(runs, lose, ein)
        rows.append([b, " / ".join(lose), ein, aus, round((aus - ein).total_seconds() / 60, 1), tmin, tmax, kmin, kmax,
                     r.nr if r else None, r.recipe if r else None])
        if r is not None:
            r.export_bad = getattr(r, "export_bad", []) + [(b, ein, aus)]
    if bel:
        blatt("Badbelegung", ["Becken", "Lose", "Ein (Trace)", "Aus (Trace)", "Dauer min", "T min", "T max",
                              "HF-Konz. min", "HF-Konz. max", "Lauf Process-Nr", "Rezept"], rows,
              {"Lose": 18, "Ein (Trace)": 18, "Aus (Trace)": 18})

    # Badwechsel CHB
    bw = [w for w in badwechsel(ex) if inside(w[0])]
    if ex["trace"]:
        blatt("Badwechsel", ["Zeit", "Becken", "Badalter vorher min", "Laeufe seit letztem Wechsel"],
              [[t, b, a, n] for t, b, a, n in bw], {"Zeit": 18})

    # Temperatur ausserhalb der Grenzen
    ta = [c for c in temp_ausserhalb(ex) if inside(c[2])]
    if ex["temp"]:
        rows = []
        geprueft = {c[0] for c in ta} | {b for b, r in ex["temp"].items() if sum(
            1 for t, i, so, o, u in r if None not in (i, o, u) and u <= i <= o) >= 0.8 * max(1, len(r))}
        for b, (soll, unter, ober), ein, aus, werte in ta:
            lose = [l for bb, ll, e, a, *_ in badbelegung(ex) if bb == b and e <= aus and a >= ein for l in ll]
            r = _lauf_zu(runs, lose, ein) if lose else None
            rows.append([b, ein, aus, round((aus - ein).total_seconds() / 60, 1), soll, unter, ober, min(werte), max(werte),
                         " / ".join(dict.fromkeys(lose)) or "kein Los im Becken", r.nr if r else None])
        ws = blatt("Temp ausserhalb", ["Becken", "Von", "Bis", "Dauer min", "Soll", "Untergrenze", "Obergrenze",
                                       "Ist min", "Ist max", "Lose im Becken", "Lauf Process-Nr"], rows,
                   {"Von": 18, "Bis": 18, "Lose im Becken": 20})
        for row in ws.iter_rows(min_row=2):
            if row[9].value != "kein Los im Becken":
                for c in row:
                    c.fill = orange
        nicht = sorted(set(ex["temp"]) - geprueft)
        ws.append([])
        ws.append(["Geprueft (Ist liegt sonst meist in den Grenzen): " + (", ".join(sorted(geprueft)) or "-")])
        if nicht:
            ws.append(["Nicht geprueft, Ist liegt meist ausserhalb von Soll/Grenzen (Becken nur zeitweise geheizt?): "
                       + ", ".join(nicht)])

    # Temperaturkurven je Becken (Ist, Soll, Grenzen) und HF-Konzentration CHB
    def kurve(name, titel, achse, kopf, rows):
        rows = [r for r in rows if inside(r[0])]
        if not rows:
            return
        ws = blatt(name, kopf, rows, {kopf[0]: 18})
        n = len(rows) + 1
        ch = ScatterChart()
        ch.title, ch.style = titel, 13
        ch.x_axis.title, ch.y_axis.title = "Zeit", achse
        ch.x_axis.number_format = "DD.MM hh:mm"
        basis = dt.datetime(1899, 12, 30)
        ch.x_axis.scaling.min = (rows[0][0] - basis).total_seconds() / 86400
        ch.x_axis.scaling.max = (rows[-1][0] - basis).total_seconds() / 86400
        ch.x_axis.delete = ch.y_axis.delete = False
        ch.legend.position = "r"
        x = Reference(ws, min_col=1, min_row=2, max_row=n)
        for j in range(2, len(kopf) + 1):
            s = Series(Reference(ws, min_col=j, min_row=1, max_row=n), x, title_from_data=True)
            s.marker.symbol = "none"
            s.smooth = False
            ch.series.append(s)
        ch.width, ch.height = 25, 10
        ws.add_chart(ch, "%s2" % _spalte(len(kopf) + 2))

    for b in sorted(ex["temp"]):
        kurve("Temp %s" % b, "Temperatur %s (Anlage, alle 30 s)" % b, "°C", ["Zeit", "Ist", "Soll", "Obergrenze", "Untergrenze"],
              [list(r) for r in ex["temp"][b]])
    chb = sorted(b for b in ex["trace"] if b.startswith("CHB"))
    if chb:
        alle = sorted({t for b in chb for t, _ in ex["trace"][b]})
        werte = {b: {t: _zahl(w[1]) for t, w in ex["trace"][b]} for b in chb}
        kurve("HF-Konz", "HF-Konzentration CHB (Anlage)", "%", ["Zeit"] + chb,
              [[t] + [werte[b].get(t) for b in chb] for t in alle])

    # Ereignisse und Bedienung
    ev = [e for e in ex["ereignisse"] if inside(e[0])]
    rows = []
    for t, code, text, rest in ev:
        if EREIGNIS_LEISE.match(text):
            continue
        quelle = rest[0] if code.startswith("O") and rest else None
        r = None
        if code.startswith(("O", "AZ", "MZ2", "MZ0")) or re.match(r"[A-Z]\d", code):
            r = next((x for x in runs if x.load and x.load <= t <= (x.unload or x.wet_end or x.load)), None)
        rows.append([t, code, text, quelle, " ".join(rest[1:] if quelle else rest) or None])
    if ev:
        ws = blatt("Ereignisse", ["Zeit", "Code", "Text", "Quelle", "Weitere Angaben"], rows,
                   {"Zeit": 18, "Text": 42, "Weitere Angaben": 50})
        for row in ws.iter_rows(min_row=2):
            if row[3].value and row[3].value != "HOST":
                for c in row:
                    c.fill = orange
    # Programmstart: HOST (vom Leitrechner) oder an der Anlage
    for t, code, text, rest in ex["ereignisse"]:
        if code == "O141" and rest:
            lose = [x for x in rest[1:3] if x.isdigit()]
            for r in runs:
                if r.load and set(lose) & set(r.lots) and abs((r.load - t).total_seconds()) <= 3600:
                    r.export_start = rest[0]
                    break
        if code.startswith("O") and code != "O141":
            for r in runs:
                if r.load and r.load <= t <= (r.unload or r.wet_end or r.load):
                    r.export_bedienung = getattr(r, "export_bedienung", []) + ["%s %s (%s)" % (
                        t.strftime("%d.%m. %H:%M"), text, rest[0] if rest else "")]
    return dict(belegung=len(bel), wechsel=len(bw), temp_aus=len(ta), ereignisse=len(rows),
                manuell=sum(1 for t, c, x, r in ev if c == "O141" and r and r[0] != "HOST"))


def _starte(text, von=None, bis=None, frage=None):
    """Eingabe = Anlage(n), Ordner oder (0.9.5) ins Fenster gezogene Diskettendateien."""
    names = _als_anlage(text)
    if names:
        if frage and len(names) == 1:     # 0.9.5: Diskettendaten zur Anlage dazunehmen
            print("\nDiskettendaten dazu? Dann jetzt die beiden CSV-Dateien der Anlage (Prozesslog und Alarme)")
            print("oder ihren Ordner hierher ziehen und Enter. Ohne Diskette: nur Enter.")
            while True:
                extra = frage("> ").strip()
                if not extra:
                    break
                pf = _pfade(extra)
                if pf:
                    return _mit_pfaden(pf, von, bis, frage, names[0])
                print("  Nicht gefunden: %s" % extra)
        return h_server_auswerten(names, von, bis, frage)
    pf = _pfade(text)
    if not pf:
        raise SystemExit("Nicht gefunden: %s\nBitte eine Anlage tippen (z. B. hdxu2) oder einen Ordner bzw. "
                         "die CSV-Dateien der Anlage ins Fenster ziehen." % text)
    return _mit_pfaden(pf, von, bis, frage)


def _mit_pfaden(pf, von, bis, frage, eq=None):
    dateien = [p for p in pf if os.path.isfile(p)]
    if dateien:
        ordner = os.path.dirname(os.path.abspath(dateien[0]))
        return ordner_auswerten(ordner, von, bis, frage, dateien=dateien, eq=eq or _anlage_aus_pfad(dateien[0]))
    return ordner_auswerten(pf[0], von, bis, frage, eq=eq)


def _interaktiv(arg=None):
    print("DNS821 %s - DNS FC-821 (HDXU/HDXN) - Stoerungen und Weiterfahrversuche auswerten\n" % VERSION)
    folder = arg
    while not folder:
        folder = input("Anlage tippen (z. B. hdxu2; mehrere mit Komma; alle)\n"
                       "oder den Ordner bzw. die CSV-Dateien der Anlage (Diskette) hierher ziehen, dann Enter:\n> ").strip()
    outs = _starte(folder, frage=input)
    if outs and os.name == "nt":
        try:
            os.startfile(outs[0])
        except OSError:
            pass


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0].lower() in ("gui", "browser"):     # 0.10: Standard = Browser-Oberflaeche wie makro3
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import dns821_web
        sys.exit(dns821_web.serve(open_browser="--kein-browser" not in a))
    if a[0].lower() == "konsole":                        # alte Bedienung im schwarzen Fenster
        a = a[1:]
        if not a:
            a = [None]
    if a and a[0] and all(os.path.exists(x) for x in a):      # 0.9.5: Dateien/Ordner auf DNS821.bat gezogen
        a = [" ".join('"%s"' % x for x in a)]
    if len(a) >= 5:
        main(a[0], a[1], a[2] or None, a[3] or None, a[4])
    else:
        try:
            if len(a) >= 2:
                print("DNS821 %s" % VERSION)
            if len(a) >= 2:     # dns821.py ANLAGE|ORDNER VON [BIS]  (ohne Rueckfragen, z. B. fuer ueber Nacht)
                von, bis = datum(a[1]), datum(a[2]) if len(a) > 2 else None
                _starte(a[0], von, bis)
            else:
                _interaktiv(a[0] if a and a[0] else None)
        except SystemExit as e:
            if e.code not in (None, 0):
                print("\nFEHLER: %s" % e.code)
        except Exception:
            import traceback
            traceback.print_exc()
            print("\nFEHLER - bitte ein Foto oder eine Kopie dieses Fensters an Claude schicken.")
        if sys.stdin and sys.stdin.isatty():
            input("\nEnter druecken zum Schliessen ...")

