# Atlas image: one interpreter, one atlas version, pinned grammars.
# Dependencies come from the committed, hash-pinned requirements.lock only.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ARG ATLAS_VERSION=0.1.0
# Grammar commit SHAs are provenance for the exact PyPI wheels. The
# authoritative install pins are the sha256 hashes in requirements.lock.
ARG TREE_SITTER_SHA=6070dbfefd326bd735e5683eb128cc1b57dad0c0
ARG TREE_SITTER_PYTHON_SHA=293fdc02038ee2bf0e2e206711b69c90ac0d413f
ARG TREE_SITTER_TYPESCRIPT_SHA=f975a621f4e7f532fe322e13c4f79495e0a7b2e7

LABEL org.opencontainers.image.title="atlas" \
      org.opencontainers.image.description="Atlas: deterministic Code Graph, CODEMAP, and read-only MCP Serve." \
      org.opencontainers.image.version="${ATLAS_VERSION}" \
      org.atlas.grammar.tree-sitter.sha="${TREE_SITTER_SHA}" \
      org.atlas.grammar.tree-sitter-python.sha="${TREE_SITTER_PYTHON_SHA}" \
      org.atlas.grammar.tree-sitter-typescript.sha="${TREE_SITTER_TYPESCRIPT_SHA}"

ENV PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.lock ./requirements.lock
RUN python -m pip install --no-cache-dir --disable-pip-version-check --require-hashes -r requirements.lock

COPY atlas/ ./atlas/

RUN printf '#!/bin/sh\nexec python -m atlas "$@"\n' > /usr/local/bin/atlas \
    && chmod +x /usr/local/bin/atlas \
    && test "$(atlas --version)" = "atlas ${ATLAS_VERSION}" \
    && atlas --help > /dev/null

ENTRYPOINT ["atlas"]
CMD ["--help"]
