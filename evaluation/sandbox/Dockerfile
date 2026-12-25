FROM debian:bookworm-slim AS build
COPY --from=ghcr.io/astral-sh/uv@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/bin/uv
RUN apt-get update && apt-get install -y curl ca-certificates jq unzip xz-utils
ARG TARGETARCH
ENV R=/opt/drydock-eval
ENV HOME=$R/deps UV_PYTHON_INSTALL_DIR=$R/python
WORKDIR /opt/drydock-eval
COPY versions.json install.sh requirements.txt *.whl /tmp/
RUN bash /tmp/install.sh && chmod -R a+rX /opt/drydock-eval
COPY measure.py boundary.py settings.json versions.json measurement/
RUN HOME=/tmp bin/dry-worker --help >/dev/null && HOME=/tmp bin/claude --version && HOME=/tmp bin/codex --version && HOME=/tmp bin/agy --version
FROM scratch
COPY --from=build /opt/drydock-eval/ /
