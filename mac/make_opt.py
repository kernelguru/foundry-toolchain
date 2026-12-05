#!/usr/bin/env python3
"""Schritt 4 aus BUILD-YOUR-TOOLCHAIN.md auf dem Mac-Runner: opt/ aus Homebrew-Bottles.

Jedes Werkzeug kommt nach opt/<name>/{bin,lib,share}. Ladebefehle nach Homebrew werden auf
@loader_path/../lib umgeschrieben, die Bibliotheken daneben gelegt, alles ad-hoc neu signiert.
Aufruf: make_opt.py <Toolchain>/opt
"""
import glob
import os
import shutil
import subprocess
import sys

OPT = sys.argv[1]
BREW = subprocess.check_output(["brew", "--prefix"], text=True).strip()
LLVM_TOOLS = ["llvm-ar", "llvm-ranlib", "llvm-dlltool", "llvm-lib", "llvm-rc", "llvm-windres", "llvm-readobj",
              "llvm-readelf", "llvm-nm", "llvm-objcopy", "llvm-strip", "llvm-objdump"]
LLD_TOOLS = ["lld", "ld.lld", "ld64.lld", "lld-link"]
PLAN = [("bison", "bison", None), ("m4", "m4", None), ("flex", "flex", None), ("pkgconf", "pkgconf", None),
        ("llvm", "llvm", LLVM_TOOLS), ("llvm", "lld", LLD_TOOLS)]
SHARE_SKIP = {"man", "doc", "info", "locale", "emacs", "vim", "zsh", "bash-completion", "fish"}


def out(*a):
    return subprocess.check_output(a, text=True)


def is_macho(p):
    if os.path.islink(p) or not os.path.isfile(p):
        return False
    with open(p, "rb") as f:
        return f.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def deps(p):
    own = out("otool", "-D", p).splitlines()[1:]
    own = own[0].strip() if own else None
    res = []
    for line in out("otool", "-L", p).splitlines()[1:]:
        ref = line.strip().split(" (compatibility")[0]
        if ref and ref != own and not line.rstrip().endswith(":"):
            res.append(ref)
    return res


def rpaths(p):
    res, lines = [], out("otool", "-l", p).splitlines()
    for i, l in enumerate(lines):
        if l.strip() == "cmd LC_RPATH":
            res.append(lines[i + 2].strip().split()[1])
    return res


def resolve(ref, origin):
    if ref.startswith(("/usr/lib/", "/System/")):
        return None
    if ref.startswith(BREW + "/"):
        return os.path.realpath(ref)
    if ref.startswith(("@rpath/", "@loader_path/", "@executable_path/")):
        base = ref.split("/", 1)[1]
        d = os.path.dirname(origin)
        cands = [os.path.join(d, base), os.path.join(d, "..", "lib", os.path.basename(base))]
        for r in rpaths(origin):
            cands.append(os.path.join(r.replace("@loader_path", d).replace("@executable_path", d), base))
        cands.append(os.path.join(BREW, "lib", os.path.basename(base)))
        for c in cands:
            if os.path.exists(c):
                return os.path.realpath(c)
    raise SystemExit("Kann %s nicht aufloesen (aus %s)" % (ref, origin))


def copy(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(os.path.realpath(src), dst)
    os.chmod(dst, os.stat(dst).st_mode | 0o200)


def bundle(items, libdir):
    todo, done = list(items), []
    while todo:
        f, origin = todo.pop(0)
        if not is_macho(f):
            continue
        args = []
        for ref in deps(f):
            src = resolve(ref, origin)
            if src is None:
                continue
            n = os.path.basename(ref)
            d = os.path.join(libdir, n)
            if not os.path.exists(d):
                copy(src, d)
                todo.append((d, src))
            pre = "@loader_path/../lib" if os.path.basename(os.path.dirname(f)) == "bin" else "@loader_path"
            args += ["-change", ref, pre + "/" + n]
        for r in rpaths(f):
            if r.startswith(BREW) or "@@HOMEBREW" in r:
                args += ["-delete_rpath", r]
        if f.startswith(libdir):
            args += ["-id", "@rpath/" + os.path.basename(f)]
        if args:
            subprocess.run(["install_name_tool", *args, f], check=True, stderr=subprocess.DEVNULL)
        done.append(f)
    for f in done:
        subprocess.run(["codesign", "-f", "-s", "-", f], check=True, capture_output=True)
    return len(done)


for dest, formula, only in PLAN:
    root = os.path.realpath(out("brew", "--prefix", formula).strip())
    base = os.path.join(OPT, dest)
    items = []
    for b in sorted(glob.glob(os.path.join(root, "bin", "*"))):
        n = os.path.basename(b)
        if only and n not in only:
            continue
        t = os.path.join(base, "bin", n)
        copy(b, t)
        items.append((t, os.path.realpath(b)))
    if only:
        miss = set(only) - {os.path.basename(t) for t, _ in items}
        if miss:
            print("Hinweis: %s liefert nicht %s" % (formula, ", ".join(sorted(miss))))
    share = os.path.join(root, "share")
    if not only and os.path.isdir(share):
        for n in os.listdir(share):
            if n in SHARE_SKIP:
                continue
            s = os.path.join(share, n)
            if os.path.isdir(s):
                shutil.copytree(s, os.path.join(base, "share", n), dirs_exist_ok=True, symlinks=False,
                                ignore_dangling_symlinks=True)
            else:
                copy(s, os.path.join(base, "share", n))
    n = bundle(items, os.path.join(base, "lib"))
    print("opt/%s: %s (%d Mach-O-Dateien)" % (dest, formula, n))

sb = os.path.join(OPT, "standins", "bin")
os.makedirs(sb, exist_ok=True)
with open(os.path.join(sb, "sysctl"), "w") as f:
    f.write('#!/bin/sh\n# Stand-in: configure fragt nur "sysctl -n hw.ncpu"; Henge baut mit einem Job.\n'
            'case "$*" in *hw.ncpu*|*hw.logicalcpu*|*hw.physicalcpu*) echo 1 ;; *) exit 1 ;; esac\n')
os.chmod(os.path.join(sb, "sysctl"), 0o755)
