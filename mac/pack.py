#!/usr/bin/env python3
"""Toolchain-Ordner als Zip fuer die Dateien-App packen.
Symlinks werden aufgeloest, leere Ordner bleiben, Dateien vor 1980 bekommen 1980 als Datum.
Aufruf: pack.py <Toolchain-Ordner> <ziel.zip>"""
import os
import shutil
import sys
import time
import zipfile

src, dst = sys.argv[1], sys.argv[2]
files, seen = [], set()
for root, dirs, fs in os.walk(src, followlinks=True):
    real = os.path.realpath(root)
    if real in seen:
        dirs[:] = []
        continue
    seen.add(real)
    dirs[:] = sorted(d for d in dirs if d != "module-cache")
    if not dirs and not fs:
        files.append(root + "/")
    files += [os.path.join(root, f) for f in sorted(fs) if os.path.exists(os.path.join(root, f))]

total = sum(os.path.getsize(p) for p in files if not p.endswith("/")) or 1
done, last = 0, -1
with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
    for p in files:
        arc = os.path.join("Toolchain", os.path.relpath(p, src))
        if p.endswith("/"):
            z.writestr(arc.rstrip("/") + "/", b"")
            continue
        st = os.stat(p)
        zi = zipfile.ZipInfo(arc, time.localtime(max(st.st_mtime, 315532800))[:6])
        zi.external_attr = (st.st_mode & 0xFFFF) << 16
        zi.compress_type = zipfile.ZIP_DEFLATED
        with open(p, "rb") as f, z.open(zi, "w", force_zip64=st.st_size > 2 ** 31) as o:
            shutil.copyfileobj(f, o, 1 << 20)
        done += st.st_size
        q = done * 10 // total
        if q != last:
            last = q
            print("gepackt: %d %%" % (q * 10), flush=True)
print("%s: %d Dateien, %.2f GB" % (dst, len(files), os.path.getsize(dst) / 1e9))
