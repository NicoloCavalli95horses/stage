# Reproducible toolchain for both engines. Versions must match configs/toolchain.yaml.
# Not built yet: pin scc/node versions and base-image digest before the first measured run.
FROM python:3.12-slim

ARG CODEQL_VERSION=2.26.3
RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# CodeQL bundle (CLI + standard query packs)
RUN curl -fsSL "https://github.com/github/codeql-action/releases/download/codeql-bundle-v${CODEQL_VERSION}/codeql-bundle-linux64.tar.gz" \
    | tar -xz -C /opt
ENV PATH="/opt/codeql:${PATH}"

# TODO: install scc and node at the versions pinned in configs/toolchain.yaml

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /stage
COPY . .
RUN uv sync --frozen
