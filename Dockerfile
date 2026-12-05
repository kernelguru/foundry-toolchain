FROM alpine:3.22

ARG HENGE_REPO=https://github.com/Tomba247/Henge.git
ARG HENGE_REF=foundry-0.4.0
ARG RCODESIGN_VERSION=0.29.0
ARG MAKE_VERSION=4.4.1
ARG TARGETARCH

RUN apk add --no-cache python3 clang lld llvm cpio patch tar xz ca-certificates git curl tini

# llvm-Werkzeuge unter den Namen, die builder.py/ioscc suchen (Alpine legt nicht alle nach /usr/bin)
RUN set -e; B=$(dirname "$(ls /usr/lib/llvm*/bin/llvm-objcopy | tail -1)"); \
    for t in llvm-objdump llvm-lipo llvm-objcopy ld64.lld; do \
      command -v $t >/dev/null || ln -s "$B/$t" /usr/local/bin/$t; done; \
    command -v llvm-install-name-tool >/dev/null || { [ -e "$B/llvm-install-name-tool" ] \
      && ln -s "$B/llvm-install-name-tool" /usr/local/bin/ \
      || ln -s "$B/llvm-objcopy" /usr/local/bin/llvm-install-name-tool; }; \
    for t in llvm-objdump llvm-lipo llvm-install-name-tool ld64.lld clang; do command -v $t; done

# rcodesign: ad-hoc-Signatur fuer Mach-O unter Linux (statt codesign)
RUN set -e; case "$TARGETARCH" in arm64) A=aarch64 ;; *) A=x86_64 ;; esac; \
    N=apple-codesign-${RCODESIGN_VERSION}-$A-unknown-linux-musl; \
    curl -fsSL "https://github.com/indygreg/apple-platform-rs/releases/download/apple-codesign%2F${RCODESIGN_VERSION}/$N.tar.gz" \
      | tar -xz -C /tmp; install -m755 /tmp/$N/rcodesign /usr/local/bin/rcodesign; rm -rf /tmp/$N; rcodesign --version

# Henge-Quellen (sh.c, install.c, gmake-Patch, devtools.py, Helfer, BUILD-NOTES) und GNU make
RUN set -e; git clone --depth 1 --filter=blob:none --sparse --branch "$HENGE_REF" "$HENGE_REPO" /opt/henge; \
    git -C /opt/henge sparse-checkout set tools/phone-kit tools/foundry docs; \
    mkdir -p /opt/src; curl -fsSL -o /opt/src/make-${MAKE_VERSION}.tar.gz https://ftp.gnu.org/gnu/make/make-${MAKE_VERSION}.tar.gz

ENV HENGE_SRC=/opt/henge MAKE_SRC=/opt/src/make-${MAKE_VERSION}.tar.gz DATA_DIR=/data PORT=8080 \
    PYTHON_FORMULA=python@3.14 PYTHONUNBUFFERED=1
COPY app /app
RUN chmod +x /app/ioscc /app/builder.py /app/server.py
VOLUME /data
EXPOSE 8080
ENTRYPOINT ["/sbin/tini", "--"]
CMD ["python3", "/app/server.py"]
