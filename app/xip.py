"""Xcode .xip ohne Mac auspacken: xar-Huelle lesen, pbzx-Strom parallel entpacken, in cpio pipen.

Es wird nichts Zwischengespeichert: der Content-Strom geht direkt aus der .xip in cpio,
das nur die gewuenschten Pfade (Toolchain + iPhoneOS.platform) auspackt.
"""
import lzma
import os
import struct
import subprocess
import xml.etree.ElementTree as ET
import zlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor

XZ_MAGIC = b"\xfd7zXZ\x00"


def content_range(path):
    """Liefert (offset, length) der Datei 'Content' im xar-Archiv."""
    with open(path, "rb") as f:
        head = f.read(28)
        magic, hsize, _ver, toc_c, _toc_u, _alg = struct.unpack(">4sHHQQI", head)
        if magic != b"xar!":
            raise ValueError("Keine .xip/xar-Datei (Magic %r)" % magic)
        f.seek(hsize)
        toc = zlib.decompress(f.read(toc_c))
    heap = hsize + toc_c
    root = ET.fromstring(toc)
    for el in root.iter("file"):
        if (el.findtext("name") or "") == "Content":
            data = el.find("data")
            enc = data.find("encoding").get("style", "")
            if "octet-stream" not in enc:
                raise ValueError("Content ist unerwartet kodiert: %s" % enc)
            return heap + int(data.findtext("offset")), int(data.findtext("length"))
    raise ValueError("Keine 'Content'-Datei in der .xip gefunden")


def _chunks(f, end):
    if f.read(4) != b"pbzx":
        raise ValueError("Content ist kein pbzx-Strom")
    f.read(8)  # Flags
    while f.tell() < end:
        hdr = f.read(16)
        if len(hdr) < 16:
            break
        _flags, length = struct.unpack(">QQ", hdr)
        yield f.read(length)


def _decode(chunk):
    return lzma.decompress(chunk) if chunk[:6] == XZ_MAGIC else chunk


def extract(xip, dest, patterns, progress=None, workers=None):
    """Packt alle Pfade, die auf eins der cpio-Muster passen, nach dest aus."""
    os.makedirs(dest, exist_ok=True)
    off, length = content_range(xip)
    workers = workers or max(2, os.cpu_count() or 2)
    cpio = subprocess.Popen(["cpio", "-idm", "--quiet", "--no-absolute-filenames", *patterns],
                            stdin=subprocess.PIPE, cwd=dest)
    last = -1
    try:
        with open(xip, "rb") as f, ThreadPoolExecutor(workers) as pool:
            f.seek(off)
            window = deque()
            for chunk in _chunks(f, off + length):
                window.append(pool.submit(_decode, chunk))
                if len(window) >= workers * 2:
                    cpio.stdin.write(window.popleft().result())
                if progress:
                    pct = int((f.tell() - off) * 100 / length)
                    if pct != last:
                        last = pct
                        progress(pct)
            while window:
                cpio.stdin.write(window.popleft().result())
        cpio.stdin.close()
    except BaseException:
        cpio.kill()
        raise
    if cpio.wait() != 0:
        raise RuntimeError("cpio ist mit Code %d beendet" % cpio.returncode)
