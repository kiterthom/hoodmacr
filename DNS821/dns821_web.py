"""Browser-Oberflaeche von DNS821 (nur lokal, 127.0.0.1) - gleiche Bedienung wie makro3.

Anlage anklicken, Zeitraum im Kalender waehlen, optional Diskettendaten angeben, Auswerten.
Die eigentliche Auswertung macht dns821.py unveraendert; was sie im schwarzen Fenster schreiben wuerde,
steht hier im Protokoll.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import subprocess
import sys
import threading
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import dns821

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")


# ---------------------------------------------------------------- Einstellungen (%APPDATA%\DNS821\einstellungen.json)
def user_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "DNS821")


class Settings:
    def __init__(self):
        self.output_dir = ""             # leer = wie bisher: Ordner "Auswertung" (neben DNS821.bat bzw. im Diskettenordner)
        self.h_root = "H:\\"             # Wurzel der H-Server-Logs
        self.auto_open = True
        self.machines = list(dns821.ANLAGEN)
        self.last = {}

    def to_dict(self):
        return {"output_dir": self.output_dir, "h_root": self.h_root, "auto_open": self.auto_open,
                "machines": self.machines, "last": self.last,
                "default_output": dns821._programm_ausgabe() if not self.output_dir else self.output_dir}

    def load(self):
        try:
            with open(os.path.join(user_dir(), "einstellungen.json"), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        for k in ("output_dir", "h_root", "auto_open", "machines", "last"):
            if k in d:
                setattr(self, k, d[k])
        return self

    def save(self):
        os.makedirs(user_dir(), exist_ok=True)
        with open(os.path.join(user_dir(), "einstellungen.json"), "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)

    def apply(self):
        """Einstellungen an dns821 weitergeben."""
        dns821.AUSGABE = self.output_dir.strip() or None
        os.environ["DNS821_H"] = self.h_root.strip() or "H:\\"


# ---------------------------------------------------------------- Protokoll: print() von dns821 einsammeln
class Buffer:
    def __init__(self):
        self.lines = []
        self.seq = 0
        self.part = ""
        self.lock = threading.Lock()

    def add(self, level, msg):
        with self.lock:
            self.seq += 1
            self.lines.append((self.seq, level, "%s %s" % (dt.datetime.now().strftime("%H:%M:%S"), msg)))
            del self.lines[:-3000]

    def since(self, s):
        with self.lock:
            return [x for x in self.lines if x[0] > s]


class _Out:
    """Ersatz fuer sys.stdout waehrend einer Auswertung: jede Zeile kommt ins Protokoll."""

    def __init__(self, buf):
        self.buf = buf
        self.part = ""

    def write(self, s):
        self.part += s
        while "\n" in self.part:
            line, self.part = self.part.split("\n", 1)
            if line.strip():
                lvl = "ERROR" if "FEHLER" in line else "WARNING" if ("WARNUNG" in line or "HINWEIS" in line) else "INFO"
                self.buf.add(lvl, line.rstrip())
        return len(s)

    def flush(self):
        if self.part.strip():
            self.buf.add("INFO", self.part.rstrip())
        self.part = ""


class Web:
    def __init__(self, st):
        self.st = st
        self.buf = Buffer()
        self.thread = None
        self.status = ""
        self.result = None

    def state(self, since):
        return {"version": dns821.VERSION, "running": bool(self.thread and self.thread.is_alive()),
                "status": self.status, "result": self.result, "settings": self.st.to_dict(),
                "log": self.buf.since(since)}

    def days(self, anlage, folder):
        anlage = (anlage or "").strip().upper()
        if anlage == "ALLE":
            folders = [dns821.hserver_ordner(a) for a in dns821.ANLAGEN]
            folder = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(folders[0])))) or folders[0]
        else:
            folder = (folder or "").strip().strip('"') or dns821.hserver_ordner(anlage)
            folders = [folder]
        days = set()
        ok = False
        for f in folders:
            try:
                if os.path.isdir(f):
                    ok = True
                    days.update(d.date() for d in dns821._h_tage(f))
            except OSError:
                pass
        return {"folder": folder, "exists": ok, "days": [d.isoformat() for d in sorted(days)]}

    def disk_info(self, text):
        """Kurzer Hinweis, was im Feld Diskettendaten erkannt wurde."""
        pf = dns821._pfade(text)
        if not (text or "").strip():
            return {"ok": True, "text": ""}
        if not pf:
            return {"ok": False, "text": "nicht gefunden"}
        arten = []
        for p in pf:
            if os.path.isdir(p):
                # 0.13.5: zeigen, was im Ordner (auch in ZIPs) als Diskettendaten erkannt wird
                inh = dns821.diskette_inhalt(p)
                teile = ["%s %d" % (n, inh[k]) for k, n in (("proc", "Prozesslog"), ("al", "Alarme"),
                                                            ("ereignis", "Ereignislog"), ("export", "Vollexport"))
                         if inh.get(k)]
                arten.append("Ordner %s (%s)" % (os.path.basename(p.rstrip("\\/")),
                                                 ", ".join(teile) if teile else "keine Diskettendaten erkannt"))
            else:
                arten.append("%s (%s)" % (os.path.basename(p), {"proc": "Prozesslog", "al": "Alarme", "export": "Vollexport",
                                                                "ereignis": "Ereignislog", "bedienung": "Bedienung"}.get(
                    dns821._csv_art(p) if dns821._disk_kandidat(p)
                    else None, "ZIP" if p.lower().endswith(".zip") else "?")))
        eq = dns821._anlage_aus_pfad(pf[0])
        return {"ok": True, "text": ", ".join(arten) + (" · Anlage %s" % eq if eq else ""), "anlage": eq}

    def run(self, d):
        if self.thread and self.thread.is_alive():
            return {"ok": False, "error": "Es läuft bereits eine Auswertung."}
        anlage = (d.get("anlage") or "").strip().upper()
        folder = (d.get("folder") or "").strip().strip('"')
        disk = (d.get("disk") or "").strip()
        try:
            von = dt.datetime.fromisoformat(d["von"]) if d.get("von") else None
            bis = dt.datetime.fromisoformat(d["bis"]) if d.get("bis") else von
        except ValueError:
            return {"ok": False, "error": "Datum ungültig."}
        if von and bis and bis < von:
            return {"ok": False, "error": "Zeitraum leer: bis liegt vor von."}
        names = list(dns821.ANLAGEN) if anlage == "ALLE" else [anlage] if anlage in dns821.ANLAGEN else None
        if not names:
            return {"ok": False, "error": "Bitte eine Anlage wählen (%s)." % ", ".join(dns821.ANLAGEN)}
        pf = dns821._pfade(disk) if disk else []
        if disk and not pf:
            return {"ok": False, "error": "Diskettendaten nicht gefunden: %s" % disk}
        if pf and len(names) > 1:
            return {"ok": False, "error": "Diskettendaten gehen nur mit einer Anlage."}
        self.st.last = {"anlage": anlage}
        try:
            self.st.save()
        except OSError:
            pass
        self.st.apply()
        # anderes Logverzeichnis als H:\frlx<anlage>z\... -> fuer diese Auswertung merken
        dns821.HS_ORDNER.clear()
        if len(names) == 1 and folder:
            std = dns821.hserver_ordner(names[0])
            if os.path.normcase(os.path.abspath(folder)) != os.path.normcase(os.path.abspath(std)):
                dns821.HS_ORDNER[names[0]] = folder
        self.result = None

        def job():
            t0 = dt.datetime.now()
            alt = sys.stdout
            out = _Out(self.buf)
            sys.stdout = out
            dns821.NACHLIEFERUNG.clear()       # 0.15.0
            try:
                self.status = "läuft: %s %s" % (anlage, "%s–%s" % (von.strftime("%d.%m."), bis.strftime("%d.%m.")) if von else "alles")
                print("Auswertung %s, Zeitraum %s%s" % (
                    anlage, "%s bis %s" % (von.strftime("%d.%m.%Y"), bis.strftime("%d.%m.%Y")) if von else "alles",
                    ", mit Diskettendaten" if pf else ", nur H-Server"))
                if pf:
                    outs = dns821._mit_pfaden(pf, von, bis, None, names[0])
                else:
                    outs = dns821.h_server_auswerten(names, von, bis, None)
                outs = [o for o in (outs or []) if o]
                if not outs:
                    raise SystemExit("Keine Ergebnisdatei entstanden (siehe Protokoll).")
                self.result = {"ok": True, "files": outs,
                               "seconds": round((dt.datetime.now() - t0).total_seconds(), 1),
                               "nachlieferung": [dns821.nachlieferung_text(it) for it in dns821.NACHLIEFERUNG],
                               "nachl_geprueft": any(dns821.nachlieferung_noetig(a) for a in names)}
                if self.st.auto_open and sys.platform.startswith("win"):
                    try:
                        os.startfile(outs[0])      # noqa
                    except OSError:
                        pass
            except SystemExit as e:
                print("FEHLER: %s" % e.code)
                self.result = {"ok": False, "error": str(e.code)}
            except Exception as e:
                print("FEHLER: %s" % e)
                for line in traceback.format_exc().splitlines():
                    self.buf.add("ERROR", line)
                self.result = {"ok": False, "error": "%s (Protokoll kopieren und an Claude schicken)" % e}
            finally:
                out.flush()
                sys.stdout = alt
                self.status = ""
        self.thread = threading.Thread(target=job, daemon=True)
        self.thread.start()
        return {"ok": True}

    def set_settings(self, d):
        st = self.st
        if "output_dir" in d:
            st.output_dir = str(d["output_dir"] or "").strip()
        if d.get("h_root"):
            st.h_root = str(d["h_root"]).strip()
        if "auto_open" in d:
            st.auto_open = bool(d["auto_open"])
        if "machines" in d:
            m = [x.strip().upper() for x in d["machines"] if x.strip()]
            st.machines = [x for x in m if x in dns821.ANLAGEN] or list(dns821.ANLAGEN)
        st.save()
        st.apply()
        return {"ok": True}

    def out_dir(self):
        if self.result and self.result.get("ok"):
            return os.path.dirname(self.result["files"][0])
        return dns821._programm_ausgabe()


def _open(path):
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)      # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except Exception:
        return False


def make_handler(web, token):
    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
            if not isinstance(body, (bytes, str)):
                body = json.dumps(body, default=str)
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _ok(self, q):
            return q.get("t", [""])[0] == token or self.headers.get("X-Token") == token

        def _result_file(self, p):
            return bool(web.result and web.result.get("ok") and p in web.result["files"] and os.path.isfile(p))

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path in ("/", "/index.html"):
                with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as f:
                    return self._send(200, f.read().replace("__TOKEN__", token), "text/html; charset=utf-8")
            if not self._ok(q):
                return self._send(403, {"error": "forbidden"})
            if u.path == "/api/state":
                return self._send(200, web.state(int(q.get("since", ["0"])[0])))
            if u.path == "/api/days":
                return self._send(200, web.days(q.get("anlage", [""])[0], q.get("folder", [""])[0]))
            if u.path == "/api/disk":
                return self._send(200, web.disk_info(q.get("text", [""])[0]))
            if u.path == "/api/download":
                p = q.get("file", [""])[0]
                if not self._result_file(p):
                    return self._send(404, {"error": "not found"})
                with open(p, "rb") as f:
                    data = f.read()
                return self._send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  {"Content-Disposition": 'attachment; filename="%s"' % os.path.basename(p)})
            return self._send(404, {"error": "unknown"})

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if not self._ok(q):
                return self._send(403, {"error": "forbidden"})
            n = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
            if u.path == "/api/run":
                return self._send(200, web.run(data))
            if u.path == "/api/settings":
                return self._send(200, web.set_settings(data))
            if u.path == "/api/openfile":
                p = data.get("file", "")
                return self._send(200, {"ok": self._result_file(p) and _open(p)})
            if u.path == "/api/openfolder":
                d = web.out_dir()
                try:
                    os.makedirs(d, exist_ok=True)
                except OSError:
                    pass
                return self._send(200, {"ok": _open(d), "dir": d})
            return self._send(404, {"error": "unknown"})
    return H


def serve(port=0, open_browser=True):
    st = Settings().load()
    st.apply()
    web = Web(st)
    token = secrets.token_urlsafe(16)
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(web, token))
    url = "http://127.0.0.1:%d/" % srv.server_address[1]
    print("DNS821 %s läuft: %s" % (dns821.VERSION, url))
    print("Dieses Fenster offen lassen, solange man auswertet. Beenden: Fenster schliessen oder Strg+C.")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
