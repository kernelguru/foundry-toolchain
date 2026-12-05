#!/usr/bin/env python3
"""Webinterface: .xip hochladen, Build starten, Fortschritt sehen, Toolchain-Zip laden."""
import base64
import collections
import hashlib
import hmac
import urllib.request
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

DATA = os.environ.get("DATA_DIR", "/data")
UPLOAD = os.path.join(DATA, "upload")
OUT = os.path.join(DATA, "output")
APP = os.path.dirname(os.path.abspath(__file__))
AUTH = os.environ.get("BASIC_AUTH", "")  # "user:passwort", leer = aus
PORT = int(os.environ.get("PORT", "8080"))
RECEIVE_TOKEN = os.environ.get("RECEIVE_TOKEN", "")
GH_REPO = os.environ.get("GITHUB_REPO", "kernelguru/foundry-toolchain")
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GH_WORKFLOW = "build-toolchain.yml"
INCOMING = os.path.join(OUT, ".incoming")
NAME_OK = re.compile(r"^(Toolchain-[0-9A-Za-z._-]+|Claude-Code-macOS-[0-9A-Za-z._-]+|Foundry-Shared)\.zip$")
for d in (UPLOAD, OUT, INCOMING):
    os.makedirs(d, exist_ok=True)


class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.reset()

    def reset(self):
        self.state = "idle"  # idle | running | done | error | cancelled
        self.step = self.steps = 0
        self.title = ""
        self.pct = 0
        self.log = collections.deque(maxlen=400)
        self.error = ""
        self.started = self.finished = None
        self.xip = ""

    def start(self, xip, opt, cross):
        with self.lock:
            if self.state == "running":
                raise RuntimeError("Es laeuft schon ein Build")
            self.reset()
            self.state, self.started, self.xip = "running", time.time(), os.path.basename(xip)
            args = [sys.executable, "-u", os.path.join(APP, "builder.py"), xip, "--out", OUT,
                    "--work", os.path.join(DATA, "work"), "--cache", os.path.join(DATA, "cache")]
            if opt:
                args.append("--opt")
            if cross:
                args.append("--cross")
            self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        logf = open(os.path.join(DATA, "last-build.log"), "w")
        for line in self.proc.stdout:
            logf.write(line)
            logf.flush()
            line = line.rstrip("\n")
            if line.startswith("##STEP "):
                _, n, total, title = line.split(" ", 3)
                self.step, self.steps, self.title, self.pct = int(n), int(total), title, 0
                self.log.append("▶ Schritt %s/%s: %s" % (n, total, title))
            elif line.startswith("##PCT "):
                self.pct = int(line[6:])
            elif line == "##DONE":
                self.state, self.pct = "done", 100
            elif line.startswith("##ERROR "):
                self.error = line[8:]
            else:
                self.log.append(line)
        self.proc.wait()
        logf.close()
        if self.state == "running":
            self.state = "cancelled" if self.proc.returncode < 0 else "error"
        self.finished = time.time()

    def cancel(self):
        if self.proc and self.state == "running":
            self.proc.terminate()

    def status(self):
        return {"state": self.state, "step": self.step, "steps": self.steps, "title": self.title,
                "pct": self.pct, "log": list(self.log)[-150:], "error": self.error, "xip": self.xip,
                "started": self.started, "finished": self.finished}


JOB = Job()


def xips():
    res = []
    for p in sorted(set(glob.glob(os.path.join(DATA, "*.xip")) + glob.glob(os.path.join(UPLOAD, "*.xip")))):
        res.append({"path": p, "name": os.path.relpath(p, DATA), "size": os.path.getsize(p)})
    return res


def outputs():
    return [{"name": os.path.basename(p), "path": p, "size": os.path.getsize(p), "mtime": os.path.getmtime(p)}
            for p in sorted(glob.glob(os.path.join(OUT, "*.zip")), key=os.path.getmtime, reverse=True)]


RECV = {}  # name -> {"got": Bytes, "total": Bytes, "t": letzte Aktivitaet}


class GitHub:
    """Status der Builds auf GitHub (mit Cache, damit das Rate-Limit reicht)."""
    def __init__(self):
        self.cache, self.t, self.lock = {"runs": [], "jobs": [], "error": ""}, 0, threading.Lock()

    def _api(self, path, method="GET", body=None):
        req = urllib.request.Request("https://api.github.com/repos/%s/%s" % (GH_REPO, path), method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Accept": "application/vnd.github+json",
                                              "User-Agent": "foundry-toolchain"})
        if GH_TOKEN:
            req.add_header("Authorization", "Bearer " + GH_TOKEN)
        with urllib.request.urlopen(req, timeout=20) as r:
            b = r.read()
            return json.loads(b) if b else {}

    def status(self):
        running = any(r["status"] != "completed" for r in self.cache["runs"][:1])
        if time.time() - self.t < (10 if running or not self.t else 60) * (1 if GH_TOKEN else 3):
            return self.cache
        with self.lock:
            self.t = time.time()
            try:
                runs = self._api("actions/workflows/%s/runs?per_page=5" % GH_WORKFLOW).get("workflow_runs", [])
                runs = [{"id": r["id"], "status": r["status"], "conclusion": r["conclusion"], "event": r["event"],
                         "created": r["created_at"], "url": r["html_url"], "n": r["run_number"]} for r in runs]
                jobs = []
                if runs:
                    for j in self._api("actions/runs/%d/jobs" % runs[0]["id"]).get("jobs", []):
                        jobs += [{"name": st["name"], "status": st["status"], "conclusion": st["conclusion"]}
                                 for st in j.get("steps", [])]
                self.cache = {"runs": runs, "jobs": jobs, "error": ""}
            except Exception as e:  # noqa: BLE001
                self.cache["error"] = str(e)
        return self.cache

    def dispatch(self, opt, ref, claude=True):
        if not GH_TOKEN:
            raise RuntimeError("GITHUB_TOKEN fehlt im Container")
        self._api("actions/workflows/%s/dispatches" % GH_WORKFLOW, "POST",
                  {"ref": "main", "inputs": {"opt": "true" if opt else "false", "claude": "true" if claude else "false",
                                            "henge_ref": ref or "foundry-0.4.0"}})
        self.t = 0


GH = GitHub()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _auth(self):
        if not AUTH:
            return True
        want = "Basic " + base64.b64encode(AUTH.encode()).decode()
        if self.headers.get("Authorization") == want:
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Foundry Toolchain"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if not self._auth():
            return
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            b = open(os.path.join(APP, "static", "index.html"), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif u.path == "/api/status":
            now = time.time()
            recv = {k: v for k, v in RECV.items() if now - v["t"] < 600}
            self._json({**JOB.status(), "xips": xips(), "outputs": outputs(), "free": shutil.disk_usage(DATA).free,
                        "github": GH.status(), "gh_token": bool(GH_TOKEN), "receive": recv,
                        "receive_on": bool(RECEIVE_TOKEN), "repo": GH_REPO})
        elif u.path == "/api/log":
            p = os.path.join(DATA, "last-build.log")
            b = open(p, "rb").read() if os.path.exists(p) else b""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif u.path.startswith("/download/"):
            self._download(unquote(u.path[10:]))
        else:
            self._json({"error": "nicht gefunden"}, 404)

    def _download(self, name):
        p = os.path.join(OUT, os.path.basename(name))
        if not os.path.isfile(p):
            return self._json({"error": "nicht gefunden"}, 404)
        size = os.path.getsize(p)
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = size - int(m.group(2))
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        else:
            self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", 'attachment; filename="%s"' % os.path.basename(p))
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with open(p, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                b = f.read(min(1 << 20, left))
                if not b:
                    break
                self.wfile.write(b)
                left -= len(b)

    def _bearer(self):
        got = self.headers.get("Authorization", "")
        if RECEIVE_TOKEN and hmac.compare_digest(got, "Bearer " + RECEIVE_TOKEN):
            return True
        self.close_connection = True
        self._json({"error": "Token falsch oder RECEIVE_TOKEN nicht gesetzt"}, 401)
        return False

    def _receive_chunk(self, u):
        qs = parse_qs(u.query)
        name, off = qs.get("name", [""])[0], int(qs.get("offset", ["0"])[0])
        if not NAME_OK.match(name):
            return self._json({"error": "Ungueltiger Name"}, 400)
        n = int(self.headers.get("Content-Length", "0"))
        total = int(self.headers.get("X-Total-Size", "0"))
        if off == 0 and shutil.disk_usage(OUT).free < total + (1 << 30):
            return self._json({"error": "Zu wenig Platz"}, 507)
        part = os.path.join(INCOMING, name + ".part")
        with open(part, "r+b" if os.path.exists(part) and off > 0 else "wb") as f:
            f.seek(off)
            f.truncate(off)
            left = n
            while left > 0:
                b = self.rfile.read(min(1 << 20, left))
                if not b:
                    break
                f.write(b)
                left -= len(b)
        if left:
            return self._json({"error": "Teil unvollstaendig"}, 400)
        RECV[name] = {"got": off + n, "total": total, "t": time.time()}
        self._json({"ok": True, "got": off + n})

    def _receive_done(self, u):
        qs = parse_qs(u.query)
        name = qs.get("name", [""])[0]
        part = os.path.join(INCOMING, name + ".part")
        if not NAME_OK.match(name) or not os.path.exists(part):
            return self._json({"error": "Unbekannte Datei"}, 400)
        if os.path.getsize(part) != int(qs.get("size", ["-1"])[0]):
            return self._json({"error": "Groesse stimmt nicht"}, 400)
        h = hashlib.sha256()
        with open(part, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        if h.hexdigest() != qs.get("sha256", [""])[0]:
            os.remove(part)
            return self._json({"error": "SHA-256 stimmt nicht"}, 400)
        os.replace(part, os.path.join(OUT, name))
        for prefix in ("Toolchain-", "Claude-Code-macOS-"):
            if not name.startswith(prefix):
                continue
            for old in glob.glob(os.path.join(OUT, prefix + "*.zip")):
                if os.path.basename(old) != name:
                    os.remove(old)
        RECV.pop(name, None)
        self._json({"ok": True, "name": name})

    def do_PUT(self):
        u = urlparse(self.path)
        if u.path == "/api/receive":
            return self._bearer() and self._receive_chunk(u)
        if not self._auth():
            return
        u = urlparse(self.path)
        if u.path != "/api/upload":
            return self._json({"error": "nicht gefunden"}, 404)
        name = os.path.basename(parse_qs(u.query).get("name", ["Xcode.xip"])[0])
        if not name.lower().endswith(".xip"):
            return self._json({"error": "Nur .xip-Dateien"}, 400)
        n = int(self.headers.get("Content-Length", "0"))
        if n <= 0:
            return self._json({"error": "Leere Datei"}, 400)
        if shutil.disk_usage(UPLOAD).free < n + (1 << 30):
            return self._json({"error": "Zu wenig Platz unter /data"}, 507)
        dst = os.path.join(UPLOAD, name)
        tmp = dst + ".part"
        left = n
        with open(tmp, "wb") as f:
            while left > 0:
                b = self.rfile.read(min(1 << 20, left))
                if not b:
                    break
                f.write(b)
                left -= len(b)
        if left:
            os.remove(tmp)
            return self._json({"error": "Upload abgebrochen"}, 400)
        os.replace(tmp, dst)
        self._json({"ok": True, "path": dst})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/receive/check":
            self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
            return self._bearer() and self._json({"ok": True})
        if u.path == "/api/receive/done":
            n = int(self.headers.get("Content-Length", "0") or 0)
            self.rfile.read(n)
            return self._bearer() and self._receive_done(u)
        if not self._auth():
            return
        n = int(self.headers.get("Content-Length", "0") or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        if u.path == "/api/build":
            known = {x["path"] for x in xips()}
            xip = body.get("xip", "")
            if xip not in known:
                return self._json({"error": "Unbekannte .xip"}, 400)
            try:
                JOB.start(xip, bool(body.get("opt", True)), bool(body.get("cross", True)))
            except RuntimeError as e:
                return self._json({"error": str(e)}, 409)
            self._json({"ok": True})
        elif u.path == "/api/gh/build":
            try:
                GH.dispatch(body.get("opt", True), body.get("henge_ref", ""), body.get("claude", True))
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)
            self._json({"ok": True})
        elif u.path == "/api/cancel":
            JOB.cancel()
            self._json({"ok": True})
        elif u.path == "/api/delete":
            target = body.get("path", "")
            allowed = {x["path"] for x in xips()} | {o["path"] for o in outputs()}
            if target not in allowed or JOB.state == "running":
                return self._json({"error": "geht nicht"}, 400)
            os.remove(target)
            self._json({"ok": True})
        else:
            self._json({"error": "nicht gefunden"}, 404)


if __name__ == "__main__":
    print("Foundry Toolchain Builder auf Port %d" % PORT, flush=True)
    ThreadingHTTPServer(("", PORT), H).serve_forever()
