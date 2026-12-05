#!/usr/bin/env python3
"""Prueft, dass keine Mach-O-Datei im Toolchain-Ordner noch Homebrew-Pfade laedt
(die eigene ID einer dylib zaehlt nicht, die nutzt beim Laden niemand)."""
import os
import subprocess
import sys

root, brew = sys.argv[1], sys.argv[2]
bad = n = 0
for d, _, fs in os.walk(root):
    for f in fs:
        p = os.path.join(d, f)
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        with open(p, "rb") as fh:
            if fh.read(4) not in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                continue
        n += 1
        own = subprocess.run(["otool", "-D", p], capture_output=True, text=True).stdout.splitlines()[1:]
        own = own[0].strip() if own else None
        for line in subprocess.run(["otool", "-L", p], capture_output=True, text=True).stdout.splitlines()[1:]:
            ref = line.strip().split(" (compatibility")[0]
            if ref != own and ref.startswith(brew + "/"):
                print("::error::%s laedt %s" % (os.path.relpath(p, root), ref))
                bad += 1
print("%d Mach-O-Dateien geprueft, %d Homebrew-Verweise" % (n, bad))
sys.exit(1 if bad else 0)
