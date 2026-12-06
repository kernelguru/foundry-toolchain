#!/usr/bin/env python3
"""henge-build-env.sh so anpassen, dass sie die Toolchain auch findet, wenn $HOME nicht auf Documents zeigt
(im Claude-Tab zeigt $HOME auf Library/Application Support/Terminal Home).
Ein gesetztes HENGE_TOOLCHAIN hat weiter Vorrang. Nur Shell-Mittel, die Henges nbash (sh.c) kann.
Aufruf: patch_env.py <henge-build-env.sh>"""
import sys

ORIG = 'HT="${HENGE_TOOLCHAIN:-$HOME/Documents/Projects/Toolchain}"'
NEW = '''# foundry-toolchain: Toolchain auch finden, wenn $HOME nicht auf Documents zeigt (Claude-Tab).
# Reihenfolge: $HOME/Documents/Projects/Toolchain, ./Toolchain, das Arbeitsverzeichnis selbst,
# .../Projects/Toolchain oberhalb des Arbeitsverzeichnisses. Erkannt an bin-next/nbash.
if [ -z "$HENGE_TOOLCHAIN" ]; then
  for _ht in "$HOME/Documents/Projects/Toolchain" "$PWD/Toolchain" "$PWD" "${PWD%%/Projects/*}/Projects/Toolchain"; do
    if [ -n "$_ht" ] && [ -f "$_ht/bin-next/nbash" ]; then HENGE_TOOLCHAIN="$_ht"; break; fi
  done
  unset _ht
fi
''' + ORIG

p = sys.argv[1]
s = open(p).read()
if "foundry-toolchain: Toolchain auch finden" in s:
    sys.exit(0)
if ORIG not in s:
    print("::warning::henge-build-env.sh: Zeile mit HT= nicht gefunden, nicht angepasst")
    sys.exit(0)
open(p, "w").write(s.replace(ORIG, NEW, 1))
print("henge-build-env.sh: Toolchain-Suche ergaenzt")
