FROM debian:bookworm-slim AS base
COPY --from=ghcr.io/astral-sh/uv@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/bin/uv
RUN apt-get update && apt-get install -y curl ca-certificates jq unzip xz-utils
ARG TARGETARCH
ENV R=/opt/drydock-eval
ENV HOME=$R/deps UV_PYTHON_INSTALL_DIR=$R/python
WORKDIR /opt/drydock-eval
COPY install.sh /tmp/

# One file per component, so a version change rebuilds only its own stage.
FROM base AS versions
COPY versions.json /tmp/
RUN mkdir /v && for c in claude codex agy python; do jq "{$c}" /tmp/versions.json >"/v/$c.json"; done

FROM base AS claude
COPY --from=versions /v/claude.json /tmp/versions.json
RUN bash /tmp/install.sh claude

FROM base AS codex
COPY --from=versions /v/codex.json /tmp/versions.json
RUN bash /tmp/install.sh codex

FROM base AS agy
COPY --from=versions /v/agy.json /tmp/versions.json
RUN bash /tmp/install.sh agy

FROM base AS python
COPY --from=versions /v/python.json /tmp/versions.json
RUN bash /tmp/install.sh python

# The wheel changes most often, so it enters only the last and smallest stage.
FROM python AS venv
COPY requirements.txt *.whl /tmp/
RUN bash /tmp/install.sh venv

FROM base AS check
COPY --link --from=claude /opt/drydock-eval/ ./
COPY --link --from=codex /opt/drydock-eval/ ./
COPY --link --from=agy /opt/drydock-eval/ ./
COPY --link --from=python /opt/drydock-eval/python/ python/
COPY --link --from=venv /opt/drydock-eval/venv/ venv/
COPY --link --from=venv /opt/drydock-eval/bin/ bin/
COPY measure.py boundary.py settings.json versions.json measurement/
RUN HOME=/tmp bin/dry-worker --help >/dev/null && HOME=/tmp bin/claude --version && HOME=/tmp bin/codex --version && HOME=/tmp bin/agy --version

# One layer per component: an unchanged one is stored once across rebuilds.
FROM scratch
COPY --link --from=claude /opt/drydock-eval/ /
COPY --link --from=codex /opt/drydock-eval/ /
COPY --link --from=agy /opt/drydock-eval/ /
COPY --link --from=python /opt/drydock-eval/python/ /python/
COPY --link --from=venv /opt/drydock-eval/venv/ /venv/
COPY --link --from=venv /opt/drydock-eval/bin/ /bin/
# Copied from the check stage so that the check cannot be skipped.
COPY --link --from=check /opt/drydock-eval/measurement/ /measurement/
