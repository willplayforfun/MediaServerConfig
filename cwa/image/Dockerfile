# CWA plus a newer Calibre that only converts PDFs (ebook-convert.sh).
FROM crocodilestick/calibre-web-automated:v4.0.8

ARG CALIBRE_PDF_VERSION=9.20.0
RUN set -eu; \
    mkdir /app/calibre-pdf; \
    curl -fsSL -o /tmp/calibre.txz \
        "https://download.calibre-ebook.com/${CALIBRE_PDF_VERSION}/calibre-${CALIBRE_PDF_VERSION}-x86_64.txz"; \
    tar -xJf /tmp/calibre.txz -C /app/calibre-pdf; \
    rm /tmp/calibre.txz; \
    /app/calibre-pdf/ebook-convert --version

# Wrapped in place, not on PATH: the web UI runs /usr/bin/ebook-convert, which links here.
RUN set -eu; \
    mv /app/calibre/ebook-convert /app/calibre/ebook-convert.bundled; \
    ln -s ebook-convert /app/calibre/bin/ebook-convert.bundled   # the launcher runs bin/<its own name>
COPY --chmod=755 ebook-convert.sh /app/calibre/ebook-convert
