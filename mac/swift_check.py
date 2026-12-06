#!/usr/bin/env python3
"""Spielt nach, wie Henges Lader (tl/loader/tl_loader.c) die Bibliotheken von swift-frontend, clang und ld
findet: @rpath wird in den Suchpfaden des Bildes selbst, der ladenden Bilder und des Programms gesucht,
@loader_path relativ zum Bild, @executable_path relativ zum Programm. Fehlt etwas, bricht der Build ab.
Aufruf: swift_check.py <Toolchain>"""
import os
import subprocess
import sys

root = sys.argv[1]
missing = []


def load_cmds(path):
    lines = subprocess.run(["otool", "-l", path], capture_output=True, text=True).stdout.splitlines()
    deps, rpaths, cmd = [], [], None
    for l in lines:
        s = l.strip()
        if s.startswith("cmd "):
            cmd = s[4:]
        elif s.startswith("name ") and cmd in ("LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB",
                                              "LC_LOAD_UPWARD_DYLIB"):
            deps.append((s[5:].split(" (offset")[0], cmd == "LC_LOAD_WEAK_DYLIB"))
        elif s.startswith("path ") and cmd == "LC_RPATH":
            rpaths.append(s[5:].split(" (offset")[0])
    return deps, rpaths


def expand(img, p, exe, chain, info):
    d = os.path.dirname(img)
    if p.startswith("@executable_path"):
        return os.path.dirname(exe) + p[16:]
    if p.startswith("@loader_path"):
        return d + p[12:]
    if p.startswith("@rpath/"):
        owners = [img] + [c for c in reversed(chain) if c != img] + ([exe] if exe != img else [])
        for o in owners:
            for r in info[o][1]:
                base = expand(o, r, exe, chain, info)
                if base and os.path.isfile(os.path.join(base, p[7:])):
                    return os.path.join(base, p[7:])
        return None
    return p


def walk(exe):
    info, seen = {}, set()

    def visit(img, chain):
        real = os.path.realpath(img)
        if real in seen:
            return
        seen.add(real)
        info[img] = load_cmds(img)
        for name, weak in info[img][0]:
            if not name.startswith("@"):
                continue
            path = expand(img, name, exe, chain + [img], info)
            if path and os.path.isfile(path):
                visit(path, chain + [img])
            elif not weak:
                missing.append((os.path.relpath(img, root), name, info[img][1]))
    visit(exe, [])
    return len(seen)


for prog in ("bin/swift-frontend", "bin/clang", "bin/ld"):
    p = os.path.join(root, prog)
    deps, rp = load_cmds(p)
    print("%s: Suchpfade %s" % (prog, rp or "-"))
    print("  @rpath-Bibliotheken: %s" % [n for n, _ in deps if n.startswith("@")])
    print("  %d Bilder geladen" % walk(p))
for img, name, rp in missing:
    print("::error::%s braucht %s, nicht gefunden (Suchpfade: %s)" % (img, name, rp))
print("Lader-Simulation: %d fehlende Bibliotheken" % len(missing))
sys.exit(1 if missing else 0)
