"""Mach-O-Werkzeuge unter Linux: llvm-objdump / llvm-lipo / llvm-install-name-tool + rcodesign
anstelle von otool / lipo / install_name_tool / codesign."""
import glob
import os
import shutil
import subprocess

MAGICS = {b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"}
SYSTEM_PREFIXES = ("/usr/lib/", "/System/")


def tool(name):
    p = shutil.which(name)
    if p:
        return p
    hits = sorted(glob.glob("/usr/lib/llvm*/bin/" + name))
    if hits:
        return hits[-1]
    raise FileNotFoundError("Werkzeug fehlt: " + name)


def _run(args):
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def is_macho(path):
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    with open(path, "rb") as f:
        head = f.read(8)
    if head[:4] not in MAGICS:
        return False
    if head[:4] == b"\xca\xfe\xba\xbe":  # auch Java-.class hat diese Magic
        return int.from_bytes(head[4:8], "big") < 40
    return True


def dylib_id(path):
    out = [l.strip() for l in _run([tool("llvm-objdump"), "--macho", "--dylib-id", path]).splitlines()]
    out = [l for l in out if l and not l.endswith(":")]
    return out[0] if out else None


def deps(path):
    """Ladebefehle (LC_LOAD_DYLIB usw.), ohne die eigene ID einer dylib."""
    out = _run([tool("llvm-objdump"), "--macho", "--dylibs-used", path])
    own = dylib_id(path)
    res = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if line and not line.startswith("(") and not line.endswith(":"):  # "datei (architecture x):" bei Fat-Dateien
            ref = line.split(" (compatibility")[0].strip()
            if ref != own and ref not in res:
                res.append(ref)
    return res


def rpaths(path):
    out = _run([tool("llvm-objdump"), "--macho", "--private-headers", path])
    res, in_rpath = [], False
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("cmd "):
            in_rpath = s == "cmd LC_RPATH"
        elif in_rpath and s.startswith("path "):
            res.append(s[5:].split(" (offset")[0])
    return res


def change(path, pairs, delete_rpaths=()):
    if not pairs and not delete_rpaths:
        return
    args = [tool("llvm-install-name-tool")]
    for old, new in pairs:
        args += ["-change", old, new]
    for r in delete_rpaths:
        args += ["-delete_rpath", r]
    args.append(path)
    os.chmod(path, os.stat(path).st_mode | 0o200)
    _run(args)


def archs(path):
    try:
        return _run([tool("llvm-lipo"), "-archs", path]).split()
    except subprocess.CalledProcessError:
        return []


def thin_arm64(path):
    """Fat-Datei auf arm64 reduzieren (wie 'lipo -thin arm64')."""
    a = archs(path)
    if len(a) > 1 and "arm64" in a:
        mode = os.stat(path).st_mode
        tmp = path + ".thin"
        _run([tool("llvm-lipo"), path, "-thin", "arm64", "-output", tmp])
        os.replace(tmp, path)
        os.chmod(path, mode)
        return True
    return False


def adhoc_sign(path):
    os.chmod(path, os.stat(path).st_mode | 0o200)
    _run([tool("rcodesign"), "sign", path])
