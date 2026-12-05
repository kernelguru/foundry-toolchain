#!/bin/bash
# Baut den Foundry-Toolchain-Ordner auf einem macOS-Runner (echtes Xcode + Homebrew).
#   build.sh <Henge-Checkout> <Ausgabeordner> <opt: true|false>
# Schritt 1 ist das unveraenderte tools/phone-kit/make_toolchain.sh aus Henge.
set -euo pipefail
HENGE=$1; OUT=$2; OPT=${3:-true}
HERE=$(cd "$(dirname "$0")" && pwd)
K=$HENGE/tools/phone-kit
BREW=$(brew --prefix)
MAKE_VERSION=4.4.1

echo "::group::Xcode / SDK"
xcodebuild -version
SDK=$(xcrun --sdk iphoneos --show-sdk-path)
echo "iPhone-SDK: $SDK ($(xcrun --sdk iphoneos --show-sdk-version))"
echo "::endgroup::"

echo "::group::Schritt 1: make_toolchain.sh"
rm -rf "$OUT"
BREW=$BREW zsh "$K/make_toolchain.sh" "$OUT"
echo "::endgroup::"

echo "::group::Schritt 3: nbash, install, gnumake (Apples clang fuer iOS)"
IOSCC="$(xcrun --sdk iphoneos -f clang) -target arm64-apple-ios17.0 -isysroot $SDK"
mkdir -p "$OUT/bin-next"
$IOSCC -w -O1 "$K/sh.c" -o "$OUT/bin-next/nbash"
$IOSCC -w -O1 "$K/install.c" -o "$OUT/bin-next/install"
SRC=$(mktemp -d)
curl -fsSL "https://ftp.gnu.org/gnu/make/make-$MAKE_VERSION.tar.gz" | tar -xz -C "$SRC"
CC="$IOSCC" sh "$K/gmake/build.sh" "$SRC/make-$MAKE_VERSION" "$OUT/bin-next/gnumake"
rm -rf "$SRC"
echo "::endgroup::"

if [ "$OPT" = true ]; then
  echo "::group::Schritt 4: opt/"
  brew install --quiet bison m4 flex pkgconf llvm lld
  python3 "$HERE/make_opt.py" "$OUT/opt"
  echo "::endgroup::"
fi

echo "::group::Schritt 6: Helfer und Notizen"
cp "$HENGE/tools/foundry/build-env.sh" "$OUT/henge-build-env.sh"
cp "$HENGE/docs/BUILD-NOTES.md" "$OUT/HENGE-BUILD-NOTES.md"
echo "::endgroup::"

echo "::group::Pruefen"
for f in bin/clang bin/ld bin/swift-frontend bin/python3 bin/cmake bin/ninja bin/sh \
         bin-next/nbash bin-next/gnumake bin-next/install sdk/iPhoneOS.sdk/SDKSettings.json henge-build-env.sh; do
  [ -e "$OUT/$f" ] || { echo "::error::fehlt: $f"; exit 1; }
done
if [ "$OPT" = true ]; then
  for f in opt/bison/bin/bison opt/m4/bin/m4 opt/flex/bin/flex opt/pkgconf/bin/pkgconf opt/llvm/bin/ld.lld \
           opt/llvm/bin/llvm-ar opt/standins/bin/sysctl; do
    [ -e "$OUT/$f" ] || { echo "::error::fehlt: $f"; exit 1; }
  done
  # Bibliotheken muessen relativ gefunden werden: keine Homebrew-Pfade mehr
  if find "$OUT/opt" "$OUT/bin" "$OUT/python" -type f -perm -100 -o -name '*.dylib' -type f | \
       xargs otool -L 2>/dev/null | grep -E "^\s+$BREW/"; then
    echo "::error::Es zeigen noch Ladebefehle nach $BREW"; exit 1
  fi
fi
file "$OUT/bin/clang" "$OUT/bin/sh" "$OUT/bin-next/gnumake" "$OUT/bin/python3"
du -sh "$OUT"
echo "::endgroup::"
