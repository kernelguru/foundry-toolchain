#!/usr/bin/env python3
"""Schickt eine Datei in Teilen an den Foundry-Toolchain-Container (/api/receive).
Jeder Teil wird bei Fehlern wiederholt; am Ende prueft der Container Groesse und SHA-256.
Aufruf: upload.py <datei>   Umgebung: RECEIVE_URL, RECEIVE_TOKEN"""
import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request

CHUNK = 64 << 20  # unter 100 MB, falls Cloudflare davor haengt
path = sys.argv[1]
url = os.environ["RECEIVE_URL"].rstrip("/")
token = os.environ["RECEIVE_TOKEN"]
name = os.path.basename(path)
size = os.path.getsize(path)
q = lambda **kw: urllib.parse.urlencode({"name": name, **kw})  # noqa: E731


def call(method, endpoint, data=None, tries=6):
    for i in range(tries):
        req = urllib.request.Request(url + endpoint, data=data, method=method, headers={
            "Authorization": "Bearer " + token, "Content-Type": "application/octet-stream",
            "X-Total-Size": str(size), "User-Agent": "foundry-toolchain-runner"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001
            body = getattr(e, "read", lambda: b"")()[:300]
            print("  Versuch %d/%d fehlgeschlagen: %s %s" % (i + 1, tries, e, body), flush=True)
            if getattr(e, "code", 0) in (401, 403, 400):
                break
            time.sleep(min(60, 5 * 2 ** i))
    sys.exit("::error::Upload von %s fehlgeschlagen" % name)


call("POST", "/api/receive/check", b"", tries=4)  # Token/Erreichbarkeit vor dem grossen Upload pruefen
h = hashlib.sha256()
t0 = time.time()
with open(path, "rb") as f:
    off = 0
    while off < size:
        b = f.read(CHUNK)
        h.update(b)
        call("PUT", "/api/receive?" + q(offset=off), b)
        off += len(b)
        print("  %s: %.0f %% (%.1f MB/s)" % (name, off * 100 / size, off / 1e6 / max(1, time.time() - t0)),
              flush=True)
res = call("POST", "/api/receive/done?" + q(size=size, sha256=h.hexdigest()), b"")
print("Angekommen: %s" % res)
