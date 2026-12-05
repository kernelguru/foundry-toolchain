"""Homebrew-Bottles (arm64 macOS) ohne Homebrew laden und ihre dylib-Abhaengigkeiten aufloesen."""
import glob
import hashlib
import json
import os
import shutil
import tarfile
import urllib.request

API = "https://formulae.brew.sh/api/formula/%s.json"
DEFAULT_TAGS = "arm64_sonoma,arm64_sequoia,arm64_tahoe,arm64_golden_gate,arm64_ventura,arm64_monterey,arm64_big_sur,all"
UA = "foundry-toolchain/1.0 (Homebrew-compatible bottle fetch)"


def _get(url, auth=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if auth:
        # ghcr.io nimmt fuer oeffentliche Homebrew-Bottles diesen anonymen Token.
        # Unredirected: der Token geht nicht an das CDN, auf das ghcr umleitet.
        req.add_unredirected_header("Authorization", "Bearer QQ==")
    return urllib.request.urlopen(req, timeout=120)


class Bottles:
    def __init__(self, cache, log, tags=None):
        self.cache = cache
        self.cellar = os.path.join(cache, "cellar")
        self.log = log
        self.tags = [t.strip() for t in (tags or DEFAULT_TAGS).split(",") if t.strip()]
        self.roots = {}
        os.makedirs(self.cellar, exist_ok=True)

    def formula(self, name):
        """Pfad zu <cellar>/<name>/<version>; laedt die Bottle beim ersten Mal."""
        if name in self.roots:
            return self.roots[name]
        with _get(API % name) as r:
            info = json.load(r)
        files = info["bottle"]["stable"]["files"]
        tag = next((t for t in self.tags if t in files), None)
        if not tag:
            raise RuntimeError("Keine passende Bottle fuer %s (vorhanden: %s)" % (name, ", ".join(files)))
        ver = info["versions"]["stable"] + ("_%d" % info["revision"] if info.get("revision") else "")
        root = os.path.join(self.cellar, name, ver)
        mark = os.path.join(root, ".foundry-ok")
        if not os.path.exists(mark):
            f = files[tag]
            self.log("  Bottle %s %s (%s) laden ..." % (name, ver, tag))
            tgz = os.path.join(self.cache, "%s-%s.%s.tar.gz" % (name, ver, tag))
            if not (os.path.exists(tgz) and _sha256(tgz) == f["sha256"]):
                with _get(f["url"], auth=True) as r, open(tgz + ".part", "wb") as out:
                    shutil.copyfileobj(r, out, 1 << 20)
                if _sha256(tgz + ".part") != f["sha256"]:
                    raise RuntimeError("Pruefsumme der Bottle %s stimmt nicht" % name)
                os.replace(tgz + ".part", tgz)
            shutil.rmtree(os.path.join(self.cellar, name), ignore_errors=True)
            with tarfile.open(tgz) as t:
                t.extractall(self.cellar, filter="tar")
            got = glob.glob(os.path.join(self.cellar, name, "*"))
            if not got:
                raise RuntimeError("Bottle %s war leer" % name)
            if got[0] != root:
                os.rename(got[0], root)
            open(mark, "w").close()
        self.roots[name] = root
        return root

    def resolve(self, ref, origin):
        """Findet die Datei hinter einem Ladebefehl. None = Systembibliothek, so lassen."""
        if ref.startswith(("/usr/lib/", "/System/")):
            return None
        for pfx in ("@@HOMEBREW_PREFIX@@", "/opt/homebrew", "/usr/local"):
            if ref.startswith(pfx + "/opt/"):
                rest = ref[len(pfx) + 5:]
                name, _, sub = rest.partition("/")
                return self._real(os.path.join(self.formula(name), sub), ref)
            if ref.startswith(pfx + "/Cellar/"):
                ref = "@@HOMEBREW_CELLAR@@/" + ref[len(pfx) + 8:]
        if ref.startswith("@@HOMEBREW_CELLAR@@/"):
            parts = ref[20:].split("/")
            root = self.formula(parts[0])
            return self._real(os.path.join(root, *parts[2:]), ref)
        base = os.path.basename(ref)
        if ref.startswith("@loader_path/") or ref.startswith("@executable_path/"):
            p = os.path.normpath(os.path.join(os.path.dirname(origin), ref.split("/", 1)[1]))
            if os.path.exists(p):
                return os.path.realpath(p)
        if ref.startswith(("@rpath/", "@loader_path/", "@executable_path/", "@@HOMEBREW_PREFIX@@/lib/")):
            # erst neben der Herkunft suchen, dann in allen geladenen Bottles
            cands = [os.path.join(os.path.dirname(origin), "..", "lib", base),
                     os.path.join(os.path.dirname(origin), base)]
            cands += glob.glob(os.path.join(self.cellar, "*", "*", "lib", base))
            cands += glob.glob(os.path.join(self.cellar, "*", "*", "lib", "**", base), recursive=True)
            for c in cands:
                if os.path.exists(c):
                    return os.path.realpath(c)
            raise RuntimeError("Kann %s nicht finden (aus %s)" % (ref, origin))
        raise RuntimeError("Unbekannter Bibliothekspfad %s (aus %s)" % (ref, origin))

    @staticmethod
    def _real(path, ref):
        if not os.path.exists(path):
            raise RuntimeError("%s fehlt in der Bottle (%s)" % (path, ref))
        return os.path.realpath(path)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
