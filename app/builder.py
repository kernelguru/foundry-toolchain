#!/usr/bin/env python3
"""Baut den Foundry-Toolchain-Ordner unter Linux (Alpine) statt auf einem Mac.

Portierung von Henge tools/phone-kit/make_toolchain.sh (GPL-2.0-or-later) plus Schritt 3
(nbash, gnumake) und Schritt 4 (opt/) aus docs/BUILD-YOUR-TOOLCHAIN.md.

Ausgabezeilen, die mit '##' beginnen, wertet das Webinterface aus:
  ##STEP <n> <gesamt> <Titel>      ##PCT <0-100>      ##DONE      ##ERROR <Text>
"""
import argparse
import glob
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import traceback
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import macho  # noqa: E402
import xip  # noqa: E402
from bottles import Bottles  # noqa: E402

HENGE = os.environ.get("HENGE_SRC", "/opt/henge")
MAKE_SRC = os.environ.get("MAKE_SRC", "/opt/src/make-4.4.1.tar.gz")
PYTHON_FORMULA = os.environ.get("PYTHON_FORMULA", "python@3.14")
IOS_MIN = "17.0"

XCODE_PATTERNS = [
    "*.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/*",
    "*.app/Contents/Developer/Platforms/iPhoneOS.platform/*",
]
TOOL_BINS = ["clang", "ld", "swift-frontend", "libtool", "lipo", "install_name_tool", "llvm-nm", "llvm-objdump"]
TOOL_LIBS = ["libtapi", "libcodedirectory", "libLTO", "libswiftDemangle"]
NAMES = ["cc", "c++", "clang++", "bash", "python", "ar", "ranlib", "nm", "objdump"]
LLVM_TOOLS = ["llvm-ar", "llvm-ranlib", "llvm-dlltool", "llvm-lib", "llvm-rc", "llvm-windres", "llvm-readobj",
              "llvm-readelf", "llvm-nm", "llvm-objcopy", "llvm-strip", "llvm-objdump"]
LLD_TOOLS = ["lld", "ld.lld", "ld64.lld", "lld-link"]
SHARE_SKIP = {"man", "doc", "info", "locale", "emacs", "vim", "zsh", "bash-completion", "fish"}


def log(msg):
    print(msg, flush=True)


def pct(p):
    print("##PCT %d" % p, flush=True)


def run(args, **kw):
    log("  $ " + " ".join(args))
    subprocess.run(args, check=True, **kw)


def copy(src, dst):
    """cp -L: Inhalt kopieren, Rechte behalten."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(os.path.realpath(src), dst)
    os.chmod(dst, os.stat(dst).st_mode | stat.S_IWUSR)


def copytree(src, dst, deref=True, ignore=None):
    shutil.copytree(src, dst, symlinks=not deref, ignore=ignore, dirs_exist_ok=True,
                    ignore_dangling_symlinks=True)


def rm_arm64e_x1(root):
    for p in glob.glob(os.path.join(root, "**", "arm64e.x1*"), recursive=True):
        shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)


class Build:
    def __init__(self, a):
        self.a = a
        self.work = a.work
        self.out = os.path.join(a.work, "Toolchain")
        self.bottles = Bottles(os.path.join(a.cache, "bottles"), log, a.bottle_tags)
        self.signed = set()
        steps = ["Xcode aus der .xip auspacken", "clang, ld, Swift und iPhone-SDK kopieren",
                 "Python (Homebrew-Bottle) einbauen", "cmake und ninja einbauen",
                 "Shell (sh/nbash) und Hilfsprogramme bauen"]
        if a.cross:
            steps.append("GNU make 4.4.1 bauen (gnumake)")
        if a.opt:
            steps.append("opt/: bison, m4, flex, pkgconf, llvm + lld")
        steps += ["Signieren", "Zip fuer das iPhone packen"]
        self.steps = steps
        self.n = 0

    def step(self):
        self.n += 1
        print("##STEP %d %d %s" % (self.n, len(self.steps), self.steps[self.n - 1]), flush=True)

    # ---------- 1. Xcode ----------
    def unpack_xcode(self):
        self.step()
        st = os.stat(self.a.xip)
        key = "%s-%d-%d" % (os.path.basename(self.a.xip), st.st_size, int(st.st_mtime))
        dest = os.path.join(self.a.cache, "xcode")
        mark = os.path.join(dest, ".foundry-xip")
        if os.path.exists(mark) and open(mark).read() == key:
            log("  Xcode ist schon ausgepackt (Cache), ueberspringe.")
        else:
            shutil.rmtree(dest, ignore_errors=True)
            pats = XCODE_PATTERNS + ["./" + p for p in XCODE_PATTERNS]
            xip.extract(self.a.xip, dest, pats, progress=pct)
            with open(mark, "w") as f:
                f.write(key)
        apps = glob.glob(os.path.join(dest, "*.app"))
        if not apps:
            raise RuntimeError("Im Archiv war kein Xcode*.app")
        self.X = os.path.join(apps[0], "Contents", "Developer")
        self.T = os.path.join(self.X, "Toolchains", "XcodeDefault.xctoolchain", "usr")
        self.S = os.path.realpath(os.path.join(self.X, "Platforms", "iPhoneOS.platform", "Developer",
                                               "SDKs", "iPhoneOS.sdk"))
        for p in (self.T, self.S):
            if not os.path.isdir(p):
                raise RuntimeError("Fehlt in Xcode: " + p)
        res = sorted(glob.glob(os.path.join(self.T, "lib", "clang", "*")))
        self.R = res[-1]
        try:
            self.sdkver = json.load(open(os.path.join(self.S, "SDKSettings.json")))["Version"]
        except Exception:
            self.sdkver = IOS_MIN
        log("  Xcode: %s | SDK iOS %s | clang-Ressourcen %s" % (apps[0], self.sdkver, os.path.basename(self.R)))

    # ---------- 2. Apple-Teile ----------
    def apple_parts(self):
        self.step()
        O, T, X, S = self.out, self.T, self.X, self.S
        shutil.rmtree(O, ignore_errors=True)
        for d in ("bin", "lib", "sdk", "bin-next"):
            os.makedirs(os.path.join(O, d), exist_ok=True)
        for b in TOOL_BINS:
            copy(os.path.join(T, "bin", b), os.path.join(O, "bin", b))
        for l in TOOL_LIBS:
            copy(os.path.join(T, "lib", l + ".dylib"), os.path.join(O, "lib", l + ".dylib"))
        host = os.path.join(T, "lib", "swift", "host")
        for ref in macho.deps(os.path.join(T, "bin", "swift-frontend")):
            if not ref.startswith("@rpath/"):
                continue
            name = ref[7:]
            hit = next(iter(glob.glob(os.path.join(host, "**", name), recursive=True)), None)
            if hit:
                copy(hit, os.path.join(O, os.path.relpath(hit, T)))
        for d in glob.glob(os.path.join(host, "**", "XcodeDefaultTools*"), recursive=True):
            if os.path.isdir(d):
                os.makedirs(os.path.join(O, "lib", "swift", "host", os.path.relpath(d, host)), exist_ok=True)
        plug = os.path.join(O, "lib", "swift", "host", "plugins")
        os.makedirs(plug, exist_ok=True)
        for f in glob.glob(os.path.join(host, "*.dylib")):
            copy(f, os.path.join(O, "lib", "swift", "host", os.path.basename(f)))
        for f in glob.glob(os.path.join(host, "plugins", "*.dylib")) + glob.glob(
                os.path.join(X, "Platforms", "iPhoneOS.platform", "Developer", "usr", "lib", "swift", "host",
                             "plugins", "*.dylib")):
            copy(f, os.path.join(plug, os.path.basename(f)))
        for d in ("iphoneos", "shims", "apinotes"):
            src = os.path.join(T, "lib", "swift", d)
            if os.path.exists(src):
                copytree(src, os.path.join(O, "lib", "swift", d))
        rm_arm64e_x1(os.path.join(O, "lib", "swift"))
        rv = os.path.basename(self.R)
        darwin = os.path.join(O, "lib", "clang", rv, "lib", "darwin")
        os.makedirs(darwin, exist_ok=True)
        copytree(os.path.join(self.R, "include"), os.path.join(O, "lib", "swift", "clang", "include"))
        copytree(os.path.join(self.R, "include"), os.path.join(O, "lib", "clang", rv, "include"))
        copy(os.path.join(self.R, "lib", "darwin", "libclang_rt.ios.a"), os.path.join(darwin, "libclang_rt.ios.a"))
        log("  iPhone-SDK kopieren ...")
        sdk = os.path.join(O, "sdk", "iPhoneOS.sdk")

        def ign(d, names):
            rel = os.path.relpath(d, S)
            return [n for n in names if n.startswith("arm64e.x1") or n == "PrivateHeaders"
                    or (rel == "usr" and n == "share")]
        copytree(S, sdk, deref=False, ignore=ign)
        log("  Fat-Binaries auf arm64 reduzieren ...")
        n = 0
        for root, _, files in os.walk(O):
            for f in files:
                p = os.path.join(root, f)
                if os.path.islink(p):
                    continue
                if (f.endswith(".dylib") or os.stat(p).st_mode & 0o100) and macho.is_macho(p):
                    n += macho.thin_arm64(p)
        log("  %d Dateien verkleinert" % n)
        # Programme, die hier gebaut werden, duerfen system() aufrufen; es laeuft in Henge.
        h = os.path.join(sdk, "usr", "include", "_stdlib.h")
        s = open(h).read()
        s2 = re.sub(r"(__API_AVAILABLE\(macos\(10\.0\)\)) __IOS_PROHIBITED\s*\n\s*__WATCHOS_PROHIBITED "
                    r"__TVOS_PROHIBITED\s*\n(int\s+system\()", r"\2", s)
        if s2 == s:
            log("  Hinweis: system()-Sperre in _stdlib.h nicht gefunden (anderes SDK-Layout?)")
        os.chmod(h, 0o644)
        open(h, "w").write(s2)

    # ---------- Bundling von Homebrew-Binaries ----------
    def bundle(self, items, libdir, prefix_of):
        """items: [(Zieldatei, Herkunftsdatei)]. Kopiert Abhaengigkeiten nach libdir und schreibt die
        Ladebefehle um (wie die otool/install_name_tool-Schleife im Original)."""
        os.makedirs(libdir, exist_ok=True)
        todo = list(items)
        while todo:
            f, origin = todo.pop(0)
            if not macho.is_macho(f):
                continue
            pairs = []
            for ref in macho.deps(f):
                src = self.bottles.resolve(ref, origin)
                if src is None:
                    continue
                n = os.path.basename(ref)
                d = os.path.join(libdir, n)
                if not os.path.exists(d):
                    copy(src, d)
                    todo.append((d, src))
                pairs.append((ref, prefix_of(f) + "/" + n))
            bad = [r for r in macho.rpaths(f) if "@@HOMEBREW" in r or r.startswith("/opt/homebrew")]
            macho.change(f, pairs, bad)
            self.signed.add(f)

    # ---------- 3. Python ----------
    def python(self):
        self.step()
        O = self.out
        root = self.bottles.formula(PYTHON_FORMULA)
        F = sorted(glob.glob(os.path.join(root, "Frameworks", "Python.framework", "Versions", "3*")))[-1]
        V = os.path.basename(F)
        os.makedirs(os.path.join(O, "python", "lib", "deps"), exist_ok=True)
        copy("/etc/ssl/cert.pem", os.path.join(O, "python", "cert.pem"))
        skip = {"test", "__pycache__", "idlelib", "tkinter", "turtledemo", "ensurepip", "site-packages"}
        lib = os.path.join(O, "python", "lib", "python" + V)
        copytree(os.path.join(F, "lib", "python" + V), lib,
                 ignore=lambda d, ns: [n for n in ns if n in skip or n.startswith("config-")])
        os.makedirs(os.path.join(lib, "site-packages"), exist_ok=True)
        # Homebrew-Platzhalter in Textdateien so setzen, wie 'brew' es beim Installieren tut
        for r, _, fs in os.walk(lib):
            for fn in fs:
                if fn.endswith((".py", ".cfg", ".txt")) or fn == "Makefile":
                    p = os.path.join(r, fn)
                    try:
                        t = open(p, encoding="utf-8").read()
                    except (UnicodeDecodeError, OSError):
                        continue
                    if "@@HOMEBREW" in t:
                        t = t.replace("@@HOMEBREW_CELLAR@@", "/opt/homebrew/Cellar").replace(
                            "@@HOMEBREW_PREFIX@@", "/opt/homebrew")
                        open(p, "w", encoding="utf-8").write(t)
        py_bin = os.path.join(O, "bin", "python3")
        py_src = os.path.join(F, "Resources", "Python.app", "Contents", "MacOS", "Python")
        copy(py_src, py_bin)
        fw = os.path.join(O, "python", "lib", "deps", "Python")
        copy(os.path.join(F, "Python"), fw)
        items = [(py_bin, py_src), (fw, os.path.join(F, "Python"))]
        dyn = os.path.join(lib, "lib-dynload")
        items += [(p, os.path.join(F, "lib", "python" + V, "lib-dynload", os.path.basename(p)))
                  for p in sorted(glob.glob(os.path.join(dyn, "*.so")))]

        def prefix(f):
            if "/bin/" in f:
                return "@loader_path/../python/lib/deps"
            if "/deps/" in f:
                return "@loader_path"
            return "@loader_path/../../deps"
        self.bundle(items, os.path.join(O, "python", "lib", "deps"), prefix)
        self.patch_python(lib)
        log("  Python %s eingebaut" % V)

    @staticmethod
    def patch_python(d):
        with open(d + "/subprocess.py", "a") as f:
            f.write('''

# ---- Henge: no process can be made; what a program starts runs in this one through posix_spawn. ----
def _henge_execute_child(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env, startupinfo, creationflags, shell,
                         p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *rest):
    if isinstance(args, (str, bytes)): args = [args]
    elif isinstance(args, os.PathLike): args = [args]
    else: args = list(args)
    args = [os.fsdecode(a) for a in args]
    if shell: args = ["sh", "-c"] + args
    exe = os.fsdecode(executable) if executable and not shell else args[0]
    self.args_run = args
    env = dict(os.environ if env is None else {os.fsdecode(k): os.fsdecode(v) for k, v in env.items()})
    env["TL_SPAWN_CWD"] = os.path.abspath(os.fsdecode(cwd)) if cwd is not None else ""
    acts = [(os.POSIX_SPAWN_DUP2, a, b) for a, b in ((p2cread, 0), (c2pwrite, 1), (errwrite, 2)) if a != -1]
    try:
        if cwd is not None and not os.path.isdir(cwd): raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), cwd)
        self.pid = os.posix_spawnp(exe, args, env, file_actions=acts)
        self._child_created = True
    finally:
        self._close_pipe_fds(p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite)
Popen._execute_child = _henge_execute_child
''')

        def edit(name, old, new):
            s = open(d + name).read()
            assert old in s, name
            open(d + name, "w").write(s.replace(old, new, 1))
        edit("/multiprocessing/context.py",
             "        from .pool import Pool\n        return Pool(processes, initializer, initargs, maxtasksperchild,\n"
             "                    context=self.get_context())",
             "        from .pool import ThreadPool  # Henge: no processes\n"
             "        return ThreadPool(processes, initializer, initargs)")
        s = open(d + "/concurrent/futures/__init__.py").read()
        old = ("lazy from .process import ProcessPoolExecutor" if "lazy from .process import ProcessPoolExecutor" in s
               else "from .process import ProcessPoolExecutor")
        edit("/concurrent/futures/__init__.py", old,
             "from .thread import ThreadPoolExecutor as ProcessPoolExecutor  # Henge: no processes")
        open(d + "/site-packages/henge_start.pth", "w").write("import henge_start\n")
        open(d + "/site-packages/henge_start.py", "w").write('''import os
def _system(command):
    import subprocess
    return subprocess.call(command, shell=True) << 8
os.system = _system
''')

    # ---------- 4. cmake / ninja ----------
    def cmake_ninja(self):
        self.step()
        O = self.out
        items = []
        for name in ("cmake", "ninja"):
            root = self.bottles.formula(name)
            src = os.path.join(root, "bin", name)
            copy(src, os.path.join(O, "bin", name))
            items.append((os.path.join(O, "bin", name), src))
        share = glob.glob(os.path.join(self.bottles.formula("cmake"), "share", "cmake*"))
        for s in share:
            copytree(s, os.path.join(O, "share", os.path.basename(s)),
                     ignore=lambda d, ns: [n for n in ns if n == "Help"])
        self.bundle(items, os.path.join(O, "lib"), lambda f: "@loader_path/../lib")

    # ---------- iOS-Cross-Compiler ----------
    def cc(self, sources, out, extra=()):
        objs = []
        tmp = out + ".obj"
        os.makedirs(tmp, exist_ok=True)
        for s in sources:
            o = os.path.join(tmp, os.path.basename(s) + ".o")
            run(["clang", "-w", "-O1", "--target=arm64-apple-ios" + IOS_MIN, "-isysroot", self.S, *extra,
                 "-c", s, "-o", o])
            objs.append(o)
        self.link(objs, out)
        shutil.rmtree(tmp)

    def link(self, objs, out):
        run([macho.tool("ld64.lld"), "-arch", "arm64", "-platform_version", "ios", IOS_MIN, self.sdkver,
             "-syslibroot", self.S, "-o", out, *objs, "-lSystem",
             os.path.join(self.R, "lib", "darwin", "libclang_rt.ios.a")])
        os.chmod(out, 0o755)

    def shell_and_helpers(self):
        self.step()
        O = self.out
        kit = os.path.join(HENGE, "tools", "phone-kit")
        for x in NAMES:
            p = os.path.join(O, "bin", x)
            open(p, "w").write("another name\n")
            os.chmod(p, 0o755)
        self.cc([os.path.join(kit, "sh.c")], os.path.join(O, "bin", "sh"))
        if self.a.cross:
            shutil.copy2(os.path.join(O, "bin", "sh"), os.path.join(O, "bin-next", "nbash"))
            self.cc([os.path.join(kit, "install.c")], os.path.join(O, "bin-next", "install"))
        copy(os.path.join(kit, "devtools.py"), os.path.join(O, "bin", "devtools.py"))
        names = subprocess.run(["python3", "-I", os.path.join(kit, "devtools.py"), "--names"], check=True,
                               capture_output=True, text=True).stdout
        open(os.path.join(O, "bin", "devtools.names"), "w").write(names)
        copy(os.path.join(kit, "henge.cmake"), os.path.join(O, "henge.cmake"))
        copy(os.path.join(HENGE, "tools", "foundry", "build-env.sh"), os.path.join(O, "henge-build-env.sh"))
        subprocess.run([sys.executable, "/app/patch_env.py", os.path.join(O, "henge-build-env.sh")], check=True)
        copy(os.path.join(HENGE, "docs", "BUILD-NOTES.md"), os.path.join(O, "HENGE-BUILD-NOTES.md"))

    def gnumake(self):
        self.step()
        src = os.path.join(self.work, "make-src")
        shutil.rmtree(src, ignore_errors=True)
        os.makedirs(src)
        run(["tar", "-xzf", MAKE_SRC, "-C", src])
        d = glob.glob(os.path.join(src, "make-*"))[0]
        env = dict(os.environ, CC="/app/ioscc", IOS_SDK=self.S, IOS_SDKVER=self.sdkver,
                   IOS_RT=os.path.join(self.R, "lib", "darwin", "libclang_rt.ios.a"), IOS_MIN=IOS_MIN)
        run(["sh", os.path.join(HENGE, "tools", "phone-kit", "gmake", "build.sh"), d,
             os.path.join(self.out, "bin-next", "gnumake")], env=env)
        shutil.rmtree(src)

    # ---------- 5. opt/ ----------
    def opt(self):
        self.step()
        O = os.path.join(self.out, "opt")
        plan = [("bison", "bison", None), ("m4", "m4", None), ("flex", "flex", None),
                ("pkgconf", "pkgconf", None), ("llvm", "llvm", LLVM_TOOLS), ("llvm", "lld", LLD_TOOLS)]
        for i, (dest, formula, only) in enumerate(plan):
            pct(i * 100 // len(plan))
            root = self.bottles.formula(formula)
            base = os.path.join(O, dest)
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
                    log("  Hinweis: in %s fehlen %s" % (formula, ", ".join(sorted(miss))))
            sh = os.path.join(root, "share")
            if os.path.isdir(sh) and not only:
                for n in os.listdir(sh):
                    if n not in SHARE_SKIP:
                        s = os.path.join(sh, n)
                        (copytree(s, os.path.join(base, "share", n)) if os.path.isdir(s)
                         else copy(s, os.path.join(base, "share", n)))
            self.bundle(items, os.path.join(base, "lib"),
                        lambda f: "@loader_path/../lib" if "/bin/" in f else "@loader_path")
            log("  opt/%s: %s fertig" % (dest, formula))
        sb = os.path.join(O, "standins", "bin")
        os.makedirs(sb, exist_ok=True)
        with open(os.path.join(sb, "sysctl"), "w") as f:
            f.write('#!/bin/sh\n# Stand-in: configure fragt nur "sysctl -n hw.ncpu"; Henge baut mit einem Job.\n'
                    'case "$*" in *hw.ncpu*|*hw.logicalcpu*|*hw.physicalcpu*) echo 1 ;; *) exit 1 ;; esac\n')
        os.chmod(os.path.join(sb, "sysctl"), 0o755)

    # ---------- 6. Signieren ----------
    def sign(self):
        self.step()
        files = sorted(f for f in self.signed if os.path.exists(f))
        for i, f in enumerate(files):
            macho.adhoc_sign(f)
            if i % 10 == 0:
                pct(i * 100 // max(1, len(files)))
        log("  %d Dateien ad-hoc neu signiert" % len(files))

    # ---------- 7. Zip ----------
    def pack(self):
        self.step()
        dl = self.a.out
        os.makedirs(dl, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M")
        z = os.path.join(dl, "Toolchain-%s.zip" % stamp)
        files = []
        seen = set()
        for root, dirs, fs in os.walk(self.out, followlinks=True):
            real = os.path.realpath(root)
            if real in seen:
                dirs[:] = []
                continue
            seen.add(real)
            dirs.sort()
            if not dirs and not fs:
                files.append(root + "/")  # leere Ordner (z. B. XcodeDefaultTools*) mitnehmen
            for f in sorted(fs):
                p = os.path.join(root, f)
                if os.path.exists(p):
                    files.append(p)
        total = sum(os.path.getsize(p) for p in files if not p.endswith("/")) or 1
        done = 0
        last = -1
        with zipfile.ZipFile(z + ".part", "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
            for p in files:
                if p.endswith("/"):
                    zf.writestr(os.path.join("Toolchain", os.path.relpath(p, self.out)) + "/", b"")
                    continue
                arc = os.path.join("Toolchain", os.path.relpath(p, self.out))
                st = os.stat(p)
                t = time.localtime(max(st.st_mtime, 315532800))[:6]
                zi = zipfile.ZipInfo(arc, t)
                zi.external_attr = (st.st_mode & 0xFFFF) << 16
                zi.compress_type = zipfile.ZIP_DEFLATED
                with open(p, "rb") as src, zf.open(zi, "w", force_zip64=st.st_size > 2 ** 31) as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                done += st.st_size
                q = done * 100 // total
                if q != last:
                    last = q
                    pct(q)
        os.replace(z + ".part", z)
        sh = os.path.join(dl, "Foundry-Shared.zip")
        with zipfile.ZipFile(sh, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(glob.glob(os.path.join(HENGE, "tools", "foundry", "*"))):
                zf.write(p, os.path.join("Shared", os.path.basename(p)))
        for old in glob.glob(os.path.join(dl, "Toolchain-*.zip")):
            if old != z and not self.a.keep_old:
                os.remove(old)
        log("  Fertig: %s (%.1f GB)" % (os.path.basename(z), os.path.getsize(z) / 1e9))

    def run(self):
        self.unpack_xcode()
        self.apple_parts()
        self.python()
        self.cmake_ninja()
        self.shell_and_helpers()
        if self.a.cross:
            self.gnumake()
        if self.a.opt:
            self.opt()
        self.sign()
        self.pack()
        shutil.rmtree(self.out, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("xip")
    ap.add_argument("--out", default="/data/output")
    ap.add_argument("--work", default="/data/work")
    ap.add_argument("--cache", default="/data/cache")
    ap.add_argument("--opt", action="store_true", help="opt/-Extras (Schritt 4) mitbauen")
    ap.add_argument("--cross", action="store_true", help="nbash, install, gnumake schon hier bauen")
    ap.add_argument("--keep-old", action="store_true")
    ap.add_argument("--bottle-tags", default=os.environ.get("BOTTLE_TAGS"))
    a = ap.parse_args()
    try:
        Build(a).run()
        print("##DONE", flush=True)
    except Exception as e:
        traceback.print_exc(file=sys.stdout)
        print("##ERROR %s" % e, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
